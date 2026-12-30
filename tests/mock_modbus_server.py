"""Strict async Modbus TCP & RTU-over-TCP simulator for Jablotron Futura & UTI-INV-485(E).

Enforces real firmware constraints:
- Data integrity protection (FUA.P.03.12+): rejects partial reads/writes of composite
  uint32 / uint16[3] registers and rejects reads across unmapped address gaps with
  ILLEGAL_DATA_ADDRESS (0x02).
- UTI-INV-485(E) config block rule: HR 16..31 may only be read as address=16, count=16.
"""

from __future__ import annotations

import asyncio
import struct
from contextlib import suppress
from dataclasses import dataclass, field

from custom_components.jablotron_futura.const import (
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
    WORD_ORDER_BIG,
)
from custom_components.jablotron_futura.modbus import (
    FC_READ_HOLDING_REGISTERS,
    FC_READ_INPUT_REGISTERS,
    FC_WRITE_MULTIPLE_REGISTERS,
    FC_WRITE_SINGLE_REGISTER,
    crc16_modbus,
)
from custom_components.jablotron_futura.registers import encode_int16, encode_uint32

# Composite register spans that CANNOT be split by reads or writes
FUTURA_IR_COMPOSITES: tuple[tuple[int, int], ...] = (
    (1, 2),
    (3, 5),
    (6, 7),
    (8, 9),
    (10, 11),
    (12, 13),
    (16, 17),
    (18, 19),
    (20, 21),
    (60, 61),
    (62, 63),
    (64, 65),
    (67, 68),
    (70, 71),
    (72, 73),
)
FUTURA_HR_COMPOSITES: tuple[tuple[int, int], ...] = (
    (6, 7),
    (8, 9),
)


def _splits_composite(start: int, count: int, composites: tuple[tuple[int, int], ...]) -> bool:
    end = start + count - 1
    for c_start, c_end in composites:
        overlaps = not (end < c_start or start > c_end)
        fully_contains = start <= c_start and end >= c_end
        if overlaps and not fully_contains:
            return True
    return False


