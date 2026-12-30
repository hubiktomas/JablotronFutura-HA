"""Tests for pure-Python async Modbus TCP/RTU client and register codecs."""

from __future__ import annotations

import unittest

from tests.ha_stubs import install_stubs

install_stubs()

from custom_components.jablotron_futura.const import (  # noqa: E402
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
    WORD_ORDER_BIG,
    WORD_ORDER_LITTLE,
)
from custom_components.jablotron_futura.modbus import (  # noqa: E402
    AsyncModbusClient,
    ModbusConnectionError,
    ModbusExceptionError,
    ModbusProtocolError,
    ModbusTimeoutError,
    crc16_modbus,
)
from custom_components.jablotron_futura.registers import (  # noqa: E402
    compute_heat_recovery_efficiency,
    decode_external_sensor,
    decode_humidity_setpoint,
    decode_int16,
    decode_mac,
    decode_peripheral_input,
    decode_uint32,
    decode_uti_error,
    decode_uti_firmware,
    decode_uti_unit_type,
    decode_version_uint32,
    detect_word_order,
    encode_external_sensor,
    encode_humidity_setpoint,
    encode_int16,
    encode_uint32,
)
from tests.mock_modbus_server import (  # noqa: E402
    build_futura_mock_server,
    build_uti_mock_server,
)


