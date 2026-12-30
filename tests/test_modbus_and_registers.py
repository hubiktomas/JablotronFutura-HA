"""Tests for pure-Python async Modbus TCP/RTU client and register codecs."""

from __future__ import annotations

import asyncio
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
    FUT_ERROR_BITS,
    compute_heat_recovery_efficiency,
    decode_active_bits,
    decode_external_sensor,
    decode_humidity_setpoint,
    decode_int16,
    decode_mac,
    decode_peripheral_input,
    decode_temp_tenths,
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

    def test_temp_sentinels_and_unknown_fault_bits(self) -> None:
        # Invalid int16 sentinels 0x7FFF (32767) and 0x8000 (-32768) decode to None
        self.assertIsNone(decode_temp_tenths(0x7FFF))
        self.assertIsNone(decode_temp_tenths(0x8000))
        self.assertEqual(decode_temp_tenths(encode_int16(-99)), -9.9)
        self.assertIsNone(decode_temp_tenths(encode_int16(-99), extra_sentinels=(-99, -990)))
        # Unknown high-word error bits must be surfaced instead of silently dropped
        active = decode_active_bits((1 << 0) | (1 << 25), FUT_ERROR_BITS)
        self.assertIn("Ambient air temp/humidity sensor error", active)
        self.assertIn("Unknown flag (bit 25)", active)

    def test_word_order_ignores_error_warning_high_words(self) -> None:
        srv_lit = build_futura_mock_server(word_order=WORD_ORDER_LITTLE)
        # Set high-word bits in error/warning registers (CDAB: high word at +1)
        w0, w1 = encode_uint32(1 << 24, WORD_ORDER_LITTLE)
        srv_lit.input_regs[18], srv_lit.input_regs[19] = w0, w1
        srv_lit.input_regs[20], srv_lit.input_regs[21] = w0, w1
        sys_lit = [srv_lit.input_regs[i] for i in range(22)]
        bus_lit = [srv_lit.input_regs[i] for i in range(60, 76)]
        self.assertEqual(detect_word_order(sys_lit, bus_lit), WORD_ORDER_LITTLE)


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

    async def test_cancellation_aborts_socket_tcp_and_rtu(self) -> None:
        """Cancelling an in-flight read closes the socket so next request never reads stale bytes."""
        for protocol, unit_id, build_srv in (
            (PROTOCOL_TCP, 1, lambda: build_futura_mock_server()),
            (PROTOCOL_RTU_OVER_TCP, 5, lambda: build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)),
        ):
            server = build_srv()
            server.response_delay_s = 0.25
            await server.start()
            client = AsyncModbusClient("127.0.0.1", server.port, unit_id=unit_id, protocol=protocol)
            try:
                read_addr, read_cnt = (30, 4) if protocol == PROTOCOL_TCP else (0, 6)
                task = asyncio.create_task(client.async_read_input_registers(read_addr, read_cnt))
                await asyncio.sleep(0.05)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                # Socket MUST have been closed synchronously on cancellation
                self.assertFalse(client.is_connected)

                # Subsequent normal read & write must reconnect cleanly with fresh responses
                server.response_delay_s = 0.0
                if protocol == PROTOCOL_TCP:
                    server.input_regs[30] = encode_int16(123)
                    vals = await client.async_read_input_registers(30, 4)
                    self.assertEqual(vals[0], encode_int16(123))
                    await client.async_write_register(10, 215)
                    self.assertEqual(server.holding_regs[10], 215)
                else:
                    server.input_regs[1] = 22
                    vals = await client.async_read_input_registers(0, 6)
                    self.assertEqual(vals[1], 22)
                    await client.async_write_register(1, 20)
                    self.assertEqual(server.holding_regs[1], 20)
            finally:
                await client.async_close()
                await server.stop()
                await asyncio.sleep(0.05)

    async def test_wire_corruption_bad_crc_bad_txid_and_truncated_eof(self) -> None:
        """Corrupted RTU CRC, mismatched TCP tx_id, and truncated EOF are rejected safely."""
        tcp_srv = build_futura_mock_server()
        rtu_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await tcp_srv.start()
        await rtu_srv.start()
        tcp_client = AsyncModbusClient("127.0.0.1", tcp_srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        rtu_client = AsyncModbusClient(
            "127.0.0.1", rtu_srv.port, unit_id=5, protocol=PROTOCOL_RTU_OVER_TCP
        )
        try:
            # 1. Mismatched TCP transaction ID raises ModbusProtocolError and does NOT retry write
            await tcp_client.async_connect()
            tcp_srv.wrong_next_tcp_tx_id = True
            with self.assertRaises(ModbusProtocolError):
                await tcp_client.async_write_register(10, 225)
            # Write was NOT retried on protocol error
            self.assertEqual(len(tcp_srv.write_log), 1)
            # Next read reconnects cleanly and succeeds
            regs = await tcp_client.async_read_input_registers(30, 4)
            self.assertEqual(regs[0], 25)

            # 2. Truncated mid-frame TCP EOF triggers automatic reconnect on read and succeeds
            tcp_srv.truncate_next_response_bytes = 4
            regs2 = await tcp_client.async_read_input_registers(30, 4)
            self.assertEqual(regs2[0], 25)

            # 3. Single transient RTU CRC glitch reconnects & recovers on read;
            #    persistent CRC corruption (2 frames) raises ModbusProtocolError
            await rtu_client.async_connect()
            err_before = rtu_client.metrics.errors
            rtu_srv.corrupt_rtu_crc_count = 1
            ir = await rtu_client.async_read_input_registers(0, 6)
            self.assertEqual(ir[1], 18)
            self.assertEqual(rtu_client.metrics.errors, err_before + 1)

            rtu_srv.corrupt_rtu_crc_count = 2
            with self.assertRaises(ModbusProtocolError):
                await rtu_client.async_read_input_registers(0, 6)
            ir2 = await rtu_client.async_read_input_registers(0, 6)
            self.assertEqual(ir2[1], 18)
        finally:
            await tcp_client.async_close()
            await rtu_client.async_close()
            await tcp_srv.stop()
            await rtu_srv.stop()

    async def test_timed_out_write_never_replayed_on_wire(self) -> None:
        """A timed-out Modbus write MUST raise ModbusTimeoutError and NEVER retry on the wire."""
        server = build_futura_mock_server()
        await server.start()
        client = AsyncModbusClient(
            "127.0.0.1", server.port, unit_id=1, protocol=PROTOCOL_TCP, timeout=0.1
        )
        try:
            await client.async_connect()
            server.drop_next_write_response_s = 0.3
            with self.assertRaises(ModbusTimeoutError):
                await client.async_write_register(10, 235)
            # Socket closed after timeout, and write was sent ONLY ONCE (zero replay)
            self.assertFalse(client.is_connected)
            self.assertEqual(len(server.write_log), 1)
        finally:
            await client.async_close()
            await server.stop()
            await asyncio.sleep(0.05)

    async def test_write_priority_preempts_inflight_multi_block_poll(self) -> None:
        """An interactive write preempts a multi-block coordinator poll cleanly via async_yield_to_writes."""
        from homeassistant.config_entries import ConfigEntry
        from homeassistant.core import HomeAssistant

        from custom_components.jablotron_futura.coordinator import FuturaCoordinator

        server = build_futura_mock_server()
        server.response_delay_s = 0.025
        await server.start()
        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_prio", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", server.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client)
        try:
            order: list[str] = []

            async def _run_poll() -> None:
                await coord.async_fetch_snapshot()
                order.append("poll_done")

            async def _run_write() -> None:
                await asyncio.sleep(0.015)
                await client.async_write_register(10, 240)
                order.append("write_done")

            await asyncio.gather(_run_poll(), _run_write())
            # Write MUST finish before the multi-block poll finishes (preemption works)
            self.assertEqual(order, ["write_done", "poll_done"])
            self.assertEqual(server.holding_regs[10], 240)
        finally:
            await coord.async_shutdown_clients()
            await server.stop()


if __name__ == "__main__":
    unittest.main()