@dataclass
class MockModbusServer:
    """In-memory async Modbus TCP or RTU-over-TCP server on 127.0.0.1."""

    protocol: str = PROTOCOL_TCP
    unit_id: int = 1
    input_regs: dict[int, int] = field(default_factory=dict)
    holding_regs: dict[int, int] = field(default_factory=dict)
    ir_composites: tuple[tuple[int, int], ...] = ()
    hr_composites: tuple[tuple[int, int], ...] = ()
    strict_uti_config_block: bool = False
    response_delay_s: float = 0.0
    transient_exceptions: dict[tuple[int, int], list[int]] = field(default_factory=dict)
    corrupt_rtu_crc_count: int = 0
    wrong_next_tcp_tx_id: bool = False
    truncate_next_response_bytes: int | None = None
    drop_next_write_response_s: float = 0.0
    read_count: int = 0
    write_log: list[tuple[int, int, list[int]]] = field(default_factory=list)
    _server: asyncio.Server | None = None
    _writers: set[asyncio.StreamWriter] = field(default_factory=set)
    port: int = 0

    def drop_all_clients(self) -> None:
        """Abruptly close all active client sockets (simulates peer TCP disconnect)."""
        for writer in list(self._writers):
            writer.close()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = sock.getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            for writer in list(self._writers):
                writer.close()
            for writer in list(self._writers):
                with suppress(Exception):
                    await asyncio.wait_for(writer.wait_closed(), timeout=0.5)
            await self._server.wait_closed()
            self._server = None
            await asyncio.sleep(0)

    def _process_pdu(self, pdu: bytes) -> bytes:
        fc = pdu[0]
        if fc in (FC_READ_INPUT_REGISTERS, FC_READ_HOLDING_REGISTERS):
            addr, count = struct.unpack(">HH", pdu[1:5])
            self.read_count += 1
            exc_queue = self.transient_exceptions.get((fc, addr))
            if exc_queue:
                return bytes([fc | 0x80, exc_queue.pop(0)])

        if fc == FC_READ_INPUT_REGISTERS:
            addr, count = struct.unpack(">HH", pdu[1:5])
            if _splits_composite(addr, count, self.ir_composites):
                return bytes([fc | 0x80, 0x02])
            vals: list[int] = []
            for a in range(addr, addr + count):
                if a not in self.input_regs:
                    return bytes([fc | 0x80, 0x02])
                vals.append(self.input_regs[a] & 0xFFFF)
            return struct.pack(f">BB{count}H", fc, count * 2, *vals)

        if fc == FC_READ_HOLDING_REGISTERS:
            addr, count = struct.unpack(">HH", pdu[1:5])
            if (
                self.strict_uti_config_block
                and not (addr + count - 1 < 16 or addr > 31)
                and not (addr == 16 and count == 16)
            ):
                return bytes([fc | 0x80, 0x02])
            if _splits_composite(addr, count, self.hr_composites):
                return bytes([fc | 0x80, 0x02])
            vals = []
            for a in range(addr, addr + count):
                if a not in self.holding_regs:
                    return bytes([fc | 0x80, 0x02])
                vals.append(self.holding_regs[a] & 0xFFFF)
            return struct.pack(f">BB{count}H", fc, count * 2, *vals)

        if fc == FC_WRITE_SINGLE_REGISTER:
            addr, val = struct.unpack(">HH", pdu[1:5])
            if _splits_composite(addr, 1, self.hr_composites):
                return bytes([fc | 0x80, 0x02])
            if addr not in self.holding_regs:
                return bytes([fc | 0x80, 0x02])
            self.holding_regs[addr] = val
            self.write_log.append((fc, addr, [val]))
            return struct.pack(">BHH", fc, addr, val)

        if fc == FC_WRITE_MULTIPLE_REGISTERS:
            addr, count, bc = struct.unpack(">HHB", pdu[1:6])
            if bc != count * 2:
                return bytes([fc | 0x80, 0x03])
            if _splits_composite(addr, count, self.hr_composites):
                return bytes([fc | 0x80, 0x02])
            vals = list(struct.unpack(f">{count}H", pdu[6 : 6 + bc]))
            for offset in range(len(vals)):
                if (addr + offset) not in self.holding_regs:
                    return bytes([fc | 0x80, 0x02])
            for offset, v in enumerate(vals):
                self.holding_regs[addr + offset] = v
            self.write_log.append((fc, addr, vals))
            return struct.pack(">BHH", fc, addr, count)

        return bytes([fc | 0x80, 0x01])

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._writers.add(writer)
        try:
            while True:
                if self.protocol == PROTOCOL_TCP:
                    try:
                        hdr = await reader.readexactly(7)
                    except asyncio.IncompleteReadError:
                        return
                    tx_id, proto, length, uid = struct.unpack(">HHHB", hdr)
                    pdu = await reader.readexactly(length - 1)
                    resp_pdu = (
                        bytes([pdu[0] | 0x80, 0x0B])
                        if uid != self.unit_id
                        else self._process_pdu(pdu)
                    )
                    if self.response_delay_s > 0:
                        await asyncio.sleep(self.response_delay_s)
                    if (
                        pdu[0] in (FC_WRITE_SINGLE_REGISTER, FC_WRITE_MULTIPLE_REGISTERS)
                        and self.drop_next_write_response_s > 0
                    ):
                        delay = self.drop_next_write_response_s
                        self.drop_next_write_response_s = 0.0
                        await asyncio.sleep(delay)
                    resp_tx_id = tx_id
                    if self.wrong_next_tcp_tx_id:
                        self.wrong_next_tcp_tx_id = False
                        resp_tx_id = (tx_id % 0xFFFF) + 1
                    resp_hdr = struct.pack(">HHHB", resp_tx_id, proto, len(resp_pdu) + 1, uid)
                    frame = resp_hdr + resp_pdu
                    if self.truncate_next_response_bytes is not None:
                        n = self.truncate_next_response_bytes
                        self.truncate_next_response_bytes = None
                        writer.write(frame[:n])
                        await writer.drain()
                        return
                    writer.write(frame)
                    await writer.drain()
                else:
                    # Modbus RTU over TCP
                    try:
                        prefix = await reader.readexactly(2)
                    except asyncio.IncompleteReadError:
                        return
                    uid, fc = prefix[0], prefix[1]
                    if fc in (
                        FC_READ_HOLDING_REGISTERS,
                        FC_READ_INPUT_REGISTERS,
                        FC_WRITE_SINGLE_REGISTER,
                    ):
                        rest = await reader.readexactly(6)
                        raw = prefix + rest
                    elif fc == FC_WRITE_MULTIPLE_REGISTERS:
                        meta = await reader.readexactly(5)
                        bc = meta[4]
                        rest = await reader.readexactly(bc + 2)
                        raw = prefix + meta + rest
                    else:
                        return
                    payload = raw[:-2]
                    rx_crc = struct.unpack("<H", raw[-2:])[0]
                    if crc16_modbus(payload) != rx_crc:
                        return
                    resp_pdu = (
                        bytes([fc | 0x80, 0x0B])
                        if uid != self.unit_id
                        else self._process_pdu(payload[1:])
                    )
                    if self.response_delay_s > 0:
                        await asyncio.sleep(self.response_delay_s)
                    resp_body = bytes([uid]) + resp_pdu
                    crc = crc16_modbus(resp_body)
                    if self.corrupt_rtu_crc_count > 0:
                        self.corrupt_rtu_crc_count -= 1
                        crc ^= 0xFFFF
                    frame = resp_body + struct.pack("<H", crc)
                    if self.truncate_next_response_bytes is not None:
                        n = self.truncate_next_response_bytes
                        self.truncate_next_response_bytes = None
                        writer.write(frame[:n])
                        await writer.drain()
                        return
                    writer.write(frame)
                    await writer.drain()
        except (ConnectionError, OSError):
            return
        finally:
            self._writers.discard(writer)
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()


