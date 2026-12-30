"""Tests for all 8 Jablotron Futura entity platforms (Futura + CoolBreeze + VarioBreeze)."""

from __future__ import annotations

import unittest

from tests.ha_stubs import install_stubs

install_stubs()

from homeassistant.components.climate import HVACAction, HVACMode  # noqa: E402
from homeassistant.config_entries import ConfigEntry  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import (  # noqa: E402
    HomeAssistantError,
    ServiceValidationError,
)

from custom_components.jablotron_futura import (  # noqa: E402
    binary_sensor,
    button,
    climate,
    fan,
    number,
    select,
    sensor,
    switch,
)
from custom_components.jablotron_futura.const import (  # noqa: E402
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
    WORD_ORDER_LITTLE,
)
from custom_components.jablotron_futura.coordinator import (  # noqa: E402
    FuturaCoordinator,
    PresetDurations,
)
from custom_components.jablotron_futura.modbus import AsyncModbusClient  # noqa: E402
from custom_components.jablotron_futura.registers import encode_int16  # noqa: E402
from tests.mock_modbus_server import (  # noqa: E402
    build_futura_mock_server,
    build_uti_mock_server,
)


class TestAllEntityPlatforms(unittest.IsolatedAsyncioTestCase):
    """Instantiate and exercise every entity platform end-to-end against mock servers."""

    async def test_all_platforms_futura_coolbreeze_variobreeze(self) -> None:
        futura_srv = build_futura_mock_server(with_coolbreeze=True, with_variobreeze=True)
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await futura_srv.start()
        await uti_srv.start()

        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_ent", unique_id="aa:11:bb:22:cc:33")
        f_client = AsyncModbusClient("127.0.0.1", futura_srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        cb_client = AsyncModbusClient(
            "127.0.0.1", uti_srv.port, unit_id=5, protocol=PROTOCOL_RTU_OVER_TCP
        )
        coord = FuturaCoordinator(
            hass,
            entry,
            f_client,
            external_buttons_count=1,
            external_sensors_count=1,
            preset_durations=PresetDurations(boost=1800, party=14400),
            coolbreeze_client=cb_client,
            coolbreeze_allow_control=True,
        )
        coord.data = await coord.async_fetch_snapshot()
        entry.runtime_data = coord

        try:
            # 1. Climate
            climates: list = []
            await climate.async_setup_entry(hass, entry, climates.extend)
            self.assertEqual(len(climates), 1)
            cl = climates[0]
            # Regression check: adding entity must invoke DataUpdateCoordinator._schedule_refresh() without TypeError!
            await cl.async_added_to_hass()
            self.assertEqual(cl.hvac_mode, HVACMode.HEAT_COOL)
            self.assertEqual(cl.hvac_action, HVACAction.COOLING)  # UTI compressor running in COOL!
            self.assertEqual(cl.current_temperature, 22.5)
            self.assertEqual(cl.current_humidity, 49.0)
            self.assertEqual(cl.target_temperature, 22.0)
            self.assertEqual(cl.target_humidity, 50)
            self.assertEqual(cl.fan_mode, "auto")
            self.assertEqual(cl.preset_mode, "none")
            await cl.async_set_temperature(temperature=23.5)
            self.assertEqual(futura_srv.holding_regs[10], 235)
            await cl.async_set_humidity(70)
            self.assertEqual(futura_srv.holding_regs[11], 750)
            await cl.async_set_humidity(25)
            self.assertEqual(futura_srv.holding_regs[11], 250)
            await cl.async_set_fan_mode("level_2")
            self.assertEqual(futura_srv.holding_regs[0], 2)
            with self.assertRaises(HomeAssistantError):
                await cl.async_set_fan_mode("bogus")
            await cl.async_set_hvac_mode(HVACMode.HEAT)
            self.assertEqual((futura_srv.holding_regs[15], futura_srv.holding_regs[16]), (1, 0))
            await cl.async_set_hvac_mode(HVACMode.OFF)
            self.assertEqual(futura_srv.holding_regs[0], 0)
            await cl.async_turn_on()
            self.assertEqual(futura_srv.holding_regs[0], 6)
            await cl.async_set_preset_mode("boost")
            self.assertEqual(futura_srv.holding_regs[1], 1800)
            self.assertEqual(cl.preset_mode, "boost")
            await cl.async_set_preset_mode("none")
            self.assertEqual(futura_srv.holding_regs[1], 0)
            with self.assertRaises(HomeAssistantError):
                await cl.async_set_preset_mode("invalid_preset")

            # Verify winter non-cooling heuristic: cold outside (2.5°C) + warm fresh (20.5°C) must NOT report COOLING!
            coord.data.coolbreeze_inverter = None
            coord.data.cooling_enabled = True
            self.assertEqual(cl.hvac_action, HVACAction.FAN)
            # Active cooling below BOTH indoor-1.5 and ambient-1.0 reports COOLING
            coord.data.temp_ambient = 30.0
            coord.data.temp_indoor = 24.0
            coord.data.temp_fresh = 18.0
            self.assertEqual(cl.hvac_action, HVACAction.COOLING)
            # Active internal heating power reports HEATING; off reports OFF; idle reports IDLE
            coord.data.heating_power = 450
            self.assertEqual(cl.hvac_action, HVACAction.HEATING)
            coord.data.heating_power = 0
            coord.data.cooling_enabled = False
            coord.data.air_flow = 0
            coord.data.fan_rpm_supply = 0
            coord.data.fan_rpm_exhaust = 0
            # Even if mode_bit(8) is set, zero airflow & zero RPM must report IDLE (not FAN)
            coord.data.mode_mask = 1 << 8
            self.assertEqual(cl.hvac_action, HVACAction.IDLE)
            coord.data.ventilation_level = 0
            self.assertEqual(cl.hvac_action, HVACAction.OFF)
            self.assertEqual(cl.hvac_mode, HVACMode.OFF)
            # Unknown ventilation level (e.g. HR 0 = 9) returns None rather than bogus "auto"
            coord.data.ventilation_level = 9
            self.assertIsNone(cl.fan_mode)
            coord.data.ventilation_level = 6
            # Exercise remaining preset_mode & hvac_mode branches
            await cl.async_set_hvac_mode(HVACMode.COOL)
            self.assertEqual(cl.hvac_mode, HVACMode.COOL)
            await cl.async_set_hvac_mode(HVACMode.FAN_ONLY)
            self.assertEqual(cl.hvac_mode, HVACMode.FAN_ONLY)
            await cl.async_set_temperature(hvac_mode=HVACMode.HEAT_COOL, temperature=22.0)
            self.assertEqual(cl.hvac_mode, HVACMode.HEAT_COOL)
            for p_name in ("circulation", "overpressure", "night", "party"):
                await cl.async_set_preset_mode(p_name)
                self.assertEqual(cl.preset_mode, p_name)
                await cl.async_set_preset_mode("none")
            coord.data = await coord.async_fetch_snapshot()

            # 2. Fan
            fans: list = []
            await fan.async_setup_entry(hass, entry, fans.extend)
            self.assertEqual(len(fans), 1)
            fn = fans[0]
            self.assertTrue(fn.is_on)
            self.assertEqual(fn.preset_mode, "auto")
            self.assertIsNone(fn.percentage)  # Auto mode reports None rather than PWM
            await fn.async_set_percentage(60)
            self.assertEqual(futura_srv.holding_regs[0], 3)
            self.assertEqual(fn.percentage, 60)
            self.assertIsNone(fn.preset_mode)
            await fn.async_set_percentage(0)
            self.assertEqual(fn.percentage, 0)
            for p_name in ("boost", "circulation", "overpressure", "night", "party"):
                await fn.async_set_preset_mode(p_name)
                self.assertEqual(fn.preset_mode, p_name)
            await fn.async_turn_off()
            self.assertEqual(futura_srv.holding_regs[0], 0)
            await fn.async_turn_on(preset_mode="boost")
            self.assertEqual(fn.preset_mode, "boost")
            await fn.async_turn_off()
            with self.assertRaises(HomeAssistantError):
                await fn.async_set_preset_mode("bad_preset")
            await fn.async_turn_on(percentage=80)
            self.assertEqual(futura_srv.holding_regs[0], 4)
            await fn.async_turn_on()
            self.assertEqual(futura_srv.holding_regs[0], 6)

            # 3. Selects (ventilation, humidity, VZV priority, ext btn 1 mode, UTI direct mode)
            selects: list = []
            await select.async_setup_entry(hass, entry, selects.extend)
            sel_map = {s._attr_unique_id: s for s in selects}
            self.assertIn("aa:11:bb:22:cc:33_vzv_cb_priority", sel_map)
            self.assertIn("aa:11:bb:22:cc:33_coolbreeze_direct_mode", sel_map)
            await sel_map["aa:11:bb:22:cc:33_ventilation_mode"].async_select_option("level_4")
            self.assertEqual(sel_map["aa:11:bb:22:cc:33_ventilation_mode"].current_option, "level_4")
            await sel_map["aa:11:bb:22:cc:33_humidity_preference"].async_select_option("humid")
            self.assertEqual(sel_map["aa:11:bb:22:cc:33_humidity_preference"].current_option, "humid")
            await sel_map["aa:11:bb:22:cc:33_ext_btn_1_mode"].async_select_option("kitchen_hood")
            self.assertEqual(sel_map["aa:11:bb:22:cc:33_ext_btn_1_mode"].current_option, "kitchen_hood")
            await sel_map["aa:11:bb:22:cc:33_vzv_cb_priority"].async_select_option("temperature")
            self.assertEqual(futura_srv.holding_regs[20], 0)
            await sel_map["aa:11:bb:22:cc:33_coolbreeze_direct_mode"].async_select_option("heat")
            self.assertEqual(sel_map["aa:11:bb:22:cc:33_coolbreeze_direct_mode"].current_option, "heat")
            self.assertEqual(uti_srv.holding_regs[0], 2)
            with self.assertRaises(HomeAssistantError):
                await sel_map["aa:11:bb:22:cc:33_ventilation_mode"].async_select_option("invalid")

            # 4. Switches (hub + CoolBreeze cooling + VZV kitchenhood + ext btn 1 active)
            switches: list = []
            await switch.async_setup_entry(hass, entry, switches.extend)
            sw_map = {s._attr_unique_id: s for s in switches}
            self.assertIn("aa:11:bb:22:cc:33_cooling_enable", sw_map)
            self.assertIn("aa:11:bb:22:cc:33_vzv_kitchenhood_normally_open", sw_map)
            self.assertIn("aa:11:bb:22:cc:33_ext_btn_1_active", sw_map)
            await sw_map["aa:11:bb:22:cc:33_cooling_enable"].async_turn_on()
            self.assertTrue(sw_map["aa:11:bb:22:cc:33_cooling_enable"].is_on)
            await sw_map["aa:11:bb:22:cc:33_cooling_enable"].async_turn_off()
            self.assertFalse(sw_map["aa:11:bb:22:cc:33_cooling_enable"].is_on)
            await sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].async_turn_on()
            self.assertEqual(futura_srv.holding_regs[402], 0)
            self.assertEqual(futura_srv.holding_regs[403], 1)
            self.assertTrue(sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].is_on)
            self.assertEqual(sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].extra_state_attributes["slot"], 1)
            await sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].async_turn_off()
            self.assertEqual(futura_srv.holding_regs[403], 0)
            self.assertFalse(sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].is_on)

            # 5. Numbers (timers, target temp, VZV volumes, ALFA/UI/CO2 offsets, UTI capacity)
            numbers: list = []
            await number.async_setup_entry(hass, entry, numbers.extend)
            num_map = {n._attr_unique_id: n for n in numbers}
            self.assertIn("aa:11:bb:22:cc:33_vzv_boost_volume", num_map)
            self.assertIn("aa:11:bb:22:cc:33_alfa_1_ntc_temp_offset", num_map)
            self.assertIn("aa:11:bb:22:cc:33_coolbreeze_demanded_capacity", num_map)
            await num_map["aa:11:bb:22:cc:33_vzv_boost_volume"].async_set_native_value(95)
            self.assertEqual(num_map["aa:11:bb:22:cc:33_vzv_boost_volume"].native_value, 95.0)
            self.assertEqual(futura_srv.holding_regs[22], 95)
            # Setting duration writes present=1, timer=1200, active=0 and reflects ON on switch
            await num_map["aa:11:bb:22:cc:33_ext_btn_1_duration"].async_set_native_value(1200)
            self.assertEqual(num_map["aa:11:bb:22:cc:33_ext_btn_1_duration"].native_value, 1200.0)
            self.assertEqual(
                (futura_srv.holding_regs[400], futura_srv.holding_regs[402], futura_srv.holding_regs[403]),
                (1, 1200, 0),
            )
            self.assertTrue(sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].is_on)
            # Turning switch OFF clears both timer and hold-active
            await sw_map["aa:11:bb:22:cc:33_ext_btn_1_active"].async_turn_off()
            self.assertEqual((futura_srv.holding_regs[402], futura_srv.holding_regs[403]), (0, 0))
            await num_map["aa:11:bb:22:cc:33_alfa_1_temp_offset"].async_set_native_value(-1.5)
            self.assertEqual(num_map["aa:11:bb:22:cc:33_alfa_1_temp_offset"].native_value, -1.5)
            self.assertEqual(futura_srv.holding_regs[160], (-15) & 0xFFFF)
            await num_map["aa:11:bb:22:cc:33_alfa_1_ntc_temp_offset"].async_set_native_value(0.8)
            self.assertEqual(num_map["aa:11:bb:22:cc:33_alfa_1_ntc_temp_offset"].native_value, 0.8)
            await num_map["aa:11:bb:22:cc:33_coolbreeze_demanded_capacity"].async_set_native_value(24)
            self.assertEqual(num_map["aa:11:bb:22:cc:33_coolbreeze_demanded_capacity"].native_value, 24.0)
            self.assertEqual(uti_srv.holding_regs[1], 24)

            # 6. Buttons
            buttons: list = []
            await button.async_setup_entry(hass, entry, buttons.extend)
            btn_map = {b._attr_unique_id: b for b in buttons}
            await btn_map["aa:11:bb:22:cc:33_start_party"].async_press()
            self.assertEqual(futura_srv.holding_regs[5], 14400)
            await btn_map["aa:11:bb:22:cc:33_cancel_timed_modes"].async_press()
            self.assertEqual(futura_srv.holding_regs[5], 0)
            await btn_map["aa:11:bb:22:cc:33_cancel_away"].async_press()

            # 7. Sensors (hub + VZV + ALFA + UI + CO2 + UTI + external sensor monitor + attributes)
            sensors: list = []
            await sensor.async_setup_entry(hass, entry, sensors.extend)
            sens_map = {s._attr_unique_id: s for s in sensors}
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_temp_fresh"].native_value, 20.5)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_vzv_supply_dampers"].native_value, 5)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_vzv_exhaust_dampers"].native_value, 3)
            self.assertIn("Supply 1", sens_map["aa:11:bb:22:cc:33_vzv_identifying_zones"].native_value)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_ext_sens_1"].native_value, "not_present")
            self.assertIn("present", sens_map["aa:11:bb:22:cc:33_ext_sens_1"].extra_state_attributes)
            # Populate external sensor 1 and verify formatted value + away timestamp formatting
            await coord.async_write_external_sensor(
                1, present=True, temperature_c=21.4, humidity_pct=48, co2_ppm=620, floor_temperature_c=23.5
            )
            coord.data = await coord.async_fetch_snapshot()
            self.assertEqual(
                sens_map["aa:11:bb:22:cc:33_ext_sens_1"].native_value,
                "21.4°C, 48%, 620 ppm, floor 23.5°C",
            )
            coord.data.away_begin_ts = 1798617600
            self.assertIsNotNone(sens_map["aa:11:bb:22:cc:33_away_start"].native_value)
            coord.data.away_begin_ts = 0
            self.assertIsNone(sens_map["aa:11:bb:22:cc:33_away_start"].native_value)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_alfa_1_co2"].native_value, 590)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_alfa_1_ntc_temp"].native_value, 24.2)
            self.assertEqual(
                sens_map["aa:11:bb:22:cc:33_coolbreeze_uti_outdoor_model"].native_value,
                "G09LUC/LTCA/LTCN",
            )
            self.assertEqual(
                sens_map["aa:11:bb:22:cc:33_coolbreeze_uti_error"].native_value, "OK"
            )
            for s in sensors:
                _ = s.native_value
                _ = s.extra_state_attributes

            # 8. Binary Sensors (hub modes/errors/warnings + CoolBreeze + UTI + VarioBreeze)
            bins: list = []
            await binary_sensor.async_setup_entry(hass, entry, bins.extend)
            bin_map = {b._attr_unique_id: b for b in bins}
            for b in bins:
                _ = b.is_on
                _ = b.extra_state_attributes
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_mode_powered_on"].is_on)
            self.assertFalse(bin_map["aa:11:bb:22:cc:33_any_error"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_any_warning"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_filter_replacement_needed"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_coolbreeze_connected"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_coolbreeze_uti_compressor"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_vzv_identifying"].is_on)

            # 9. Verify zero duplicate unique_ids across all 8 platforms
            all_entities = climates + fans + selects + switches + numbers + buttons + sensors + bins
            unique_ids = [e._attr_unique_id for e in all_entities]
            self.assertEqual(len(unique_ids), len(set(unique_ids)))
            self.assertGreater(len(all_entities), 80)
        finally:
            await coord.async_shutdown_clients()
            await futura_srv.stop()
            await uti_srv.stop()

    async def test_basic_futura_m_without_coolbreeze_or_variobreeze(self) -> None:
        """Basic Futura M without CoolBreeze/VarioBreeze creates no CB/VZV entities & scales 1% RH."""
        futura_srv = build_futura_mock_server(
            humi_uses_tenths=False, with_coolbreeze=False, with_variobreeze=False
        )
        futura_srv.input_regs[14] = 2  # Futura M
        await futura_srv.start()

        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_basic", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", futura_srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client)
        coord.data = await coord.async_fetch_snapshot()
        entry.runtime_data = coord

        try:
            self.assertEqual(coord.data.device_info.model_name, "Futura M")
            self.assertFalse(coord.data.target_humidity_uses_tenths)
            self.assertFalse(coord.data.vzv_available)

            climates: list = []
            await climate.async_setup_entry(hass, entry, climates.extend)
            cl = climates[0]
            self.assertNotIn(HVACMode.COOL, cl.hvac_modes)
            self.assertNotIn(HVACMode.HEAT_COOL, cl.hvac_modes)
            await cl.async_set_humidity(75)
            # Must write raw 75 (not 750) because unit uses 1% scaling
            self.assertEqual(futura_srv.holding_regs[11], 75)

            switches: list = []
            await switch.async_setup_entry(hass, entry, switches.extend)
            sw_ids = {s._attr_unique_id for s in switches}
            self.assertNotIn("aa:11:bb:22:cc:33_cooling_enable", sw_ids)
            self.assertNotIn("aa:11:bb:22:cc:33_vzv_kitchenhood_normally_open", sw_ids)
        finally:
            await coord.async_shutdown_clients()
            await futura_srv.stop()

    async def test_coolbreeze_uti_disconnect_and_error_decoding(self) -> None:
        """UTI-INV-485 error codes decode accurately, and a UTI disconnect leaves Futura healthy."""
        futura_srv = build_futura_mock_server()
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        # Set defrost (bit 14), outdoor error (bit 13), and error code E.71.1 (0xE711)
        uti_srv.input_regs[0] = 2 | (1 << 13) | (1 << 14) | (1 << 15)
        uti_srv.input_regs[2] = 0xE711
        await futura_srv.start()
        await uti_srv.start()

        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_uti_err", unique_id="aa:11:bb:22:cc:33")
        f_client = AsyncModbusClient("127.0.0.1", futura_srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        cb_client = AsyncModbusClient(
            "127.0.0.1", uti_srv.port, unit_id=5, protocol=PROTOCOL_RTU_OVER_TCP, timeout=1.0
        )
        coord = FuturaCoordinator(hass, entry, f_client, coolbreeze_client=cb_client)
        coord.data = await coord.async_fetch_snapshot()
        entry.runtime_data = coord

        try:
            sensors: list = []
            bins: list = []
            await sensor.async_setup_entry(hass, entry, sensors.extend)
            await binary_sensor.async_setup_entry(hass, entry, bins.extend)
            sens_map = {s._attr_unique_id: s for s in sensors}
            bin_map = {b._attr_unique_id: b for b in bins}

            uti_err_sensor = sens_map["aa:11:bb:22:cc:33_coolbreeze_uti_error"]
            self.assertEqual(uti_err_sensor.native_value, "E.71.1: Discharge thermistor error")
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_coolbreeze_uti_defrost"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_coolbreeze_uti_err_outdoor"].is_on)

            # Stop UTI server: Futura snapshot must still succeed while UTI sensors go unavailable
            await uti_srv.stop()
            coord.data = await coord.async_fetch_snapshot()
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_temp_fresh"].native_value, 20.5)
            self.assertTrue(sens_map["aa:11:bb:22:cc:33_temp_fresh"].available)
            self.assertFalse(uti_err_sensor.available)
        finally:
            await coord.async_shutdown_clients()
            await futura_srv.stop()
            await uti_srv.stop()

    async def test_real_house_layout_cdab_and_noncontiguous_co2_slots(self) -> None:
        """Verify CDAB (swap: word), CO2 slots 2..6 + ALFA #1 discovery even without bitmasks, and all error/warning/config flags."""
        srv = build_futura_mock_server(word_order=WORD_ORDER_LITTLE)
        # Clear bitmasks to prove startup slot probing discovers non-contiguous slots 2..6 & ALFA 1
        srv.input_regs[66] = 0
        srv.input_regs[67] = 0
        srv.input_regs[68] = 0
        srv.input_regs[75] = 0
        # Zero UI #1 so only ALFA #1 (Kitchen) and CO2 #2..#6 (Bedroom..Guestroom) exist
        for a in range(100, 105):
            srv.input_regs[a] = 0
        rooms = [
            (2, 650, 212, 480),  # Bedroom (120..124)
            (3, 710, 223, 455),  # Study (125..129)
            (4, 580, 219, 470),  # Children left (130..134)
            (5, 600, 220, 465),  # Children right (135..139)
            (6, 510, 208, 495),  # Guestroom (140..144)
        ]
        for slot, co2, t10, h10 in rooms:
            base = 115 + (slot - 1) * 5
            srv.input_regs[base] = 20 + slot
            srv.input_regs[base + 1] = 0
            srv.input_regs[base + 2] = co2
            srv.input_regs[base + 3] = encode_int16(t10)
            srv.input_regs[base + 4] = h10

        await srv.start()
        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_house", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client)
        coord.data = await coord.async_fetch_snapshot()
        entry.runtime_data = coord

        try:
            self.assertEqual(coord.data.word_order, WORD_ORDER_LITTLE)
            self.assertEqual(sorted(coord.data.co2_sensors.keys()), [2, 3, 4, 5, 6])
            self.assertEqual(sorted(coord.data.alfa_controllers.keys()), [1])
            self.assertEqual(coord.data.ui_controllers, {})
            self.assertEqual(coord.data.uin1_voltage_v, 1.2)
            self.assertEqual(coord.data.rtc_battery_voltage_v, 3.045)

            sensors: list = []
            bins: list = []
            await sensor.async_setup_entry(hass, entry, sensors.extend)
            await binary_sensor.async_setup_entry(hass, entry, bins.extend)
            sens_map = {s._attr_unique_id: s for s in sensors}
            bin_map = {b._attr_unique_id: b for b in bins}

            # All 5 CO2 rooms + ALFA #1 + HW/FW/UIN1 voltages present
            for slot, co2, _, _ in rooms:
                self.assertEqual(sens_map[f"aa:11:bb:22:cc:33_sensor_{slot}_co2"].native_value, co2)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_alfa_1_co2"].native_value, 590)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_uin1_voltage"].native_value, 1.2)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_firmware_version"].native_value, str(0x00060701))

            # Granular error, warning, and fut_config capability binary sensors all present
            self.assertFalse(bin_map["aa:11:bb:22:cc:33_err_ambient_sensor"].is_on)
            self.assertFalse(bin_map["aa:11:bb:22:cc:33_err_io_board_comm"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_warn_filter_clogged"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_cfg_variobreeze_supported"].is_on)
            self.assertTrue(bin_map["aa:11:bb:22:cc:33_cfg_coolbreeze_supported"].is_on)
            # Static cfg_*, raw dig_in_*, and internal mbdev_stat_* disabled by default
            self.assertFalse(bin_map["aa:11:bb:22:cc:33_cfg_variobreeze_supported"]._attr_entity_registry_enabled_default)
            self.assertFalse(bin_map["aa:11:bb:22:cc:33_dig_in_boost"]._attr_entity_registry_enabled_default)
            self.assertFalse(sens_map["aa:11:bb:22:cc:33_mbdev_stat_reads"]._attr_entity_registry_enabled_default)
        finally:
            await coord.async_shutdown_clients()
            await srv.stop()

    async def test_dynamic_peripherals_vzv_availability_and_parallel_updates(self) -> None:
        """Late-arriving peripherals register dynamically; vanished ones & VZV go unavailable; PARALLEL_UPDATES=0."""
        for mod in (climate, fan, select, switch, number, button, sensor, binary_sensor):
            self.assertEqual(mod.PARALLEL_UPDATES, 0)

        srv = build_futura_mock_server(with_variobreeze=True)
        await srv.start()
        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_dyn", unique_id="aa:11:bb:22:cc:33")
        client = AsyncModbusClient("127.0.0.1", srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        coord = FuturaCoordinator(hass, entry, client)
        coord.data = await coord.async_fetch_snapshot()
        entry.runtime_data = coord

        try:
            sensors: list = []
            numbers: list = []
            selects: list = []
            switches: list = []
            await sensor.async_setup_entry(hass, entry, sensors.extend)
            await number.async_setup_entry(hass, entry, numbers.extend)
            await select.async_setup_entry(hass, entry, selects.extend)
            await switch.async_setup_entry(hass, entry, switches.extend)

            self.assertNotIn("aa:11:bb:22:cc:33_alfa_2_co2", {s._attr_unique_id for s in sensors})
            self.assertNotIn(
                "aa:11:bb:22:cc:33_alfa_2_temp_offset", {n._attr_unique_id for n in numbers}
            )

            # Hot-plug ALFA #2 and remove ALFA #1 on next periodic peripheral refresh
            srv.input_regs[75] = 0b00000010  # only ALFA #2
            for a in range(160, 166):
                srv.input_regs[a] = 0
            srv.input_regs[170], srv.input_regs[171], srv.input_regs[172] = 32, 0, 810
            srv.input_regs[173], srv.input_regs[174], srv.input_regs[175] = (
                encode_int16(230),
                450,
                encode_int16(250),
            )
            coord._peripherals_next_probe = 0.0
            new_snap = await coord.async_fetch_snapshot()
            coord.async_set_updated_data(new_snap)

            sens_map = {s._attr_unique_id: s for s in sensors}
            num_map = {n._attr_unique_id: n for n in numbers}
            # ALFA #2 entities dynamically added & available
            self.assertIn("aa:11:bb:22:cc:33_alfa_2_co2", sens_map)
            self.assertEqual(sens_map["aa:11:bb:22:cc:33_alfa_2_co2"].native_value, 810)
            self.assertTrue(sens_map["aa:11:bb:22:cc:33_alfa_2_co2"].available)
            self.assertIn("aa:11:bb:22:cc:33_alfa_2_temp_offset", num_map)
            self.assertTrue(num_map["aa:11:bb:22:cc:33_alfa_2_temp_offset"].available)
            # Vanished ALFA #1 entities now report unavailable
            self.assertFalse(sens_map["aa:11:bb:22:cc:33_alfa_1_co2"].available)
            self.assertFalse(num_map["aa:11:bb:22:cc:33_alfa_1_temp_offset"].available)

            # VZV entities go unavailable when vzv_available becomes False
            sel_map = {s._attr_unique_id: s for s in selects}
            sw_map = {s._attr_unique_id: s for s in switches}
            coord.data.vzv_available = False
            coord.data.vzv_cb_priority_control = None
            coord.data.vzv_kitchenhood_normally_open = None
            coord.data.vzv_boost_volume_per_run = None
            self.assertFalse(sel_map["aa:11:bb:22:cc:33_vzv_cb_priority"].available)
            self.assertFalse(sw_map["aa:11:bb:22:cc:33_vzv_kitchenhood_normally_open"].available)
            self.assertFalse(num_map["aa:11:bb:22:cc:33_vzv_boost_volume"].available)
        finally:
            await coord.async_shutdown_clients()
            await srv.stop()

    async def test_non_finite_writes_rejected_and_preset_parity_across_platforms(self) -> None:
        """NaN/+inf/-inf raise ServiceValidationError with zero writes; climate/fan/button presets match."""
        futura_srv = build_futura_mock_server(with_coolbreeze=True, with_variobreeze=True)
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await futura_srv.start()
        await uti_srv.start()

        hass = HomeAssistant()
        entry = ConfigEntry(entry_id="e_finite", unique_id="aa:11:bb:22:cc:33")
        f_client = AsyncModbusClient("127.0.0.1", futura_srv.port, unit_id=1, protocol=PROTOCOL_TCP)
        cb_client = AsyncModbusClient(
            "127.0.0.1", uti_srv.port, unit_id=5, protocol=PROTOCOL_RTU_OVER_TCP
        )
        coord = FuturaCoordinator(
            hass,
            entry,
            f_client,
            external_buttons_count=1,
            preset_durations=PresetDurations(boost=1500, party=10800),
            coolbreeze_client=cb_client,
            coolbreeze_allow_control=True,
        )
        coord.data = await coord.async_fetch_snapshot()
        entry.runtime_data = coord

        try:
            climates: list = []
            fans: list = []
            numbers: list = []
            buttons: list = []
            await climate.async_setup_entry(hass, entry, climates.extend)
            await fan.async_setup_entry(hass, entry, fans.extend)
            await number.async_setup_entry(hass, entry, numbers.extend)
            await button.async_setup_entry(hass, entry, buttons.extend)

            cl = climates[0]
            fn = fans[0]
            num_map = {n._attr_unique_id: n for n in numbers}
            btn_map = {b._attr_unique_id: b for b in buttons}

            # 1. Non-finite floats rejected cleanly across climate & all 4 number subclasses
            writes_before = len(futura_srv.write_log) + len(uti_srv.write_log)
            for bad in (float("nan"), float("inf"), float("-inf")):
                with self.assertRaises(ServiceValidationError):
                    await cl.async_set_temperature(temperature=bad)
                with self.assertRaises(ServiceValidationError):
                    await cl.async_set_humidity(bad)  # type: ignore[arg-type]
                with self.assertRaises(ServiceValidationError):
                    await num_map["aa:11:bb:22:cc:33_target_temperature"].async_set_native_value(bad)
                with self.assertRaises(ServiceValidationError):
                    await num_map["aa:11:bb:22:cc:33_ext_btn_1_duration"].async_set_native_value(bad)
                with self.assertRaises(ServiceValidationError):
                    await num_map["aa:11:bb:22:cc:33_alfa_1_temp_offset"].async_set_native_value(bad)
                with self.assertRaises(ServiceValidationError):
                    await num_map["aa:11:bb:22:cc:33_coolbreeze_demanded_capacity"].async_set_native_value(bad)
            self.assertEqual(len(futura_srv.write_log) + len(uti_srv.write_log), writes_before)

            # 2. Climate preset, Fan preset, and Button write identical HR 1..5 state
            for trigger in (
                lambda: cl.async_set_preset_mode("boost"),
                lambda: fn.async_set_preset_mode("boost"),
                lambda: btn_map["aa:11:bb:22:cc:33_start_boost"].async_press(),
            ):
                await btn_map["aa:11:bb:22:cc:33_cancel_timed_modes"].async_press()
                self.assertEqual(futura_srv.holding_regs[1], 0)
                await trigger()
                self.assertEqual(futura_srv.holding_regs[1], 1500)
        finally:
            await coord.async_shutdown_clients()
            await futura_srv.stop()
            await uti_srv.stop()


if __name__ == "__main__":
    unittest.main()
