"""Zero-dependency pure-Python asyncio Modbus TCP & RTU-over-TCP client.

Designed specifically for the Jablotron Futura single-socket Modbus TCP server
(FU_DOC_TCP_CS40.pdf v4.00) and optional direct UTI-INV-485(E) CoolBreeze
inverter bridges (Modbus TCP or Modbus RTU over TCP).

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

import asyncio
import logging
import struct
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass

from .const import (
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DEFAULT_UNIT_ID,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)

_LOGGER = logging.getLogger(__name__)

FC_READ_HOLDING_REGISTERS = 0x03
FC_READ_INPUT_REGISTERS = 0x04
FC_WRITE_SINGLE_REGISTER = 0x06
FC_WRITE_MULTIPLE_REGISTERS = 0x10

MODBUS_EXCEPTION_NAMES: dict[int, str] = {
    0x01: "ILLEGAL_FUNCTION",
    0x02: "ILLEGAL_DATA_ADDRESS",
    0x03: "ILLEGAL_DATA_VALUE",
    0x04: "SERVER_DEVICE_FAILURE",
    0x05: "ACKNOWLEDGE",
    0x06: "SERVER_DEVICE_BUSY",
    0x08: "MEMORY_PARITY_ERROR",
    0x0A: "GATEWAY_PATH_UNAVAILABLE",
    0x0B: "GATEWAY_TARGET_FAILED_TO_RESPOND",
}


class ModbusError(Exception):
    """Base exception for Modbus communication errors."""


class ModbusConnectionError(ModbusError):
    """Raised on TCP connection, timeout, or socket I/O failures."""


class ModbusTimeoutError(ModbusConnectionError):
    """Raised when a Modbus request/response times out after bytes may have been sent."""


class ModbusProtocolError(ModbusError):
    """Raised when a malformed Modbus TCP/RTU response is received."""


class ModbusExceptionError(ModbusError):
    """Raised when the Modbus server responds with a protocol exception code."""

    def __init__(self, function_code: int, exception_code: int) -> None:
        self.function_code = function_code
        self.exception_code = exception_code
        self.exception_name = MODBUS_EXCEPTION_NAMES.get(
            exception_code, f"UNKNOWN_0x{exception_code:02X}"
        )
        super().__init__(
            f"Modbus exception on FC 0x{function_code:02X}: "
            f"{self.exception_name} (code {exception_code})"
        )


@dataclass
class ModbusMetrics:
    """Operational telemetry counters for diagnostics."""

    reads: int = 0
    writes: int = 0
    errors: int = 0
    exception_errors: int = 0
    reconnects: int = 0
    last_latency_ms: float = 0.0
    connected: bool = False


def crc16_modbus(data: bytes) -> int:
    """Compute standard Modbus RTU CRC-16 (polynomial 0xA001, init 0xFFFF)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