def build_futura_mock_server(
    *,
    word_order: str = WORD_ORDER_BIG,
    humi_uses_tenths: bool = True,
    with_coolbreeze: bool = True,
    with_variobreeze: bool = True,
) -> MockModbusServer:
    """Create a realistic Futura L + CoolBreeze + VarioBreeze + ALFA mock server."""
    ir: dict[int, int] = {}
    hr: dict[int, int] = {}

    def _put_u32(reg_map: dict[int, int], addr: int, val: int) -> None:
        w0, w1 = encode_uint32(val, word_order)
        reg_map[addr] = w0
        reg_map[addr + 1] = w1

    # Block IR 0..21
    ir[0] = 39  # fact_device_id = Futura
    _put_u32(ir, 1, 202601234)  # fact_serial_number
    ir[3], ir[4], ir[5] = 0xAA11, 0xBB22, 0xCC33  # MAC aa:11:bb:22:cc:33
    _put_u32(ir, 6, 0x00020100)  # hw_revision -> 2.01.00
    _put_u32(ir, 8, 0x00060701)  # firm_revision -> 6.07.01
    _put_u32(ir, 10, 0)
    _put_u32(ir, 12, 4)  # regmap v4
    ir[14] = 1  # Futura L
    cfg = (1 << 0) | (1 << 3) | (1 << 5) | (1 << 7)
    if with_coolbreeze:
        cfg |= (1 << 1) | (1 << 2) | (1 << 6)
    if with_variobreeze:
        cfg |= 1 << 4
    ir[15] = cfg
    # Mode: powered_on (bit 8) + time_program (bit 2)
    _put_u32(ir, 16, (1 << 8) | (1 << 2))
    _put_u32(ir, 18, 0)  # no errors
    _put_u32(ir, 20, 1 << 1)  # warning bit 1: filter clogged

    # Block IR 30..38 (Air telemetry)
    ir[30] = encode_int16(25)  # 2.5°C ambient
    ir[31] = encode_int16(205)  # 20.5°C fresh supply
    ir[32] = encode_int16(225)  # 22.5°C indoor extract
    ir[33] = encode_int16(55)  # 5.5°C waste exhaust
    ir[34] = encode_int16(810)  # 81.0% ambient
    ir[35] = encode_int16(465)  # 46.5% fresh
    ir[36] = encode_int16(490)  # 49.0% indoor
    ir[37] = encode_int16(720)  # 72.0% waste
    ir[38] = encode_int16(-99)  # external NTC disconnected sentinel

    # Block IR 40..52 (Performance, fans, IO, RTC)
    ir[40] = 62  # filter wear 62%
    ir[41] = 48  # 48 W power
    ir[42] = 1420  # 1420 W recovered heat
    ir[43] = 0  # 0 W electric heating
    ir[44] = 185  # 185 m3/h airflow
    ir[45] = 42  # supply fan PWM 42%
    ir[46] = 40  # exhaust fan PWM 40%
    ir[47] = 1650  # supply RPM
    ir[48] = 1610  # exhaust RPM
    ir[49] = 1200  # UIN1 1200 mV
    ir[50] = 0  # UIN2 0 mV
    ir[51] = 0b00100  # boost digital input active
    ir[52] = 3045  # RTC battery 3.045 V

    # Block IR 60..75 (RS-485 bus stats & connected modules)
    _put_u32(ir, 60, 123456)  # reads
    _put_u32(ir, 62, 5432)  # writes
    _put_u32(ir, 64, 3)  # fails
    ir[66] = 0b001  # UI #1 connected
    _put_u32(ir, 67, 0b00000010)  # CO2 sensor #2 connected
    ir[69] = 1 if with_coolbreeze else 0
    _put_u32(ir, 70, 0b00011111 if with_variobreeze else 0)  # 5 supply dampers
    _put_u32(ir, 72, 0b00000111 if with_variobreeze else 0)  # 3 exhaust dampers
    ir[74] = 0b0011 if with_variobreeze else 0  # 2 boost buttons
    ir[75] = 0b00000001  # ALFA #1 connected

    # Block IR 80 (vzv_identify)
    if with_variobreeze:
        ir[80] = (1 << 0) | (1 << 9)  # Supply zone 1 + Exhaust zone 2 identifying

    # Initialize unoccupied peripheral slots with zeros (real Futura returns 0 for empty slots,
    # while leaving unmapped gaps 155..159 and 166..169 unmapped to test strict gap compliance)
    for idx in range(3):
        for off in range(5):
            ir.setdefault(100 + idx * 5 + off, 0)
        hr.setdefault(100 + idx * 5, 0)
    for idx in range(8):
        for off in range(5):
            ir.setdefault(115 + idx * 5 + off, 0)
        hr.setdefault(115 + idx * 5, 0)
    for idx in range(8):
        for off in range(6):
            ir.setdefault(160 + idx * 10 + off, 0)
        hr.setdefault(160 + idx * 5, 0)
        hr.setdefault(162 + idx * 5, 0)

    # UI #1 (100..104)
    ir[100], ir[101], ir[102], ir[103], ir[104] = 11, 0, 620, encode_int16(218), 475
    # CO2 Sensor #2 (120..124)
    ir[120], ir[121], ir[122], ir[123], ir[124] = 22, 0, 740, encode_int16(221), 510
    # ALFA #1 (160..165)
    ir[160], ir[161], ir[162], ir[163], ir[164], ir[165] = (
        31,
        0,
        590,
        encode_int16(224),
        480,
        encode_int16(242),
    )

    # Holding Block 0..17
    hr[0] = 6  # Auto ventilation
    hr[1] = 0  # boost
    hr[2] = 0  # circulation
    hr[3] = 0  # overpressure
    hr[4] = 0  # night
    hr[5] = 0  # party
    _put_u32(hr, 6, 0)  # away begin
    _put_u32(hr, 8, 0)  # away end
    hr[10] = 220  # 22.0°C target
    hr[11] = 500 if humi_uses_tenths else 50  # comfort 50%
    hr[12] = 1  # time prog on
    hr[13] = 0  # antiradon off
    hr[14] = 1  # bypass on
    hr[15] = 1  # heating on
    hr[16] = 1 if with_coolbreeze else 0  # cooling on
    hr[17] = 1  # comfort on

    # VarioBreeze Holding Block 20..23
    if with_variobreeze:
        hr[20] = 1  # CO2 priority
        hr[21] = 0  # kitchenhood normally closed
        hr[22] = 60  # zone boost volume 60 m3/h
        hr[23] = 120  # kitchenhood boost volume 120 m3/h

    # Temp offsets
    hr[100] = encode_int16(-3)  # UI #1 -0.3°C
    hr[120] = encode_int16(5)  # CO2 sensor #2 +0.5°C
    hr[160] = encode_int16(-2)  # ALFA #1 -0.2°C
    hr[162] = encode_int16(4)  # ALFA #1 NTC +0.4°C

    # External Virtual Sensors 1..8 (HR 300..375)
    for slot in range(8):
        base = 300 + slot * 10
        for offset in range(6):
            hr[base + offset] = 0

    # External Virtual Buttons 1..8 (HR 400..473)
    for slot in range(8):
        base = 400 + slot * 10
        for offset in range(4):
            hr[base + offset] = 0

    # Access control HR 900, 920, 922
    hr[900] = 0
    hr[920] = 65535
    hr[922] = 300

    return MockModbusServer(
        protocol=PROTOCOL_TCP,
        unit_id=1,
        input_regs=ir,
        holding_regs=hr,
        ir_composites=FUTURA_IR_COMPOSITES,
        hr_composites=FUTURA_HR_COMPOSITES,
    )


