"""Real Home Assistant Core integration tests (executed by pytest in CI).

Skipped harmlessly when running standalone `python -m unittest discover -s tests`
without `pytest-homeassistant-custom-component` installed.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

try:
    import pytest
    from homeassistant.config_entries import SOURCE_RECONFIGURE
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
    )

    _HAS_REAL_HA = hasattr(HomeAssistant, "async_block_till_done")
except ImportError:  # pragma: no cover - local unittest environment without HA Core
    _HAS_REAL_HA = False

if _HAS_REAL_HA:
    from custom_components.jablotron_futura.const import (
        CONF_ACCESS_CODE,
        CONF_CLEAR_ACCESS_CODE,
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
        CONF_SCAN_INTERVAL,
        CONF_TIMEOUT,
        CONF_UNIT_ID,
        DOMAIN,
        PLATFORMS,
        PROTOCOL_RTU_OVER_TCP,
        SERVICE_CLEAR_AWAY,
        SERVICE_READ_REGISTERS,
        SERVICE_SET_AWAY,
        SERVICE_SET_EXTERNAL_SENSOR,
        SERVICE_TRIGGER_EXTERNAL_BUTTON,
    )
    from tests.mock_modbus_server import build_futura_mock_server, build_uti_mock_server

    @pytest.fixture(autouse=True, scope="session")
    def mock_bluetooth_adapters():
        """Override upstream phcc autouse bluetooth fixture (unneeded here & broken with habluetooth 10.x)."""
        yield

    @pytest.fixture(autouse=True)
    def auto_enable_custom_integrations(enable_custom_integrations):
        """Enable loading custom_components/jablotron_futura in real HA Core."""
        yield

    async def test_real_ha_setup_polling_writes_and_zero_deprecations(
        hass: HomeAssistant,
        socket_enabled,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Full setup, periodic polling, climate/fan writes, and zero deprecation warnings in real HA."""
        srv = build_futura_mock_server(with_coolbreeze=True, with_variobreeze=True)
        await srv.start()
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Jablotron Futura L",
            unique_id="aa:11:bb:22:cc:33",
            data={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: srv.port,
                CONF_UNIT_ID: 1,
                CONF_TIMEOUT: 3.0,
            },
            options={
                CONF_SCAN_INTERVAL: 10,
                CONF_EXTERNAL_BUTTONS_COUNT: 1,
                CONF_EXTERNAL_SENSORS_COUNT: 1,
            },
        )
        entry.add_to_hass(hass)

        try:
            with caplog.at_level(logging.WARNING):
                assert await hass.config_entries.async_setup(entry.entry_id)
                await hass.async_block_till_done()

            # All 8 platforms must register cleanly in real HA EntityRegistry
            ent_reg = er.async_get(hass)
            registered_domains = {
                ent.domain
                for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
            }
            for platform in PLATFORMS:
                assert str(platform) in registered_domains, (
                    f"Platform {platform} missing from EntityRegistry"
                )

            # Hub + CoolBreeze, VarioBreeze, ALFA, UI, CO2 sub-devices link via via_device_id
            dev_reg = dr.async_get(hass)
            devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
            hub_id = entry.runtime_data.hub_device_id
            assert hub_id is not None
            child_devices = [d for d in devices if d.id != hub_id]
            assert len(child_devices) >= 5
            assert all(d.via_device_id == hub_id for d in child_devices)

            # Climate & Fan entities must register cleanly and reflect Futura state
            climate_state = hass.states.get("climate.jablotron_futura_l_climate")
            assert climate_state is not None
            assert climate_state.state == "heat_cool"
            assert climate_state.attributes["current_temperature"] == 22.5
            assert climate_state.attributes["temperature"] == 22.0

            fan_state = hass.states.get("fan.jablotron_futura_l_ventilation")
            assert fan_state is not None
            assert fan_state.state == "on"
            assert fan_state.attributes["preset_mode"] == "auto"

            # Exercise entity writes + domain actions via real HA service bus
            await hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": "climate.jablotron_futura_l_climate", "temperature": 23.5},
                blocking=True,
            )
            assert srv.holding_regs[10] == 235

            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_EXTERNAL_SENSOR,
                {"slot": 1, "present": True, "temperature": 21.4, "humidity": 48},
                blocking=True,
            )
            assert srv.holding_regs[300] == 1
            assert srv.holding_regs[302] == 214
            assert srv.holding_regs[303] == 48

            await hass.services.async_call(
                DOMAIN,
                SERVICE_TRIGGER_EXTERNAL_BUTTON,
                {"slot": 1, "mode": "boost", "duration": 900},
                blocking=True,
            )
            assert (srv.holding_regs[402], srv.holding_regs[403]) == (900, 0)

            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_AWAY,
                {"start": "2035-06-01T08:00:00", "end": "2035-06-05T18:00:00"},
                blocking=True,
            )
            assert entry.runtime_data.data.away_begin_ts > 0
            await hass.services.async_call(DOMAIN, SERVICE_CLEAR_AWAY, {}, blocking=True)
            assert entry.runtime_data.data.away_begin_ts == 0

            read_resp = await hass.services.async_call(
                DOMAIN,
                SERVICE_READ_REGISTERS,
                {"address": 30, "count": 4, "register_type": "input"},
                blocking=True,
                return_response=True,
            )
            assert read_resp["values"][0] == 25

            # Advance time for debounced refresh & periodic coordinator polling
            reads_before = srv.read_count
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=15))
            await hass.async_block_till_done(wait_background_tasks=True)
            assert srv.read_count > reads_before

            # Assert zero deprecation / coordinator warnings from jablotron_futura
            # (exclude HA's mandatory "custom integration ... has not been tested" notice)
            futura_warnings = [
                rec.message
                for rec in caplog.records
                if rec.levelno >= logging.WARNING
                and "has not been tested by Home Assistant" not in rec.message
                and ("jablotron_futura" in rec.name or "jablotron_futura" in rec.message)
            ]
            assert futura_warnings == []

            assert await hass.config_entries.async_unload(entry.entry_id)
            await asyncio.sleep(0)
            await hass.async_block_till_done(wait_background_tasks=True)
        finally:
            if entry.state.name == "LOADED":
                await hass.config_entries.async_unload(entry.entry_id)
                await hass.async_block_till_done(wait_background_tasks=True)
            await srv.stop()

    def test_real_ha_coordinator_namespace_collision_guard() -> None:
        """Verify FuturaCoordinator overrides only _async_update_data on real DataUpdateCoordinator."""
        from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

        from custom_components.jablotron_futura.coordinator import FuturaCoordinator

        overridden = {
            name
            for name, attr in vars(FuturaCoordinator).items()
            if not name.startswith("__") and callable(attr)
        } & set(dir(DataUpdateCoordinator))
        assert overridden == {"_async_update_data"}

    async def test_real_ha_reconfigure_single_reload_and_clean_coolbreeze_disable(
        hass: HomeAssistant,
        socket_enabled,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Reconfigure disables CoolBreeze, drops stale keys, and reloads cleanly without deprecation warnings."""
        futura_srv = build_futura_mock_server(with_coolbreeze=True)
        uti_srv = build_uti_mock_server(protocol=PROTOCOL_RTU_OVER_TCP)
        await futura_srv.start()
        await uti_srv.start()

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Jablotron Futura L",
            unique_id="aa:11:bb:22:cc:33",
            data={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: futura_srv.port,
                CONF_UNIT_ID: 1,
                CONF_TIMEOUT: 3.0,
                CONF_COOLBREEZE_ENABLED: True,
                CONF_COOLBREEZE_HOST: "127.0.0.1",
                CONF_COOLBREEZE_PORT: uti_srv.port,
                CONF_COOLBREEZE_UNIT_ID: 5,
                CONF_COOLBREEZE_PROTOCOL: PROTOCOL_RTU_OVER_TCP,
                CONF_COOLBREEZE_ALLOW_CONTROL: False,
            },
        )
        entry.add_to_hass(hass)

        try:
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

            with caplog.at_level(logging.WARNING):
                caplog.clear()
                init = await hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
                )
                assert init["type"] == "form"
                assert init["step_id"] == "reconfigure"

                result = await hass.config_entries.flow.async_configure(
                    init["flow_id"],
                    {
                        CONF_HOST: "127.0.0.1",
                        CONF_PORT: futura_srv.port,
                        CONF_UNIT_ID: 1,
                        CONF_TIMEOUT: 4.0,
                        CONF_ACCESS_CODE: "",
                        CONF_CLEAR_ACCESS_CODE: False,
                        CONF_COOLBREEZE_ENABLED: False,
                    },
                )
                await hass.async_block_till_done()

            assert result["type"] == "abort"
            assert result["reason"] == "reconfigure_successful"
            assert entry.data[CONF_COOLBREEZE_ENABLED] is False
            assert CONF_COOLBREEZE_HOST not in entry.data
            assert entry.runtime_data.coolbreeze_client is None

            reconf_warnings = [
                rec.message
                for rec in caplog.records
                if rec.levelno >= logging.WARNING
                and "has not been tested by Home Assistant" not in rec.message
                and (
                    "async_update_reload_and_abort" in rec.message
                    or "jablotron_futura" in rec.name
                    or "jablotron_futura" in rec.message
                )
            ]
            assert reconf_warnings == []

            assert await hass.config_entries.async_unload(entry.entry_id)
            await asyncio.sleep(0)
            await hass.async_block_till_done(wait_background_tasks=True)
        finally:
            if entry.state.name == "LOADED":
                await hass.config_entries.async_unload(entry.entry_id)
                await hass.async_block_till_done(wait_background_tasks=True)
            await futura_srv.stop()
            await uti_srv.stop()
