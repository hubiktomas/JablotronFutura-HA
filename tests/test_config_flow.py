"""Tests for Jablotron Futura Config, CoolBreeze, Reconfigure, and Options flows."""

from __future__ import annotations

import unittest

from tests.ha_stubs import install_stubs

install_stubs()

from homeassistant.config_entries import AbortFlow, ConfigEntry  # noqa: E402

from custom_components.jablotron_futura.config_flow import (  # noqa: E402
    JablotronFuturaConfigFlow,
    JablotronFuturaOptionsFlow,
)
from custom_components.jablotron_futura.const import (  # noqa: E402
    CONF_ACCESS_CODE,
    CONF_CLEAR_ACCESS_CODE,
    CONF_CLOSE_AFTER_POLL,
    CONF_COOLBREEZE_ALLOW_CONTROL,
    CONF_COOLBREEZE_ENABLED,
    CONF_COOLBREEZE_HOST,
    CONF_COOLBREEZE_PORT,
    CONF_COOLBREEZE_PROTOCOL,
    CONF_COOLBREEZE_UNIT_ID,
    CONF_DEFAULT_BOOST_DURATION,
    CONF_DEFAULT_CIRCULATION_DURATION,
    CONF_DEFAULT_NIGHT_DURATION,
    CONF_DEFAULT_OVERPRESSURE_DURATION,
    CONF_DEFAULT_PARTY_DURATION,
    CONF_EXTERNAL_BUTTONS_COUNT,
    CONF_EXTERNAL_SENSORS_COUNT,
    CONF_HOST,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_TIMEOUT,
    CONF_UNIT_ID,
    CONF_WORD_ORDER,
    PROTOCOL_RTU_OVER_TCP,
    WORD_ORDER_BIG,
)
from tests.mock_modbus_server import (  # noqa: E402
    build_futura_mock_server,
    build_uti_mock_server,
)