def build_uti_mock_server(*, protocol: str = PROTOCOL_RTU_OVER_TCP) -> MockModbusServer:
    """Create a realistic UTI-INV-485(E) CoolBreeze inverter mock server."""
    # STATUS: COOL (1) + COMP (bit 15)
    status = 1 | (1 << 15)
    ir = {
        0: status,
        1: 18,  # CPOWER 18 / 30
        2: 0,  # ERRCODE 0 (OK)
        3: encode_int16(125),  # TEMPEXCH 12.5°C
        4: encode_int16(310),  # TEMPOUT 31.0°C
        5: 0x0106,  # FWVER 1.06
    }
    hr = {
        0: 1,  # MODE = COOL
        1: 18,  # POWER = 18
        # Config block HR 16..31 (must be read atomically!)
        16: 5,  # ADDRESS = 5
        17: 4,  # COMMSET = 19200_1S
        18: 0,  # MODELIM = unblocked
        19: 30,  # MAXCOOL = 30
        20: 30,  # MAXHEAT = 30
        21: 40,  # UNITCODE1 = 40
        22: 40,  # UNITCODE2 = 40 -> G09LUC/LTCA/LTCN
        23: 5,  # RESPDELAY = 5 (10 ms)
        24: 10,  # EXCHTCOOL = 10 (5.0°C)
        25: 120,  # EXCHTHEAT = 120 (60.0°C)
        26: 0,
        27: 0,
        28: 0,
        29: 0,  # LOCK = 0
        30: 0,
        31: 0,
    }
    return MockModbusServer(
        protocol=protocol,
        unit_id=5,
        input_regs=ir,
        holding_regs=hr,
        strict_uti_config_block=True,
    )
