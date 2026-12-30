"""Tests for FuturaCoordinator, entry setup/unload, diagnostics, and HA services."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.ha_stubs import install_stubs

install_stubs()

from homeassistant.config_entries import ConfigEntry  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.jablotron_futura import (  # noqa: E402
    async_setup_entry,
    async_unload_entry,
)
from custom_components.jablotron_futura.const import (  # noqa: E402
    CONF_ACCESS_CODE,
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
    SERVICE_CLEAR_AWAY,
    SERVICE_READ_REGISTERS,
    SERVICE_REFRESH,
    SERVICE_SET_AWAY,
    SERVICE_SET_EXTERNAL_SENSOR,
    SERVICE_TRIGGER_EXTERNAL_BUTTON,
    SERVICE_WRITE_REGISTERS,
    WORD_ORDER_LITTLE,
)
from custom_components.jablotron_futura.diagnostics import (  # noqa: E402
    async_get_config_entry_diagnostics,
)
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

            # Service: set_away with default now..+7d, explicit dates, and clear_away
            await hass.services.async_call(DOMAIN, SERVICE_SET_AWAY, {})
            self.assertEqual(coord.data.away_end_ts - coord.data.away_begin_ts, 7 * 24 * 3600)

            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_AWAY,
                {"start": "2026-12-30T08:00:00", "end": "2027-01-05T18:00:00+01:00"},
            )
            self.assertGreater(coord.data.away_begin_ts, 0)
            self.assertGreater(coord.data.away_end_ts, coord.data.away_begin_ts)

            # Integer / string unix timestamps and invalid datetime rejection
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_AWAY,
                {"start": 1798617600, "end": "1798704000"},
            )
            self.assertEqual(coord.data.away_begin_ts, 1798617600)
            self.assertEqual(coord.data.away_end_ts, 1798704000)

            with self.assertRaises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_AWAY, {"start": -1, "end": 100}
                )
            with self.assertRaises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_AWAY, {"start": "not-a-date", "end": 100}
                )
            with self.assertRaises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_AWAY, {"start": 200, "end": 100}
                )

            await hass.services.async_call(DOMAIN, SERVICE_CLEAR_AWAY, {})
            self.assertEqual(coord.data.away_begin_ts, 0)
            self.assertEqual(coord.data.away_end_ts, 0)

            # Service: read_registers & write_registers & refresh
            resp = await hass.services.async_call(
                DOMAIN,
                SERVICE_READ_REGISTERS,
                {"address": 30, "count": 4, "register_type": "input"},
            )
            self.assertEqual(resp["values"][0], 25)

            await hass.services.async_call(
                DOMAIN, SERVICE_WRITE_REGISTERS, {"address": 10, "values": [230]}
            )
            self.assertEqual(futura_srv.holding_regs[10], 230)

            # Safety guardrail: Futura password/timeout registers (HR 920/922) blocked via raw write
            with self.assertRaises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_WRITE_REGISTERS, {"address": 920, "values": [1234]}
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


if __name__ == "__main__":
    unittest.main()