class TestRegisterCodecs(unittest.TestCase):
    """Verify bit-exact register encoders, decoders, and lookup tables."""

    def test_int16_roundtrip(self) -> None:
        for val in (-32768, -990, -99, -1, 0, 1, 225, 32767):
            self.assertEqual(decode_int16(encode_int16(val)), val)

    def test_uint32_big_and_little(self) -> None:
        val = 0x12345678
        w0_b, w1_b = encode_uint32(val, WORD_ORDER_BIG)
        self.assertEqual((w0_b, w1_b), (0x1234, 0x5678))
        self.assertEqual(decode_uint32(w0_b, w1_b, WORD_ORDER_BIG), val)

        w0_l, w1_l = encode_uint32(val, WORD_ORDER_LITTLE)
        self.assertEqual((w0_l, w1_l), (0x5678, 0x1234))
        self.assertEqual(decode_uint32(w0_l, w1_l, WORD_ORDER_LITTLE), val)

    def test_detect_word_order_big_and_little(self) -> None:
        srv_big = build_futura_mock_server(word_order=WORD_ORDER_BIG)
        sys_big = [srv_big.input_regs[i] for i in range(22)]
        bus_big = [srv_big.input_regs[i] for i in range(60, 76)]
        self.assertEqual(detect_word_order(sys_big, bus_big), WORD_ORDER_BIG)

        srv_lit = build_futura_mock_server(word_order=WORD_ORDER_LITTLE)
        sys_lit = [srv_lit.input_regs[i] for i in range(22)]
        bus_lit = [srv_lit.input_regs[i] for i in range(60, 76)]
        self.assertEqual(detect_word_order(sys_lit, bus_lit), WORD_ORDER_LITTLE)

    def test_mac_decoding(self) -> None:
        self.assertEqual(decode_mac([0xAA11, 0xBB22, 0xCC33]), "aa:11:bb:22:cc:33")

    def test_humidity_autoscale(self) -> None:
        self.assertEqual(decode_humidity_setpoint(500), (50, True))
        self.assertEqual(decode_humidity_setpoint(50), (50, False))
        self.assertEqual(encode_humidity_setpoint(75, uses_tenths=True), 750)
        self.assertEqual(encode_humidity_setpoint(75, uses_tenths=False), 75)

    def test_heat_recovery_efficiency(self) -> None:
        # (20.5 - 2.5) / (22.5 - 2.5) = 18 / 20 = 90.0%
        self.assertEqual(compute_heat_recovery_efficiency(2.5, 20.5, 22.5), 90.0)
        # Suppressed when bypass open, reheater active, coolbreeze active, outside passive bounds, or delta < 2°C
        self.assertIsNone(
            compute_heat_recovery_efficiency(2.5, 20.5, 22.5, bypass_open=True)
        )
        self.assertIsNone(
            compute_heat_recovery_efficiency(2.5, 20.5, 22.5, heating_power_w=500)
        )
        self.assertIsNone(
            compute_heat_recovery_efficiency(2.5, 20.5, 22.5, coolbreeze_active=True)
        )
        self.assertIsNone(compute_heat_recovery_efficiency(2.5, 25.0, 22.5))
        self.assertIsNone(compute_heat_recovery_efficiency(21.5, 22.0, 22.5))
        self.assertIsNone(compute_heat_recovery_efficiency(None, 20.0, 22.0))

    def test_version_and_peripheral_edge_cases(self) -> None:
        self.assertEqual(decode_version_uint32(500), "500")
        self.assertEqual(decode_version_uint32(0), "0")
        self.assertEqual(decode_mac([0x1122]), "")
        self.assertEqual(decode_uti_error(0x9999)[0], "0x9999")
        self.assertIn("Unknown", decode_uti_unit_type(1, 2))
        # Negative -9.9°C on ALFA NTC must NOT be filtered as disconnected
        reading = decode_peripheral_input(1, "alfa", [31, 0b111, 500, 210, 480, encode_int16(-99)])
        self.assertEqual(reading.ntc_temperature_c, -9.9)
        self.assertTrue(reading.ignore_co2)
        self.assertFalse(reading.ignore_temp)
        self.assertFalse(reading.ignore_humidity)
        # Disconnected -990 sentinel on ALFA NTC returns None
        reading2 = decode_peripheral_input(
            1, "ui", [11, 0b111, 0xFFFF, encode_int16(-990), 0xFFFF]
        )
        self.assertIsNone(reading2.co2_ppm)
        self.assertIsNone(reading2.temperature_c)
        self.assertIsNone(reading2.humidity_pct)
        self.assertTrue(reading2.ignore_temp)
        self.assertTrue(reading2.ignore_humidity)

    def test_external_sensor_codec(self) -> None:
        regs = encode_external_sensor(
            present=True, temperature_c=22.4, humidity_pct=48, co2_ppm=None, floor_temperature_c=25.1
        )
        # Bit 2 (CO2 invalid) should be set; bits 0, 1, 3 clear
        self.assertEqual(regs[0], 1)
        self.assertEqual(regs[1], 1 << 2)
        decoded = decode_external_sensor(1, regs)
        self.assertTrue(decoded.present)
        self.assertEqual(decoded.temperature_c, 22.4)
        self.assertEqual(decoded.humidity_pct, 48)
        self.assertIsNone(decoded.co2_ppm)
        self.assertEqual(decoded.floor_temperature_c, 25.1)

    def test_uti_lookup_tables(self) -> None:
        self.assertEqual(decode_uti_error(0), ("OK", "No error"))
        self.assertEqual(decode_uti_error(0xE113), ("E.11.3", "Serial communication error"))
        self.assertEqual(decode_uti_error(0xEA51), ("E.A5.1", "Low pressure error"))
        self.assertEqual(decode_uti_unit_type(40, 40), "G09LUC/LTCA/LTCN")
        self.assertEqual(decode_uti_unit_type(0, 1), "WOYA-xxxKLT(R32)")
        self.assertEqual(decode_uti_firmware(0x0106), "1.06")

    def test_crc16_known_modbus_vector(self) -> None:
        # Standard Modbus RTU test frame: slave=1, fc=3, addr=0, qty=10 -> CRC 0xCDC5 (C5 CD on wire)
        frame = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])
        self.assertEqual(crc16_modbus(frame), 0xCDC5)


