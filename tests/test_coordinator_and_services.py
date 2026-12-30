"""Tests for FuturaCoordinator, entry setup/unload, diagnostics, and HA services."""

from __future__ import annotations

import asyncio
import unittest
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from tests.ha_stubs import install_stubs

install_stubs()

from homeassistant.config_entries import ConfigEntry  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import (  # noqa: E402
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator  # noqa: E402

from custom_components.jablotron_futura import (  # noqa: E402
    _async_reload_entry,
    _parse_local_unix_ts,
    async_setup,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.jablotron_futura.const import (  # noqa: E402
    CONF_ACCESS_CODE,
    CONF_ALLOW_RAW_WRITES,
    CONF_CLOSE_AFTER_POLL,
    CONF_COOLBREEZE_ALLOW_CONTROL,
    CONF_COOLBREEZE_ENABLED,
    CONF_COOLBREEZE_HOST,
    CONF_COOLBREEZE_PORT,
    CONF_COOLBREEZE_PROTOCOL,
    CONF_COOLBREEZE_UNIT_ID,
    CONF_EXTERNAL_BUTTONS_COUNT,
    CONF_EXTERNAL_SENSORS_COUNT,
    CONF_HOST,
    CONF_PORT,
    CONF_UNIT_ID,
    DOMAIN,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
    SERVICE_CLEAR_AWAY,
    SERVICE_READ_REGISTERS,
    SERVICE_REFRESH,
    SERVICE_SET_AWAY,
    SERVICE_SET_EXTERNAL_SENSOR,
    SERVICE_TRIGGER_EXTERNAL_BUTTON,
    SERVICE_WRITE_REGISTERS,
    WORD_ORDER_LITTLE,
)
from custom_components.jablotron_futura.coordinator import FuturaCoordinator  # noqa: E402
from custom_components.jablotron_futura.diagnostics import (  # noqa: E402
    async_get_config_entry_diagnostics,
)
from custom_components.jablotron_futura.modbus import (  # noqa: E402
    FC_READ_HOLDING_REGISTERS,
    AsyncModbusClient,
)
from custom_components.jablotron_futura.registers import encode_uint32  # noqa: E402
from tests.mock_modbus_server import (  # noqa: E402
    build_futura_mock_server,
    build_uti_mock_server,
)


class TestCoordinatorAndServices(unittest.IsolatedAsyncioTestCase):
    """Verify full setup, polling, word-order auto-detection, services, and diagnostics."""

    async def test_full_lifecycle_futura_plus_uti_and_services(self) -> None:
        futura_srv = build_futura_mock_server(word_order=WORD_ORDER_LITTLE)
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await futura_srv.start()
        await uti_srv.start()

        hass = HomeAssistant()
        entry = ConfigEntry(
            entry_id="futura_entry_1",
            title="Jablotron Futura L",
            unique_id="aa:11:bb:22:cc:33",
            data={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: futura_srv.port,
                CONF_UNIT_ID: 1,
                CONF_ACCESS_CODE: 4321,
                CONF_COOLBREEZE_ENABLED: True,
                CONF_COOLBREEZE_HOST: "127.0.0.1",
                CONF_COOLBREEZE_PORT: uti_srv.port,
                CONF_COOLBREEZE_UNIT_ID: 5,
                CONF_COOLBREEZE_PROTOCOL: PROTOCOL_RTU_OVER_TCP,
                CONF_COOLBREEZE_ALLOW_CONTROL: False,
            },
            options={
                CONF_CLOSE_AFTER_POLL: True,
                CONF_EXTERNAL_BUTTONS_COUNT: 2,
                CONF_EXTERNAL_SENSORS_COUNT: 2,
            },
        )
        hass.config_entries.entries.append(entry)

        try:
            ok = await async_setup_entry(hass, entry)
            self.assertTrue(ok)
            coord = entry.runtime_data
            snap = coord.data
            self.assertIsNotNone(snap)

            # Verify automatic little-endian word order detection worked seamlessly!
            self.assertEqual(snap.word_order, WORD_ORDER_LITTLE)
            self.assertEqual(snap.device_info.serial_number, 202601234)
            self.assertEqual(snap.device_info.mac_address, "aa:11:bb:22:cc:33")
            self.assertEqual(snap.device_info.model_name, "Futura L")
            self.assertTrue(snap.mode_bit(8))  # powered on
            self.assertEqual(snap.temp_ambient, 2.5)
            self.assertEqual(snap.temp_fresh, 20.5)
            self.assertEqual(snap.temp_indoor, 22.5)
            self.assertIsNone(snap.temp_external_ntc)  # -99 sentinel
            self.assertEqual(snap.rtc_battery_voltage_v, 3.045)

            # Verify dynamically discovered peripherals
            self.assertIn(1, snap.ui_controllers)
            self.assertEqual(snap.ui_controllers[1].co2_ppm, 620)
            self.assertEqual(snap.ui_controllers[1].temp_correction_c, -0.3)
            self.assertIn(2, snap.co2_sensors)
            self.assertEqual(snap.co2_sensors[2].co2_ppm, 740)
            self.assertIn(1, snap.alfa_controllers)
            self.assertEqual(snap.alfa_controllers[1].ntc_temperature_c, 24.2)
            self.assertEqual(snap.alfa_controllers[1].ntc_temp_correction_c, 0.4)

            # Verify direct CoolBreeze UTI-INV-485 telemetry
            inv = snap.coolbreeze_inverter
            self.assertIsNotNone(inv)
            self.assertEqual(inv.mode, "cool")
            self.assertTrue(inv.compressor_running)
            self.assertEqual(inv.current_capacity, 18)
            self.assertEqual(inv.exchanger_temp_c, 12.5)
            self.assertEqual(inv.outdoor_unit_model, "G09LUC/LTCA/LTCN")
            # Efficiency must be suppressed while CoolBreeze compressor is actively running
            self.assertIsNone(snap.heat_recovery_efficiency)

            # Close-after-poll should have closed socket cleanly after poll
            self.assertFalse(coord.client.is_connected)

            # Service: set_external_sensor (writes HR 300..305 atomically via FC 16, preceded by HR 900 auth)
            # Also simulate fresh Linux/HAOS boot uptime (<180s monotonic clock) to verify HR 900 always writes
            with patch(
                "custom_components.jablotron_futura.coordinator.time",
                SimpleNamespace(monotonic=lambda: 12.5),
            ):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_SET_EXTERNAL_SENSOR,
                    {
                        "slot": 1,
                        "present": True,
                        "temperature": 21.6,
                        "humidity": 46,
                        "floor_temperature": 24.0,
                    },
                )
            self.assertEqual(futura_srv.holding_regs[900], 4321)
            self.assertEqual(futura_srv.holding_regs[300], 1)
            self.assertEqual(futura_srv.holding_regs[301], 1 << 2)  # CO2 omitted -> invalid bit 2
            self.assertEqual(futura_srv.holding_regs[302], 216)
            self.assertEqual(futura_srv.holding_regs[303], 46)
            self.assertEqual(futura_srv.holding_regs[305], 240)

            # Service: trigger_external_button (timed countdown vs hold-ON vs cancel via FC 16)
            await hass.services.async_call(
                DOMAIN,
                SERVICE_TRIGGER_EXTERNAL_BUTTON,
                {"slot": 1, "mode": "kitchen_hood", "duration": 2400, "active": True},
            )
            self.assertEqual(futura_srv.holding_regs[400], 1)
            self.assertEqual(futura_srv.holding_regs[401], 1)
            self.assertEqual(futura_srv.holding_regs[402], 2400)
            self.assertEqual(futura_srv.holding_regs[403], 0)

            await hass.services.async_call(
                DOMAIN,
                SERVICE_TRIGGER_EXTERNAL_BUTTON,
                {"slot": 1, "mode": "boost", "active": True},
            )
            self.assertEqual((futura_srv.holding_regs[401], futura_srv.holding_regs[402], futura_srv.holding_regs[403]), (0, 0, 1))

            await hass.services.async_call(
                DOMAIN,
                SERVICE_TRIGGER_EXTERNAL_BUTTON,
                {"slot": 1, "active": False},
            )
            self.assertEqual((futura_srv.holding_regs[402], futura_srv.holding_regs[403]), (0, 0))

            # Service: set_away with default now..+7d, explicit future dates, and clear_away
            await hass.services.async_call(DOMAIN, SERVICE_SET_AWAY, {})
            self.assertEqual(coord.data.away_end_ts - coord.data.away_begin_ts, 7 * 24 * 3600)

            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_AWAY,
                {"start": "2035-12-30T08:00:00", "end": "2036-01-05T18:00:00+01:00"},
            )
            self.assertGreater(coord.data.away_begin_ts, 0)
            self.assertGreater(coord.data.away_end_ts, coord.data.away_begin_ts)

            # Integer / string unix timestamps (future 2035) and invalid datetime rejection
            start_epoch = int(datetime(2035, 6, 1, 8, 0, tzinfo=UTC).timestamp())
            end_epoch = int(datetime(2035, 6, 2, 8, 0, tzinfo=UTC).timestamp())
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_AWAY,
                {"start": start_epoch, "end": str(end_epoch)},
            )
            self.assertEqual(coord.data.away_begin_ts, start_epoch)
            self.assertEqual(coord.data.away_end_ts, end_epoch)

            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_AWAY, {"start": -1, "end": end_epoch}
                )
            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_AWAY, {"start": "not-a-date", "end": end_epoch}
                )
            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_AWAY, {"start": end_epoch, "end": start_epoch}
                )

            await hass.services.async_call(DOMAIN, SERVICE_CLEAR_AWAY, {})
            self.assertEqual(coord.data.away_begin_ts, 0)
            self.assertEqual(coord.data.away_end_ts, 0)

            # Service: read_registers & write_registers are admin-only
            self.assertTrue(hass.services.is_admin_only(DOMAIN, SERVICE_READ_REGISTERS))
            self.assertTrue(hass.services.is_admin_only(DOMAIN, SERVICE_WRITE_REGISTERS))

            resp = await hass.services.async_call(
                DOMAIN,
                SERVICE_READ_REGISTERS,
                {"address": 30, "count": 4, "register_type": "input"},
            )
            self.assertEqual(resp["values"][0], 25)

            # Raw Futura writes blocked by default until allow_raw_writes=True
            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_WRITE_REGISTERS, {"address": 10, "values": [230]}
                )

            coord.allow_raw_writes = True
            await hass.services.async_call(
                DOMAIN, SERVICE_WRITE_REGISTERS, {"address": 10, "values": [230]}
            )
            self.assertEqual(futura_srv.holding_regs[10], 230)

            # Safety guardrails: HR 900..999 and split uint32 away registers blocked
            for blocked_addr in (900, 920, 922, 999):
                with self.assertRaises(ServiceValidationError):
                    await hass.services.async_call(
                        DOMAIN,
                        SERVICE_WRITE_REGISTERS,
                        {"address": blocked_addr, "values": [1234]},
                    )
            for split_addr in (6, 7, 8, 9):
                with self.assertRaises(ServiceValidationError):
                    await hass.services.async_call(
                        DOMAIN,
                        SERVICE_WRITE_REGISTERS,
                        {"address": split_addr, "values": [1]},
                    )

            # CoolBreeze read works; CoolBreeze write blocked when allow_control is False
            cb_resp = await hass.services.async_call(
                DOMAIN,
                SERVICE_READ_REGISTERS,
                {"target": "coolbreeze", "address": 0, "count": 6, "register_type": "input"},
            )
            self.assertEqual(cb_resp["values"][1], 18)

            with self.assertRaises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_WRITE_REGISTERS,
                    {"target": "coolbreeze", "address": 1, "values": [10]},
                )

            # Even when allow_control is True, raw writes to UTI-INV-485 config/LOCK (HR 16..31) are blocked!
            coord.coolbreeze_allow_control = True
            with self.assertRaises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_WRITE_REGISTERS,
                    {"target": "coolbreeze", "address": 29, "values": [1]},
                )
            # Control register HR 1 (POWER) succeeds when allow_control is True
            await hass.services.async_call(
                DOMAIN,
                SERVICE_WRITE_REGISTERS,
                {"target": "coolbreeze", "address": 1, "values": [22]},
            )
            self.assertEqual(uti_srv.holding_regs[1], 22)

            await hass.services.async_call(DOMAIN, SERVICE_REFRESH, {})
            self.assertGreaterEqual(coord.refresh_requests, 1)

            # Diagnostics redacts sensitive fields
            diag = await async_get_config_entry_diagnostics(hass, entry)
            self.assertEqual(diag["config_entry"]["data"][CONF_HOST], "**REDACTED**")
            self.assertEqual(diag["config_entry"]["data"][CONF_ACCESS_CODE], "**REDACTED**")
            self.assertEqual(
                diag["snapshot"]["device_info"]["mac_address"], "**REDACTED**"
            )
            self.assertEqual(
                diag["snapshot"]["device_info"]["serial_number"], "**REDACTED**"
            )

            # Unload cancels pending tasks and closes sockets
            self.assertTrue(await async_unload_entry(hass, entry))
        finally:
            await futura_srv.stop()
            await uti_srv.stop()

    def test_coordinator_namespace_collision_guard(self) -> None:
        """Ensure FuturaCoordinator never accidentally overrides DataUpdateCoordinator methods."""
        overridden = {
            name
            for name, attr in vars(FuturaCoordinator).items()
            if not name.startswith("__") and callable(attr)
        } & set(dir(DataUpdateCoordinator))
        self.assertEqual(overridden, {"_async_update_data"})

    async def test_hr900_reauth_after_peer_disconnect(self) -> None:
        """When peer drops TCP socket, next write atomically re-sends HR 900 on new session."""
        srv = build_futura_mock_server()
        await srv.start()
        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_auth", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client, access_code=4321)
        try:
            coord.data = await coord.async_fetch_snapshot()
            await coord.async_write_register(10, 225)
            hr900_writes_1 = [w for w in srv.write_log if w[1] == 900]
            self.assertEqual(len(hr900_writes_1), 1)

            # Second write on same TCP connection skips redundant HR 900
            await coord.async_write_register(10, 230)
            hr900_writes_2 = [w for w in srv.write_log if w[1] == 900]
            self.assertEqual(len(hr900_writes_2), 1)

            # Peer disconnects TCP session -> next write MUST reconnect and re-send HR 900
            srv.drop_all_clients()
            await asyncio.sleep(0.05)
            await coord.async_write_register(10, 235)
            hr900_writes_3 = [w for w in srv.write_log if w[1] == 900]
            self.assertEqual(len(hr900_writes_3), 2)
            self.assertEqual(srv.holding_regs[10], 235)
        finally:
            await coord.async_shutdown_clients()
            await srv.stop()

    async def test_sensor_fault_suppression_temp_sentinels_and_vzv_recovery(self) -> None:
        """Invalid 0x7FFF/0x8000 temps & sensor error bits suppress readings; transient VZV busy recovers."""
        srv = build_futura_mock_server(with_variobreeze=True)
        srv.input_regs[30] = 0x7FFF  # ambient invalid sentinel
        srv.input_regs[31] = 0x8000  # fresh invalid sentinel
        # Set fut_error bit 3 (waste air sensor error)
        w0, w1 = encode_uint32(1 << 3, "big")
        srv.input_regs[18], srv.input_regs[19] = w0, w1
        await srv.start()
        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_fault", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client)
        try:
            snap = await coord.async_fetch_snapshot()
            coord.data = snap
            self.assertIsNone(snap.temp_ambient)
            self.assertIsNone(snap.temp_fresh)
            self.assertEqual(snap.temp_indoor, 22.5)
            self.assertIsNone(snap.temp_waste)
            self.assertIsNone(snap.humi_waste)
            self.assertTrue(snap.vzv_available)
            self.assertEqual(snap.vzv_boost_volume_per_run, 60)

            # Inject transient 0x06 SLAVE_DEVICE_BUSY on VZV HR 20..23: previous values preserved!
            srv.transient_exceptions[(FC_READ_HOLDING_REGISTERS, 20)] = [0x06]
            snap2 = await coord.async_fetch_snapshot()
            coord.data = snap2
            self.assertTrue(snap2.vzv_available)
            self.assertEqual(snap2.vzv_boost_volume_per_run, 60)

            # Next poll succeeds normally and picks up updated volume
            srv.holding_regs[22] = 90
            snap3 = await coord.async_fetch_snapshot()
            coord.data = snap3
            self.assertTrue(snap3.vzv_available)
            self.assertEqual(snap3.vzv_boost_volume_per_run, 90)
        finally:
            await coord.async_shutdown_clients()
            await srv.stop()

    async def test_coolbreeze_safety_interlocks(self) -> None:
        """Direct UTI-INV-485 writes enforce ventilation, shutdown, fault, mode_limit, and max capacity."""
        futura_srv = build_futura_mock_server(with_coolbreeze=True)
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        uti_srv.holding_regs[18] = 1  # MODELIM = cool_only
        uti_srv.holding_regs[19] = 20  # MAXCOOL = 20
        await futura_srv.start()
        await uti_srv.start()

        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_cb_safe", unique_id="aa:11:bb:22:cc:33")
        f_client = AsyncModbusClient("127.0.0.1", futura_srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        cb_client = AsyncModbusClient(
            "127.0.0.1", uti_srv.port, unit_id=5, protocol=PROTOCOL_RTU_OVER_TCP
        )
        coord = FuturaCoordinator(
            hass,
            entry,
            f_client,
            coolbreeze_client=cb_client,
            coolbreeze_allow_control=True,
        )
        try:
            coord.data = await coord.async_fetch_snapshot()

            # mode_limit = cool_only blocks heat (2)
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_register(0, 2)

            # max_cool = 20 blocks capacity 25 (single and atomic multi-register)
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_register(1, 25)
            uti_writes_before = len(uti_srv.write_log)
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_registers(0, [1, 25])
            # Atomic pre-validation must not have written MODE before failing POWER
            self.assertEqual(len(uti_srv.write_log), uti_writes_before)

            # Ventilation off + zero airflow blocks compressor run, but STOP (0) is still allowed!
            coord.data.ventilation_level = 0
            coord.data.air_flow = 0
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_register(0, 1)
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_register(1, 10)
            await coord.async_write_coolbreeze_register(0, 0)
            self.assertEqual(uti_srv.holding_regs[0], 0)

            # Restore airflow, inject emergency shutdown (mode bit 18) -> blocked
            coord.data.ventilation_level = 6
            coord.data.air_flow = 180
            coord.data.mode_mask |= 1 << 18
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_register(0, 1)

            # Clear shutdown, inject inverter fault -> blocked
            coord.data.mode_mask &= ~(1 << 18)
            assert coord.data.coolbreeze_inverter is not None
            coord.data.coolbreeze_inverter.error_code_raw = 0xE711
            with self.assertRaises(HomeAssistantError):
                await coord.async_write_coolbreeze_register(0, 1)
        finally:
            await coord.async_shutdown_clients()
            await futura_srv.stop()
            await uti_srv.stop()

    async def test_set_away_timezone_equivalence_and_multi_entry_and_dedup(self) -> None:
        """Verify timezone-aware set_away, multi-entry entry_id requirement, temp cache & ext sensor dedup."""
        srv1 = build_futura_mock_server()
        srv2 = build_futura_mock_server()
        srv2.input_regs[3], srv2.input_regs[4], srv2.input_regs[5] = 0x1122, 0x3344, 0x5566
        await srv1.start()
        await srv2.start()

        hass = HomeAssistant()
        e1 = ConfigEntry(
            entry_id="e_multi_1",
            unique_id="aa:11:bb:22:cc:33",
            data={CONF_HOST: "127.0.0.1", CONF_PORT: srv1.port, CONF_UNIT_ID: 1},
            options={CONF_EXTERNAL_SENSORS_COUNT: 1, CONF_ALLOW_RAW_WRITES: True},
        )
        e2 = ConfigEntry(
            entry_id="e_multi_2",
            unique_id="11:22:33:44:55:66",
            data={CONF_HOST: "127.0.0.1", CONF_PORT: srv2.port, CONF_UNIT_ID: 1},
        )
        hass.config_entries.entries.extend([e1, e2])

        try:
            self.assertTrue(await async_setup_entry(hass, e1))
            self.assertTrue(await async_setup_entry(hass, e2))

            # Timezone equivalence under CET (UTC+1)
            cet = timezone(timedelta(hours=1))
            with patch(
                "custom_components.jablotron_futura.dt_util.get_default_time_zone",
                return_value=cet,
            ):
                epoch_utc = int(datetime(2035, 6, 1, 7, 0, tzinfo=UTC).timestamp())
                ts_z = _parse_local_unix_ts("2035-06-01T07:00:00Z")
                ts_off = _parse_local_unix_ts("2035-06-01T08:00:00+01:00")
                ts_naive = _parse_local_unix_ts("2035-06-01T08:00:00")
                ts_int = _parse_local_unix_ts(epoch_utc)
                self.assertEqual(ts_z, ts_off)
                self.assertEqual(ts_z, ts_naive)
                self.assertEqual(ts_z, ts_int)
                # Must be 1 hour ahead of UTC epoch (local wall clock 08:00)
                self.assertEqual(ts_z - epoch_utc, 3600)

            # Past end time and uint32 overflow rejected
            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_SET_AWAY,
                    {"entry_id": "e_multi_1", "start": "2020-01-01T00:00:00", "end": "2020-01-02T00:00:00"},
                )
            with self.assertRaises(ServiceValidationError):
                _parse_local_unix_ts("2110-01-01T00:00:00")

            # Multi-entry without entry_id must raise ServiceValidationError listing loaded hubs
            with self.assertRaises(ServiceValidationError) as multi_ctx:
                await hass.services.async_call(DOMAIN, SERVICE_REFRESH, {})
            self.assertIn("e_multi_1", str(multi_ctx.exception))
            self.assertIn("e_multi_2", str(multi_ctx.exception))
            await hass.services.async_call(DOMAIN, SERVICE_REFRESH, {"entry_id": "e_multi_2"})
            self.assertGreaterEqual(e2.runtime_data.refresh_requests, 1)

            # External sensor validation bounds, float rounding, and no-op deduplication
            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_SET_EXTERNAL_SENSOR,
                    {"entry_id": "e_multi_1", "slot": 1, "temperature": 150.0},
                )
            with self.assertRaises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_SET_EXTERNAL_SENSOR,
                    {"entry_id": "e_multi_1", "slot": 1, "humidity": 120},
                )
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_EXTERNAL_SENSOR,
                {"entry_id": "e_multi_1", "slot": 1, "temperature": 21.5, "humidity": 48.7},
            )
            self.assertEqual(srv1.holding_regs[303], 49)  # rounded, not truncated to 48
            writes_after_first = len(srv1.write_log)
            # Identical second write skips Modbus I/O cleanly
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_EXTERNAL_SENSOR,
                {"entry_id": "e_multi_1", "slot": 1, "temperature": 21.5, "humidity": 48.7},
            )
            self.assertEqual(len(srv1.write_log), writes_after_first)

            # Cached peripheral temp offsets reduce steady-state reads on second poll
            reads_before = srv1.read_count
            await e1.runtime_data.async_fetch_snapshot()
            reads_steady = srv1.read_count - reads_before
            # Force cache expiry -> next poll performs 4 more reads (UI1, CO2#2, ALFA1 + ALFA1 NTC)
            e1.runtime_data._temp_corr_next_refresh = 0.0
            reads_before_ref = srv1.read_count
            await e1.runtime_data.async_fetch_snapshot()
            reads_with_corr = srv1.read_count - reads_before_ref
            self.assertGreater(reads_with_corr, reads_steady)

            self.assertTrue(await async_unload_entry(hass, e1))
            self.assertTrue(await async_unload_entry(hass, e2))
        finally:
            await srv1.stop()
            await srv2.stop()

    async def test_setup_error_cleanup_and_unload_preserves_services(self) -> None:
        """Startup failures close sockets cleanly; unload keeps domain services registered."""
        hass = HomeAssistant()
        self.assertTrue(await async_setup(hass, {}))
        for svc in (
            SERVICE_SET_AWAY,
            SERVICE_CLEAR_AWAY,
            SERVICE_SET_EXTERNAL_SENSOR,
            SERVICE_TRIGGER_EXTERNAL_BUTTON,
            SERVICE_READ_REGISTERS,
            SERVICE_WRITE_REGISTERS,
            SERVICE_REFRESH,
        ):
            self.assertTrue(hass.services.has_service(DOMAIN, svc))

        # 1. Unreachable host raises ConfigEntryNotReady and closes client
        bad_entry = ConfigEntry(
            entry_id="e_unreachable",
            data={CONF_HOST: "127.0.0.1", CONF_PORT: 1, CONF_UNIT_ID: 1, "timeout": 0.3},
        )
        with self.assertRaises(ConfigEntryNotReady):
            await async_setup_entry(hass, bad_entry)

        # 2. Failure during async_forward_entry_setups closes both Futura & CoolBreeze sockets
        srv = build_futura_mock_server(with_coolbreeze=True)
        uti = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await srv.start()
        await uti.start()
        entry_fwd_fail = ConfigEntry(
            entry_id="e_fwd_fail",
            unique_id="aa:11:bb:22:cc:33",
            data={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: srv.port,
                CONF_UNIT_ID: 1,
                CONF_COOLBREEZE_ENABLED: True,
                CONF_COOLBREEZE_HOST: "127.0.0.1",
                CONF_COOLBREEZE_PORT: uti.port,
                CONF_COOLBREEZE_UNIT_ID: 5,
                CONF_COOLBREEZE_PROTOCOL: PROTOCOL_RTU_OVER_TCP,
            },
        )
        try:
            async def _boom(*_args, **_kwargs) -> None:
                raise RuntimeError("platform setup failed")

            with (
                patch.object(
                    hass.config_entries,
                    "async_forward_entry_setups",
                    side_effect=_boom,
                ),
                self.assertRaises(RuntimeError),
            ):
                await async_setup_entry(hass, entry_fwd_fail)
            self.assertFalse(entry_fwd_fail.runtime_data.client.is_connected)
            self.assertFalse(entry_fwd_fail.runtime_data.coolbreeze_client.is_connected)

            # 3. Normal setup + reload + unload leaves all domain services registered (HA Quality Scale)
            ok_entry = ConfigEntry(
                entry_id="e_ok",
                unique_id="aa:11:bb:22:cc:33",
                data={CONF_HOST: "127.0.0.1", CONF_PORT: srv.port, CONF_UNIT_ID: 1},
            )
            self.assertTrue(await async_setup_entry(hass, ok_entry))
            await _async_reload_entry(hass, ok_entry)
            self.assertEqual(hass.config_entries.reloaded, ["e_ok"])
            self.assertTrue(await async_unload_entry(hass, ok_entry))
            self.assertFalse(ok_entry.runtime_data.client.is_connected)
            self.assertTrue(hass.services.has_service(DOMAIN, SERVICE_SET_AWAY))
            self.assertTrue(hass.services.has_service(DOMAIN, SERVICE_WRITE_REGISTERS))
        finally:
            await srv.stop()
            await uti.stop()

        # 4. Diagnostics on minimal Futura M (no CoolBreeze, no VarioBreeze) redacts cleanly
        min_srv = build_futura_mock_server(
            humi_uses_tenths=False, with_coolbreeze=False, with_variobreeze=False
        )
        min_srv.input_regs[14] = 2  # Futura M
        await min_srv.start()
        min_entry = ConfigEntry(
            entry_id="e_min_diag",
            unique_id="aa:11:bb:22:cc:33",
            data={CONF_HOST: "127.0.0.1", CONF_PORT: min_srv.port, CONF_UNIT_ID: 1},
        )
        try:
            self.assertTrue(await async_setup_entry(hass, min_entry))
            diag_min = await async_get_config_entry_diagnostics(hass, min_entry)
            self.assertEqual(diag_min["config_entry"]["data"][CONF_HOST], "**REDACTED**")
            self.assertEqual(diag_min["snapshot"]["device_info"]["model_name"], "Futura M")
            self.assertIsNone(diag_min["coolbreeze_client_metrics"])
            self.assertFalse(diag_min["polling"]["allow_raw_writes"])
            self.assertFalse(diag_min["snapshot"]["vzv_available"])
        finally:
            if min_entry.runtime_data is not None:
                await async_unload_entry(hass, min_entry)
            await min_srv.stop()

    async def test_ha_2026_compat_device_info_climate_and_debouncer(self) -> None:
        """Verify HA 2026.8+/2026.11+ compatibility: dataclass DeviceInfo, via_device_id, native climate, Debouncer."""
        from custom_components.jablotron_futura.climate import FuturaClimate
        from custom_components.jablotron_futura.entity import (
            build_coolbreeze_device_info,
            build_hub_device_info,
            build_peripheral_device_info,
            build_variobreeze_device_info,
        )

        srv = build_futura_mock_server(with_coolbreeze=True, with_variobreeze=True)
        await srv.start()
        hass = HomeAssistant()
        entry = ConfigEntry(
            entry_id="compat_1",
            unique_id="aa:11:bb:22:cc:33",
            data={CONF_HOST: "127.0.0.1", CONF_PORT: srv.port, CONF_UNIT_ID: 1},
        )
        try:
            self.assertTrue(await async_setup_entry(hass, entry))
            coord = entry.runtime_data
            hub_id = coord.hub_device_id
            self.assertIsNotNone(hub_id)

            # 1. Hub DeviceInfo is a dataclass (no dict subscripting) with connections set
            hub_info = build_hub_device_info(entry, coord.data)
            self.assertTrue(hub_info.connections)
            with self.assertRaises(TypeError):
                hub_info["connections"] = set()  # type: ignore[index]

            # 2. All sub-devices link via modern via_device_id (not deprecated via_device)
            for child_info in (
                build_coolbreeze_device_info(entry, coord.data),
                build_variobreeze_device_info(entry),
                build_peripheral_device_info(entry, "alfa", 1, 31),
                build_peripheral_device_info(entry, "ui", 1, 11),
                build_peripheral_device_info(entry, "sensor", 2, 22),
            ):
                self.assertEqual(child_info.via_device_id, hub_id)
                self.assertIsNone(child_info.via_device)

            # 3. Climate uses native_* properties on HA 2026.11+
            self.assertTrue(hasattr(FuturaClimate, "native_current_temperature"))
            self.assertTrue(hasattr(FuturaClimate, "native_target_temperature"))
            self.assertEqual(FuturaClimate._attr_native_temperature_unit, "°C")

            # 4. Native Debouncer is attached, coalesces rapid calls, and shuts down cleanly
            deb = coord._debounced_refresh
            self.assertIsNotNone(deb)
            self.assertFalse(deb.immediate)
            called = 0

            async def _ping() -> None:
                nonlocal called
                called += 1

            deb.cooldown = 0.03
            deb.function = _ping
            await deb.async_call()
            await deb.async_call()
            await deb.async_call()
            await asyncio.sleep(0.06)
            self.assertEqual(called, 1)  # 3 rapid calls coalesced into 1 execution
            await deb.async_call()
            deb.async_shutdown()
            await asyncio.sleep(0.05)
            self.assertEqual(called, 1)  # cancelled before firing

            self.assertTrue(await async_unload_entry(hass, entry))
        finally:
            await srv.stop()

    def test_translations_manifest_and_services_parity(self) -> None:
        """Verify manifest sorting/version, strings==en==cs key parity, zero HTML/bad placeholders, and services.yaml."""
        import json
        import pathlib
        import re

        root = pathlib.Path(__file__).resolve().parent.parent
        comp = root / "custom_components" / "jablotron_futura"

        # 1. manifest.json Hassfest key ordering & pyproject version parity
        manifest = json.loads((comp / "manifest.json").read_text(encoding="utf-8"))
        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))
        self.assertEqual(manifest["requirements"], [])
        pyp = (root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{manifest["version"]}"', pyp)

        # 2. Translations parity (strings.json == en.json, 100% key match with cs.json, zero HTML/placeholders)
        strings_raw = (comp / "strings.json").read_text(encoding="utf-8")
        en_raw = (comp / "translations" / "en.json").read_text(encoding="utf-8")
        cs_raw = (comp / "translations" / "cs.json").read_text(encoding="utf-8")
        for label, raw in (("strings.json", strings_raw), ("en.json", en_raw), ("cs.json", cs_raw)):
            self.assertNotIn("<", raw, f"HTML angle bracket in {label}")
            self.assertNotIn(">", raw, f"HTML angle bracket in {label}")

        s_data = json.loads(strings_raw)
        e_data = json.loads(en_raw)
        c_data = json.loads(cs_raw)

        # Runtime translation files must never ship unresolved [%key:...%] references
        self.assertNotIn("[%key:", en_raw)
        self.assertNotIn("[%key:", cs_raw)

        # Resolve Hassfest [%key:component::jablotron_futura::...%] refs in strings.json
        # and verify resolved strings.json matches translations/en.json identically.
        key_ref_re = re.compile(r"^\[%key:component::jablotron_futura::(.+)%\]$")

        def _resolve_refs(obj: object) -> object:
            if isinstance(obj, dict):
                return {k: _resolve_refs(v) for k, v in obj.items()}
            if isinstance(obj, str) and (m := key_ref_re.match(obj)):
                cur: object = s_data
                for part in m.group(1).split("::"):
                    self.assertIsInstance(cur, dict)
                    self.assertIn(part, cur)  # type: ignore[operator]
                    cur = cur[part]  # type: ignore[index]
                self.assertIsInstance(cur, str)
                self.assertFalse(key_ref_re.match(cur))  # type: ignore[arg-type]
                return cur
            return obj

        self.assertEqual(_resolve_refs(s_data), e_data)

        def _leaf_entries(obj: dict, prefix: str = "") -> dict[str, str]:
            out: dict[str, str] = {}
            for k, v in obj.items():
                p = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    out.update(_leaf_entries(v, p))
                else:
                    out[p] = str(v)
            return out

        s_leaves = _leaf_entries(e_data)
        c_leaves = _leaf_entries(c_data)
        self.assertEqual(set(s_leaves), set(c_leaves))
        placeholder_re = re.compile(r"\{([^{}]+)\}")
        for label, leaves in (("translations/en.json", s_leaves), ("translations/cs.json", c_leaves)):
            for key, text in leaves.items():
                self.assertEqual(
                    placeholder_re.findall(text),
                    [],
                    f"Unexpected placeholder in {label} key '{key}': {text}",
                )

        # 3. services.yaml uses config_entry selector on all 7 actions
        svc_raw = (comp / "services.yaml").read_text(encoding="utf-8")
        self.assertEqual(svc_raw.count("config_entry:"), 7)
        self.assertEqual(svc_raw.count("integration: jablotron_futura"), 7)

        # 4. Every integration .py module carries the AGPL-3.0 SPDX & copyright header
        py_files = sorted(comp.glob("*.py"))
        self.assertGreaterEqual(len(py_files), 16)
        for pyf in py_files:
            content = pyf.read_text(encoding="utf-8")
            self.assertIn(
                "SPDX-License-Identifier: AGPL-3.0-only",
                content,
                f"Missing SPDX license header in {pyf.name}",
            )
            self.assertIn(
                "Copyright (C) 2026 Tomas Hubik",
                content,
                f"Missing copyright notice in {pyf.name}",
            )

    async def test_write_preempting_inflight_poll_not_overwritten_by_stale_snapshot(
        self,
    ) -> None:
        """A write interleaving after HR 0..17 read causes _async_update_data to re-fetch fresh state."""
        srv = build_futura_mock_server()
        await srv.start()
        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_race", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client)

        hr_core_read = asyncio.Event()
        release_poll = asyncio.Event()
        orig_read_hr = client.async_read_holding_registers
        injected = False

        async def _hooked_read_hr(address: int, count: int, unit_id: int | None = None):
            nonlocal injected
            vals = await orig_read_hr(address, count, unit_id=unit_id)
            if not injected and address == 0 and count == 18:
                injected = True
                # Holding registers were just read with stale 22.0°C (220); pause poll
                # so an interactive write to HR 10 (24.5°C / 245) runs mid-poll!
                hr_core_read.set()
                await release_poll.wait()
            return vals

        try:
            coord.data = await coord.async_fetch_snapshot()
            self.assertEqual(coord.data.target_temp_c, 22.0)

            with patch.object(client, "async_read_holding_registers", side_effect=_hooked_read_hr):
                poll_task = asyncio.create_task(coord._async_update_data())
                await hr_core_read.wait()

                await coord.async_write_register(
                    10,
                    245,
                    optimistic=lambda d: setattr(d, "target_temp_c", 24.5),
                )
                self.assertEqual(coord.data.target_temp_c, 24.5)
                self.assertEqual(coord._write_epoch, 1)

                release_poll.set()
                final_snap = await poll_task

            # Returning poll MUST NOT overwrite the newer 24.5°C write with stale 22.0°C!
            self.assertEqual(final_snap.target_temp_c, 24.5)
            self.assertEqual(srv.holding_regs[10], 245)
        finally:
            await coord.async_shutdown_clients()
            await srv.stop()


if __name__ == "__main__":
    unittest.main()