class TestConfigFlow(unittest.IsolatedAsyncioTestCase):
    """Test user setup, validation errors, CoolBreeze step, reconfigure, and options."""

    async def test_user_flow_futura_only_and_duplicate_abort(self) -> None:
        srv = build_futura_mock_server()
        await srv.start()
        try:
            flow = JablotronFuturaConfigFlow()
            form = await flow.async_step_user()
            self.assertEqual(form["type"], "form")
            self.assertEqual(form["step_id"], "user")

            res = await flow.async_step_user(
                {
                    CONF_HOST: "127.0.0.1",
                    CONF_PORT: srv.port,
                    CONF_UNIT_ID: 1,
                    CONF_TIMEOUT: 3.0,
                    CONF_ACCESS_CODE: "",
                    CONF_COOLBREEZE_ENABLED: False,
                }
            )
            self.assertEqual(res["type"], "create_entry")
            self.assertEqual(res["title"], "Jablotron Futura L")
            self.assertEqual(flow._unique_id, "aa:11:bb:22:cc:33")

            # Duplicate unit aborts cleanly
            flow2 = JablotronFuturaConfigFlow()
            flow2._configured_unique_ids = {"aa:11:bb:22:cc:33"}
            with self.assertRaises(AbortFlow) as ctx:
                await flow2.async_step_user(
                    {
                        CONF_HOST: "127.0.0.1",
                        CONF_PORT: srv.port,
                        CONF_UNIT_ID: 1,
                        CONF_TIMEOUT: 3.0,
                        CONF_ACCESS_CODE: "",
                        CONF_COOLBREEZE_ENABLED: False,
                    }
                )
            self.assertEqual(ctx.exception.reason, "already_configured")
        finally:
            await srv.stop()

    async def test_user_flow_rejects_non_futura_device_id(self) -> None:
        srv = build_futura_mock_server()
        srv.input_regs[0] = 99  # Not Futura (39)
        await srv.start()
        try:
            flow = JablotronFuturaConfigFlow()
            res = await flow.async_step_user(
                {
                    CONF_HOST: "127.0.0.1",
                    CONF_PORT: srv.port,
                    CONF_UNIT_ID: 1,
                    CONF_TIMEOUT: 3.0,
                    CONF_ACCESS_CODE: "",
                    CONF_COOLBREEZE_ENABLED: False,
                }
            )
            self.assertEqual(res["type"], "form")
            self.assertEqual(res["errors"]["base"], "not_futura")
        finally:
            await srv.stop()

    async def test_user_flow_with_coolbreeze_step_and_reconfigure(self) -> None:
        futura_srv = build_futura_mock_server()
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await futura_srv.start()
        await uti_srv.start()
        try:
            flow = JablotronFuturaConfigFlow()
            step2 = await flow.async_step_user(
                {
                    CONF_HOST: "127.0.0.1",
                    CONF_PORT: futura_srv.port,
                    CONF_UNIT_ID: 1,
                    CONF_TIMEOUT: 3.0,
                    CONF_ACCESS_CODE: "1234",
                    CONF_COOLBREEZE_ENABLED: True,
                }
            )
            self.assertEqual(step2["type"], "form")
            self.assertEqual(step2["step_id"], "coolbreeze")

            done = await flow.async_step_coolbreeze(
                {
                    CONF_COOLBREEZE_HOST: "127.0.0.1",
                    CONF_COOLBREEZE_PORT: uti_srv.port,
                    CONF_COOLBREEZE_UNIT_ID: 5,
                    CONF_COOLBREEZE_PROTOCOL: PROTOCOL_RTU_OVER_TCP,
                    CONF_COOLBREEZE_ALLOW_CONTROL: False,
                }
            )
            self.assertEqual(done["type"], "create_entry")
            self.assertTrue(done["data"][CONF_COOLBREEZE_ENABLED])
            self.assertEqual(done["data"][CONF_ACCESS_CODE], 1234)

            # Reconfigure flow: never exposes stored access_code as default; keeps it when blank
            entry = ConfigEntry(
                entry_id="e1",
                unique_id="aa:11:bb:22:cc:33",
                data=done["data"],
            )
            reconf = JablotronFuturaConfigFlow()
            reconf._reconfigure_entry = entry
            reconf_form = await reconf.async_step_reconfigure()
            self.assertEqual(reconf_form["type"], "form")

            res = await reconf.async_step_reconfigure(
                {
                    CONF_HOST: "127.0.0.1",
                    CONF_PORT: futura_srv.port,
                    CONF_UNIT_ID: 1,
                    CONF_TIMEOUT: 4.0,
                    CONF_ACCESS_CODE: "",
                    CONF_CLEAR_ACCESS_CODE: False,
                    CONF_COOLBREEZE_ENABLED: False,
                }
            )
            self.assertEqual(res["type"], "abort")
            self.assertEqual(res["reason"], "reconfigure_successful")
            self.assertFalse(entry.data[CONF_COOLBREEZE_ENABLED])
            self.assertEqual(entry.data[CONF_ACCESS_CODE], 1234)

            # Reconfigure with clear_access_code=True clears stored code
            reconf2 = JablotronFuturaConfigFlow()
            reconf2._reconfigure_entry = entry
            res2 = await reconf2.async_step_reconfigure(
                {
                    CONF_HOST: "127.0.0.1",
                    CONF_PORT: futura_srv.port,
                    CONF_UNIT_ID: 1,
                    CONF_TIMEOUT: 4.0,
                    CONF_ACCESS_CODE: "",
                    CONF_CLEAR_ACCESS_CODE: True,
                    CONF_COOLBREEZE_ENABLED: False,
                }
            )
            self.assertEqual(res2["reason"], "reconfigure_successful")
            self.assertIsNone(entry.data[CONF_ACCESS_CODE])
        finally:
            await futura_srv.stop()
            await uti_srv.stop()

    async def test_validation_errors_host_and_access_code(self) -> None:
        flow = JablotronFuturaConfigFlow()
        res_host = await flow.async_step_user(
            {
                CONF_HOST: "http://192.168.1.50",
                CONF_PORT: 502,
                CONF_UNIT_ID: 1,
                CONF_TIMEOUT: 2.0,
                CONF_ACCESS_CODE: "",
                CONF_COOLBREEZE_ENABLED: False,
            }
        )
        self.assertEqual(res_host["errors"][CONF_HOST], "invalid_host")

        res_code = await flow.async_step_user(
            {
                CONF_HOST: "192.168.1.50",
                CONF_PORT: 502,
                CONF_UNIT_ID: 1,
                CONF_TIMEOUT: 2.0,
                CONF_ACCESS_CODE: "99999",
                CONF_COOLBREEZE_ENABLED: False,
            }
        )
        self.assertEqual(res_code["errors"][CONF_ACCESS_CODE], "invalid_access_code")

    async def test_restricted_firmware_subblock_fallback(self) -> None:
        """Older/minimal Futura firmware missing IR 10-11, 38, 49-51, 60-74 still sets up & polls cleanly."""
        from homeassistant.core import HomeAssistant

        from custom_components.jablotron_futura import async_setup_entry, async_unload_entry

        srv = build_futura_mock_server(with_coolbreeze=False, with_variobreeze=False)
        # Remove optional register sub-ranges to trigger ILLEGAL_DATA_ADDRESS on full blocks
        for addr in list(range(10, 12)) + [38] + list(range(49, 52)) + list(range(60, 75)):
            srv.input_regs.pop(addr, None)
        srv.input_regs[14] = 3  # Unknown variant -> graceful fallback name
        await srv.start()
        try:
            flow = JablotronFuturaConfigFlow()
            res = await flow.async_step_user(
                {
                    CONF_HOST: "127.0.0.1",
                    CONF_PORT: srv.port,
                    CONF_UNIT_ID: 1,
                    CONF_TIMEOUT: 3.0,
                    CONF_ACCESS_CODE: "",
                    CONF_COOLBREEZE_ENABLED: False,
                }
            )
            self.assertEqual(res["type"], "create_entry")
            self.assertEqual(res["title"], "Jablotron Futura (variant 3)")

            hass = HomeAssistant()
            entry = ConfigEntry(
                entry_id="e_s",
                title=res["title"],
                unique_id=flow._unique_id,
                data=res["data"],
            )
            self.assertTrue(await async_setup_entry(hass, entry))
            coord = entry.runtime_data
            self.assertEqual(coord.data.device_info.model_name, "Futura (variant 3)")
            self.assertEqual(coord.data.temp_ambient, 2.5)
            self.assertIsNone(coord.data.uin1_voltage_v)
            self.assertEqual(coord.data.rtc_battery_voltage_v, 3.045)
            # Second poll uses cached working sub-block plans with zero extra exceptions
            exc_before = coord.client.metrics.exception_errors
            coord.data = await coord.async_fetch_snapshot()
            self.assertEqual(coord.client.metrics.exception_errors, exc_before)
            self.assertTrue(await async_unload_entry(hass, entry))
        finally:
            await srv.stop()

    async def test_options_flow(self) -> None:
        entry = ConfigEntry(entry_id="e1", unique_id="aa:11:bb:22:cc:33")
        opt_flow = JablotronFuturaOptionsFlow()
        opt_flow.config_entry = entry
        form = await opt_flow.async_step_init()
        self.assertEqual(form["type"], "form")

        saved = await opt_flow.async_step_init(
            {
                CONF_SCAN_INTERVAL: 15,
                CONF_WORD_ORDER: WORD_ORDER_BIG,
                CONF_CLOSE_AFTER_POLL: True,
                CONF_DEFAULT_BOOST_DURATION: 1200,
                CONF_DEFAULT_CIRCULATION_DURATION: 1200,
                CONF_DEFAULT_OVERPRESSURE_DURATION: 900,
                CONF_DEFAULT_NIGHT_DURATION: 3600,
                CONF_DEFAULT_PARTY_DURATION: 10800,
                CONF_EXTERNAL_BUTTONS_COUNT: 3,
                CONF_EXTERNAL_SENSORS_COUNT: 4,
            }
        )
        self.assertEqual(saved["type"], "create_entry")
        self.assertEqual(saved["data"][CONF_SCAN_INTERVAL], 15)
        self.assertEqual(saved["data"][CONF_EXTERNAL_BUTTONS_COUNT], 3)
        self.assertEqual(saved["data"][CONF_EXTERNAL_SENSORS_COUNT], 4)


if __name__ == "__main__":
    unittest.main()