class AsyncModbusClient:
    """Single-socket, write-prioritized asyncio Modbus TCP / RTU-over-TCP client."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        unit_id: int = DEFAULT_UNIT_ID,
        protocol: str = PROTOCOL_TCP,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if protocol not in (PROTOCOL_TCP, PROTOCOL_RTU_OVER_TCP):
            raise ValueError(f"Unsupported Modbus protocol: {protocol}")
        self.host = host
        self.port = int(port)
        self.unit_id = int(unit_id)
        self.protocol = protocol
        self.timeout = float(timeout)

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._tx_id: int = 0
        self._connect_generation: int = 0
        self._io_lock = asyncio.Lock()
        self._write_waiters: int = 0
        self._no_writes_event = asyncio.Event()
        self._no_writes_event.set()
        self.metrics = ModbusMetrics()

    @property
    def connection_generation(self) -> int:
        """Monotonic counter incremented on every newly established TCP connection."""
        return self._connect_generation

    @property
    def is_connected(self) -> bool:
        """Return True if an active TCP transport is open."""
        return (
            self._reader is not None
            and self._writer is not None
            and not self._writer.is_closing()
        )

    async def async_yield_to_writes(self) -> None:
        """Allow pending user write commands to run before the next poll block."""
        if self._write_waiters > 0:
            await self._no_writes_event.wait()

    async def async_connect(self) -> None:
        """Open a TCP connection if not already connected."""
        async with self._io_lock:
            await self._ensure_connected_locked()

    async def async_close(self) -> None:
        """Close the underlying TCP socket cleanly."""
        async with self._io_lock:
            await self._close_locked()

    async def _ensure_connected_locked(self) -> None:
        """Ensure an open TCP connection while holding `_io_lock`."""
        if self.is_connected:
            return
        await self._close_locked()
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.timeout,
            )
        except TimeoutError as err:
            self.metrics.errors += 1
            raise ModbusConnectionError(
                f"Timed out connecting to {self.host}:{self.port}"
            ) from err
        except OSError as err:
            self.metrics.errors += 1
            raise ModbusConnectionError(
                f"Failed to connect to {self.host}:{self.port}: {err}"
            ) from err

        self._reader = reader
        self._writer = writer
        self._connect_generation += 1
        self.metrics.connected = True

    def _abort_transport_sync(self) -> asyncio.StreamWriter | None:
        """Synchronously detach and initiate close on the active socket (cancellation-safe)."""
        writer = self._writer
        self._reader = None
        self._writer = None
        self.metrics.connected = False
        if writer is not None:
            with suppress(Exception):
                writer.close()
        return writer

    async def _close_locked(self) -> None:
        """Close active stream writer while holding `_io_lock`."""
        writer = self._abort_transport_sync()
        if writer is not None:
            with suppress(Exception):
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)

    def _next_tx_id(self) -> int:
        """Return next 16-bit Modbus TCP transaction identifier (1..65535)."""
        self._tx_id = (self._tx_id % 0xFFFF) + 1
        return self._tx_id

    async def _exchange_pdu(
        self,
        pdu: bytes,
        *,
        unit_id: int | None = None,
        is_write: bool = False,
        auth_check: Callable[[int], tuple[int, int] | None] | None = None,
        on_auth_sent: Callable[[int], None] | None = None,
    ) -> bytes:
        """Send one Modbus PDU and return the response PDU with one reconnect retry."""
        uid = self.unit_id if unit_id is None else int(unit_id)
        if not 0 <= uid <= 255:
            raise ValueError(f"Modbus unit_id out of range (0..255): {uid}")

        if is_write:
            self._write_waiters += 1
            self._no_writes_event.clear()
        else:
            await self.async_yield_to_writes()

        try:
            async with self._io_lock:
                return await self._exchange_locked(
                    pdu,
                    uid=uid,
                    is_write=is_write,
                    auth_check=auth_check,
                    on_auth_sent=on_auth_sent,
                )
        finally:
            if is_write:
                self._write_waiters -= 1
                if self._write_waiters == 0:
                    self._no_writes_event.set()

    async def _roundtrip_locked(self, uid: int, pdu: bytes) -> bytes:
        """Dispatch one TCP or RTU-over-TCP roundtrip under `_io_lock`."""
        return (
            await self._roundtrip_tcp_locked(uid, pdu)
            if self.protocol == PROTOCOL_TCP
            else await self._roundtrip_rtu_locked(uid, pdu)
        )

    async def _exchange_locked(
        self,
        pdu: bytes,
        *,
        uid: int,
        is_write: bool,
        auth_check: Callable[[int], tuple[int, int] | None] | None = None,
        on_auth_sent: Callable[[int], None] | None = None,
    ) -> bytes:
        """Execute a request/response cycle under `_io_lock` with single-socket reconnect.

        Any cancellation or incomplete roundtrip immediately aborts the underlying TCP
        transport so unread response bytes can never desynchronise subsequent requests.
        """
        last_err: ModbusError | None = None
        for attempt in range(2):
            was_connected = self.is_connected
            await self._ensure_connected_locked()
            t0 = time.monotonic()
            completed = False
            try:
                if is_write and auth_check is not None:
                    auth_reg = auth_check(self._connect_generation)
                    if auth_reg is not None:
                        auth_pdu = struct.pack(
                            ">BHH",
                            FC_WRITE_SINGLE_REGISTER,
                            auth_reg[0] & 0xFFFF,
                            auth_reg[1] & 0xFFFF,
                        )
                        auth_resp = await self._roundtrip_locked(uid, auth_pdu)
                        if len(auth_resp) != 5:
                            raise ModbusProtocolError(
                                f"Unexpected FC 06 auth response length: got {len(auth_resp)}"
                            )
                        self.metrics.writes += 1
                        if on_auth_sent is not None:
                            on_auth_sent(self._connect_generation)

                resp_pdu = await self._roundtrip_locked(uid, pdu)
                completed = True
                self.metrics.last_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                if is_write:
                    self.metrics.writes += 1
                else:
                    self.metrics.reads += 1
                return resp_pdu
            except ModbusExceptionError:
                completed = True
                self.metrics.exception_errors += 1
                raise
            except (ModbusConnectionError, ModbusProtocolError) as err:
                completed = True
                last_err = err
                self.metrics.errors += 1
                await self._close_locked()
                # Reconnect once on reads, or on writes ONLY when a prior keepalive socket
                # broke/closed (never after a timeout or protocol error where the write may
                # already have executed on the device).
                can_retry_write = (
                    is_write
                    and was_connected
                    and isinstance(err, ModbusConnectionError)
                    and not isinstance(err, ModbusTimeoutError)
                )
                if attempt == 0 and (not is_write or can_retry_write):
                    self.metrics.reconnects += 1
                    _LOGGER.debug(
                        "Modbus reconnect retry (%s:%d): %s", self.host, self.port, err
                    )
                    continue
                raise
            finally:
                if not completed:
                    # Cancellation or unexpected error mid-flight: close transport
                    # synchronously so no buffered reply leaks into the next request.
                    self._abort_transport_sync()

        if last_err is not None:
            raise last_err
        raise ModbusConnectionError(f"Modbus request failed ({self.host}:{self.port})")

    async def _roundtrip_tcp_locked(self, uid: int, pdu: bytes) -> bytes:
        """Send/receive a single Modbus TCP ADU."""
        reader, writer = self._reader, self._writer
        if reader is None or writer is None:
            raise ModbusConnectionError(
                f"Modbus TCP socket is not connected ({self.host}:{self.port})"
            )
        tx_id = self._next_tx_id()
        mbap = struct.pack(">HHHB", tx_id, 0, len(pdu) + 1, uid)
        try:
            writer.write(mbap + pdu)
            await asyncio.wait_for(writer.drain(), timeout=self.timeout)
            hdr = await asyncio.wait_for(
                reader.readexactly(7), timeout=self.timeout
            )
            rx_tx, rx_proto, rx_len, rx_uid = struct.unpack(">HHHB", hdr)
            if rx_proto != 0:
                raise ModbusProtocolError(f"Invalid Modbus TCP protocol ID: {rx_proto}")
            if rx_len < 2 or rx_len > 260:
                raise ModbusProtocolError(f"Invalid Modbus TCP length: {rx_len}")
            resp_pdu = await asyncio.wait_for(
                reader.readexactly(rx_len - 1), timeout=self.timeout
            )
        except TimeoutError as err:
            raise ModbusTimeoutError(
                f"Modbus TCP timeout waiting for response from {self.host}:{self.port}"
            ) from err
        except (asyncio.IncompleteReadError, OSError) as err:
            raise ModbusConnectionError(
                f"Modbus TCP socket error ({self.host}:{self.port}): {err}"
            ) from err

        if rx_tx != tx_id:
            raise ModbusProtocolError(
                f"Modbus TCP transaction ID mismatch: expected {tx_id}, got {rx_tx}"
            )
        if rx_uid != uid:
            raise ModbusProtocolError(
                f"Modbus TCP unit ID mismatch: expected {uid}, got {rx_uid}"
            )

        self._check_pdu_exception(pdu[0], resp_pdu)
        return resp_pdu

    async def _roundtrip_rtu_locked(self, uid: int, pdu: bytes) -> bytes:
        """Send/receive a single Modbus RTU frame over a raw TCP socket."""
        reader, writer = self._reader, self._writer
        if reader is None or writer is None:
            raise ModbusConnectionError(
                f"Modbus RTU-over-TCP socket is not connected ({self.host}:{self.port})"
            )
        body = bytes([uid]) + pdu
        frame = body + struct.pack("<H", crc16_modbus(body))
        try:
            writer.write(frame)
            await asyncio.wait_for(writer.drain(), timeout=self.timeout)
            prefix = await asyncio.wait_for(
                reader.readexactly(2), timeout=self.timeout
            )
            rx_uid, rx_fc = prefix[0], prefix[1]
            if rx_fc & 0x80:
                rest = await asyncio.wait_for(
                    reader.readexactly(3), timeout=self.timeout
                )
                raw = prefix + rest
                payload = raw[:-2]
                rx_crc = struct.unpack("<H", raw[-2:])[0]
                if crc16_modbus(payload) != rx_crc:
                    raise ModbusProtocolError("Modbus RTU CRC mismatch on exception frame")
                if rx_uid != uid:
                    raise ModbusProtocolError(
                        f"Modbus RTU unit ID mismatch: expected {uid}, got {rx_uid}"
                    )
                raise ModbusExceptionError(rx_fc & 0x7F, rest[0])

            if rx_fc in (FC_READ_HOLDING_REGISTERS, FC_READ_INPUT_REGISTERS):
                bc_raw = await asyncio.wait_for(
                    reader.readexactly(1), timeout=self.timeout
                )
                byte_count = bc_raw[0]
                tail = await asyncio.wait_for(
                    reader.readexactly(byte_count + 2), timeout=self.timeout
                )
                raw = prefix + bc_raw + tail
            elif rx_fc in (FC_WRITE_SINGLE_REGISTER, FC_WRITE_MULTIPLE_REGISTERS):
                tail = await asyncio.wait_for(
                    reader.readexactly(6), timeout=self.timeout
                )
                raw = prefix + tail
            else:
                raise ModbusProtocolError(f"Unsupported Modbus RTU response FC 0x{rx_fc:02X}")
        except TimeoutError as err:
            raise ModbusTimeoutError(
                f"Modbus RTU-over-TCP timeout from {self.host}:{self.port}"
            ) from err
        except (asyncio.IncompleteReadError, OSError) as err:
            raise ModbusConnectionError(
                f"Modbus RTU-over-TCP socket error ({self.host}:{self.port}): {err}"
            ) from err

        payload = raw[:-2]
        rx_crc = struct.unpack("<H", raw[-2:])[0]
        if crc16_modbus(payload) != rx_crc:
            raise ModbusProtocolError("Modbus RTU CRC-16 verification failed")
        if rx_uid != uid:
            raise ModbusProtocolError(
                f"Modbus RTU unit ID mismatch: expected {uid}, got {rx_uid}"
            )
        resp_pdu = payload[1:]
        self._check_pdu_exception(pdu[0], resp_pdu)
        return resp_pdu

    @staticmethod
    def _check_pdu_exception(expected_fc: int, resp_pdu: bytes) -> None:
        """Validate response function code and raise ModbusExceptionError on error bit."""
        if not resp_pdu:
            raise ModbusProtocolError("Empty Modbus response PDU")
        rx_fc = resp_pdu[0]
        if rx_fc == (expected_fc | 0x80):
            exc_code = resp_pdu[1] if len(resp_pdu) >= 2 else 0
            raise ModbusExceptionError(expected_fc, exc_code)
        if rx_fc != expected_fc:
            raise ModbusProtocolError(
                f"Unexpected Modbus function code: expected 0x{expected_fc:02X}, got 0x{rx_fc:02X}"
            )

    async def async_read_input_registers(
        self,
        address: int,
        count: int,
        *,
        unit_id: int | None = None,
    ) -> list[int]:
        """Read `count` contiguous 16-bit input registers (Function Code 04)."""
        return await self._async_read_registers(
            FC_READ_INPUT_REGISTERS, address, count, unit_id=unit_id
        )

    async def async_read_holding_registers(
        self,
        address: int,
        count: int,
        *,
        unit_id: int | None = None,
    ) -> list[int]:
        """Read `count` contiguous 16-bit holding registers (Function Code 03)."""
        return await self._async_read_registers(
            FC_READ_HOLDING_REGISTERS, address, count, unit_id=unit_id
        )

    async def _async_read_registers(
        self,
        fc: int,
        address: int,
        count: int,
        *,
        unit_id: int | None = None,
    ) -> list[int]:
        """Shared implementation for FC 03 and FC 04 reads."""
        if not 0 <= address <= 0xFFFF:
            raise ValueError(f"Register address out of range: {address}")
        if not 1 <= count <= 125:
            raise ValueError(f"Register read count must be 1..125, got {count}")

        pdu = struct.pack(">BHH", fc, address, count)
        resp = await self._exchange_pdu(pdu, unit_id=unit_id, is_write=False)
        if len(resp) < 2:
            raise ModbusProtocolError("Truncated register read response")
        byte_count = resp[1]
        expected_bytes = count * 2
        if byte_count != expected_bytes or len(resp) != 2 + expected_bytes:
            raise ModbusProtocolError(
                f"Register read length mismatch: expected {expected_bytes} bytes, "
                f"got byte_count={byte_count}, len={len(resp) - 2}"
            )
        return list(struct.unpack(f">{count}H", resp[2:]))

    async def async_write_register(
        self,
        address: int,
        value: int,
        *,
        unit_id: int | None = None,
        auth_check: Callable[[int], tuple[int, int] | None] | None = None,
        on_auth_sent: Callable[[int], None] | None = None,
    ) -> None:
        """Write a single 16-bit holding register (Function Code 06)."""
        if not 0 <= address <= 0xFFFF:
            raise ValueError(f"Register address out of range: {address}")
        raw_val = int(value) & 0xFFFF
        pdu = struct.pack(">BHH", FC_WRITE_SINGLE_REGISTER, address, raw_val)
        resp = await self._exchange_pdu(
            pdu,
            unit_id=unit_id,
            is_write=True,
            auth_check=auth_check,
            on_auth_sent=on_auth_sent,
        )
        if len(resp) != 5:
            raise ModbusProtocolError(
                f"Unexpected FC 06 response length: expected 5, got {len(resp)}"
            )
        rx_addr, rx_val = struct.unpack(">HH", resp[1:5])
        if rx_addr != address or rx_val != raw_val:
            raise ModbusProtocolError(
                f"FC 06 echo mismatch: expected ({address}, {raw_val}), got ({rx_addr}, {rx_val})"
            )

    async def async_write_registers(
        self,
        address: int,
        values: Sequence[int],
        *,
        unit_id: int | None = None,
        auth_check: Callable[[int], tuple[int, int] | None] | None = None,
        on_auth_sent: Callable[[int], None] | None = None,
    ) -> None:
        """Write contiguous 16-bit holding registers atomically (Function Code 16)."""
        if not 0 <= address <= 0xFFFF:
            raise ValueError(f"Register address out of range: {address}")
        count = len(values)
        if not 1 <= count <= 123:
            raise ValueError(f"Register write count must be 1..123, got {count}")
        encoded = [int(v) & 0xFFFF for v in values]
        pdu = struct.pack(
            f">BHHB{count}H",
            FC_WRITE_MULTIPLE_REGISTERS,
            address,
            count,
            count * 2,
            *encoded,
        )
        resp = await self._exchange_pdu(
            pdu,
            unit_id=unit_id,
            is_write=True,
            auth_check=auth_check,
            on_auth_sent=on_auth_sent,
        )
        if len(resp) != 5:
            raise ModbusProtocolError(
                f"Unexpected FC 16 response length: expected 5, got {len(resp)}"
            )
        rx_addr, rx_count = struct.unpack(">HH", resp[1:5])
        if rx_addr != address or rx_count != count:
            raise ModbusProtocolError(
                f"FC 16 echo mismatch: expected ({address}, {count}), got ({rx_addr}, {rx_count})"
            )