class TestAsyncModbusClient(unittest.IsolatedAsyncioTestCase):
    """End-to-end loopback tests for TCP and RTU-over-TCP framing & data integrity."""

    async def test_tcp_reads_writes_and_integrity_rejection(self) -> None:
        server = build_futura_mock_server()
        await server.start()
        client = AsyncModbusClient("127.0.0.1", server.port, unit_id=1, protocol=PROTOCOL_TCP)
        try:
            sys_regs = await client.async_read_input_registers(0, 22)
            self.assertEqual(sys_regs[0], 39)

            # Splitting uint32 (reading only IR 1 without IR 2) must raise ILLEGAL_DATA_ADDRESS
            with self.assertRaises(ModbusExceptionError) as ctx:
                await client.async_read_input_registers(1, 1)
            self.assertEqual(ctx.exception.exception_code, 0x02)

            # Reading across unmapped gap (IR 21..30) must raise ILLEGAL_DATA_ADDRESS
            with self.assertRaises(ModbusExceptionError) as ctx2:
                await client.async_read_input_registers(21, 10)
            self.assertEqual(ctx2.exception.exception_code, 0x02)

            # Single-register FC 06 write & multi-register FC 16 write
            await client.async_write_register(10, 235)
            self.assertEqual(server.holding_regs[10], 235)

            await client.async_write_registers(6, [0x1111, 0x2222, 0x3333, 0x4444])
            self.assertEqual(server.holding_regs[6], 0x1111)
            self.assertEqual(server.holding_regs[9], 0x4444)
            self.assertGreaterEqual(client.metrics.reads, 1)
            self.assertEqual(client.metrics.writes, 2)
        finally:
            await client.async_close()
            await server.stop()

    async def test_rtu_over_tcp_uti_inv_485(self) -> None:
        server = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await server.start()
        client = AsyncModbusClient(
            "127.0.0.1", server.port, unit_id=5, protocol=PROTOCOL_RTU_OVER_TCP
        )
        try:
            ir = await client.async_read_input_registers(0, 6)
            self.assertEqual(ir[1], 18)
            self.assertEqual(ir[5], 0x0106)

            # UTI-INV-485 requires reading HR 16..31 as exact block (16, 16)
            with self.assertRaises(ModbusExceptionError):
                await client.async_read_holding_registers(16, 4)

            cfg = await client.async_read_holding_registers(16, 16)
            self.assertEqual(cfg[5], 40)
            self.assertEqual(cfg[6], 40)

            await client.async_write_register(1, 25)
            self.assertEqual(server.holding_regs[1], 25)
        finally:
            await client.async_close()
            await server.stop()

    async def test_stale_socket_automatic_reconnect(self) -> None:
        server = build_futura_mock_server()
        await server.start()
        client = AsyncModbusClient("127.0.0.1", server.port, unit_id=1, protocol=PROTOCOL_TCP)
        try:
            regs1 = await client.async_read_input_registers(30, 9)
            self.assertEqual(regs1[0], 25)
            # Simulate server dropping idle keepalive socket by closing the client transport abruptly
            assert client._writer is not None
            client._writer.close()
            await client._writer.wait_closed()
            # Next read must seamlessly reconnect and succeed!
            regs2 = await client.async_read_input_registers(30, 9)
            self.assertEqual(regs2[0], 25)
        finally:
            await client.async_close()
            await server.stop()

    async def test_client_validation_and_protocol_errors(self) -> None:
        with self.assertRaises(ValueError):
            AsyncModbusClient("127.0.0.1", 502, protocol="invalid")

        server = build_futura_mock_server()
        await server.start()
        client = AsyncModbusClient("127.0.0.1", server.port, unit_id=1, protocol=PROTOCOL_TCP)
        try:
            await client.async_connect()
            self.assertTrue(client.is_connected)
            with self.assertRaises(ValueError):
                await client.async_read_input_registers(-1, 1)
            with self.assertRaises(ValueError):
                await client.async_read_input_registers(0, 126)
            with self.assertRaises(ValueError):
                await client.async_write_register(70000, 1)
            with self.assertRaises(ValueError):
                await client.async_write_registers(0, [])
            with self.assertRaises(ValueError):
                await client.async_read_input_registers(0, 1, unit_id=300)
            # Wrong unit ID triggers ModbusExceptionError (0x0B)
            with self.assertRaises(ModbusExceptionError) as ctx:
                await client.async_read_input_registers(0, 1, unit_id=99)
            self.assertEqual(ctx.exception.exception_code, 0x0B)
            # Static PDU checks
            with self.assertRaises(ModbusProtocolError):
                client._check_pdu_exception(3, b"")
            with self.assertRaises(ModbusProtocolError):
                client._check_pdu_exception(3, bytes([4, 0]))
            self.assertTrue(issubclass(ModbusTimeoutError, ModbusConnectionError))
        finally:
            await client.async_close()
            await server.stop()


if __name__ == "__main__":
    unittest.main()
