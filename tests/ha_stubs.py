"""Lightweight Home Assistant & voluptuous stubs for running unit tests without HA Core."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from datetime import UTC, datetime
from enum import Enum, IntFlag, StrEnum
from typing import Any


def install_stubs() -> None:
    """Install minimal homeassistant and voluptuous stubs if not already installed."""
    if "voluptuous" not in sys.modules and importlib.util.find_spec("voluptuous") is None:
        vol_mod = types.ModuleType("voluptuous")
        vol_mod.Schema = lambda s, **kw: s
        vol_mod.Required = lambda k, **kw: k
        vol_mod.Optional = lambda k, **kw: k
        vol_mod.All = lambda *args, **kw: args
        vol_mod.Coerce = lambda t: t
        vol_mod.Range = lambda **kw: kw
        vol_mod.In = lambda vals: vals
        sys.modules["voluptuous"] = vol_mod

    if "homeassistant" in sys.modules:
        return

    def _pkg(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        mod.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = mod
        return mod

    _pkg("homeassistant")
    _pkg("homeassistant.components")
    _pkg("homeassistant.helpers")

    # homeassistant.const
    const_mod = _pkg("homeassistant.const")

    class Platform(StrEnum):
        BINARY_SENSOR = "binary_sensor"
        BUTTON = "button"
        CLIMATE = "climate"
        FAN = "fan"
        NUMBER = "number"
        SELECT = "select"
        SENSOR = "sensor"
        SWITCH = "switch"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class UnitOfTemperature(StrEnum):
        CELSIUS = "°C"

    class UnitOfTime(StrEnum):
        SECONDS = "s"

    class UnitOfPower(StrEnum):
        WATT = "W"

    class UnitOfElectricPotential(StrEnum):
        VOLT = "V"
        MILLIVOLT = "mV"

    class UnitOfVolumeFlowRate(StrEnum):
        CUBIC_METERS_PER_HOUR = "m³/h"

    class UnitOfRatio(StrEnum):
        PARTS_PER_MILLION = "ppm"

    const_mod.Platform = Platform
    const_mod.EntityCategory = EntityCategory
    const_mod.PERCENTAGE = "%"
    const_mod.CONCENTRATION_PARTS_PER_MILLION = "ppm"
    const_mod.UnitOfTemperature = UnitOfTemperature
    const_mod.UnitOfTime = UnitOfTime
    const_mod.UnitOfPower = UnitOfPower
    const_mod.UnitOfElectricPotential = UnitOfElectricPotential
    const_mod.UnitOfVolumeFlowRate = UnitOfVolumeFlowRate
    const_mod.UnitOfRatio = UnitOfRatio
    const_mod.ATTR_TEMPERATURE = "temperature"

    # homeassistant.util.dt
    _pkg("homeassistant.util")
    dt_mod = _pkg("homeassistant.util.dt")
    dt_mod.get_default_time_zone = lambda: UTC
    dt_mod.now = lambda tz=None: datetime.now(tz or UTC)

    # homeassistant.core
    core_mod = _pkg("homeassistant.core")

    class _ServiceRegistry:
        def __init__(self) -> None:
            self._handlers: dict[tuple[str, str], dict[str, Any]] = {}

        def has_service(self, domain: str, service: str) -> bool:
            return (domain, service) in self._handlers

        def async_register(
            self,
            domain: str,
            service: str,
            handler: Any,
            schema: Any = None,
            supports_response: Any = None,
        ) -> None:
            self._handlers[(domain, service)] = {
                "handler": handler,
                "schema": schema,
                "supports_response": supports_response,
            }

        async def async_call(
            self, domain: str, service: str, data: dict[str, Any] | None = None
        ) -> Any:
            call = types.SimpleNamespace(data=data or {})
            return await self._handlers[(domain, service)]["handler"](call)

    class _ConfigEntriesManager:
        def __init__(self) -> None:
            self.entries: list[Any] = []
            self.forwarded: list[tuple[str, list[Any]]] = []
            self.unloaded: list[tuple[str, list[Any]]] = []
            self.reloaded: list[str] = []

        def async_loaded_entries(self, domain: str) -> list[Any]:
            return list(self.entries)

        async def async_forward_entry_setups(
            self, entry: Any, platforms: list[Any]
        ) -> None:
            self.forwarded.append((entry.entry_id, list(platforms)))

        async def async_unload_platforms(
            self, entry: Any, platforms: list[Any]
        ) -> bool:
            self.unloaded.append((entry.entry_id, list(platforms)))
            return True

        async def async_reload(self, entry_id: str) -> None:
            self.reloaded.append(entry_id)

    class HomeAssistant:
        def __init__(self) -> None:
            self.tasks: list[Any] = []
            self.services = _ServiceRegistry()
            self.config_entries = _ConfigEntriesManager()

        def async_create_task(self, coro: Any) -> Any:
            task = asyncio.create_task(coro)
            self.tasks.append(task)
            return task

    core_mod.HomeAssistant = HomeAssistant
    core_mod.callback = lambda fn: fn
    core_mod.ServiceCall = object
    core_mod.ServiceResponse = dict
    core_mod.SupportsResponse = Enum("SupportsResponse", ["NONE", "OPTIONAL", "ONLY"])

    # homeassistant.exceptions
    exc_mod = _pkg("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        pass

    class ConfigEntryNotReady(HomeAssistantError):
        pass

    exc_mod.HomeAssistantError = HomeAssistantError
    exc_mod.ConfigEntryNotReady = ConfigEntryNotReady

    # homeassistant.config_entries
    ce_mod = _pkg("homeassistant.config_entries")

    class AbortFlow(Exception):
        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    class ConfigEntry:
        def __class_getitem__(cls, item: Any) -> type:
            return cls

        def __init__(
            self,
            entry_id: str = "entry_1",
            title: str = "Jablotron Futura L",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
            unique_id: str | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.title = title
            self.data = dict(data or {})
            self.options = dict(options or {})
            self.unique_id = unique_id
            self.runtime_data: Any = None
            self._unload_cbs: list[Any] = []
            self._update_listeners: list[Any] = []

        def add_update_listener(self, cb: Any) -> Any:
            self._update_listeners.append(cb)
            return lambda: self._update_listeners.remove(cb)

        def async_on_unload(self, cb: Any) -> None:
            self._unload_cbs.append(cb)

    class ConfigFlow:
        def __init_subclass__(cls, domain: str | None = None, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        hass: Any = None
        _unique_id: str | None = None
        _configured_unique_ids: set[str]
        _reconfigure_entry: ConfigEntry | None = None

        async def async_set_unique_id(self, unique_id: str | None) -> None:
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            configured = getattr(self, "_configured_unique_ids", set())
            if self._unique_id and self._unique_id in configured:
                raise AbortFlow("already_configured")

        def _abort_if_unique_id_mismatch(self, *, reason: str = "wrong_device") -> None:
            entry = self._reconfigure_entry
            if entry and entry.unique_id and self._unique_id != entry.unique_id:
                raise AbortFlow(reason)

        def _get_reconfigure_entry(self) -> ConfigEntry:
            assert self._reconfigure_entry is not None
            return self._reconfigure_entry

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": dict(errors or {}),
                "description_placeholders": description_placeholders,
            }

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_update_reload_and_abort(
            self, entry: ConfigEntry, *, data_updates: dict[str, Any]
        ) -> dict[str, Any]:
            entry.data.update(data_updates)
            return {
                "type": "abort",
                "reason": "reconfigure_successful",
                "data": dict(entry.data),
            }

    class OptionsFlow:
        config_entry: ConfigEntry

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": dict(errors or {}),
            }

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

    ce_mod.AbortFlow = AbortFlow
    ce_mod.ConfigEntry = ConfigEntry
    ce_mod.ConfigFlow = ConfigFlow
    ce_mod.ConfigFlowResult = dict
    ce_mod.OptionsFlow = OptionsFlow

    # homeassistant.components.diagnostics
    diag_mod = _pkg("homeassistant.components.diagnostics")

    def async_redact_data(data: Any, to_redact: set[str]) -> Any:
        if isinstance(data, dict):
            return {
                k: "**REDACTED**" if k in to_redact else async_redact_data(v, to_redact)
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [async_redact_data(item, to_redact) for item in data]
        return data

    diag_mod.async_redact_data = async_redact_data

    # homeassistant.helpers.device_registry
    dr_mod = _pkg("homeassistant.helpers.device_registry")
    dr_mod.CONNECTION_NETWORK_MAC = "mac"

    class DeviceInfo(dict):
        __dataclass_fields__ = {"via_device_id": True, "connections": True}

    class _DeviceRegistryStub:
        def __init__(self) -> None:
            self._next_id = 0
            self.devices: dict[str, dict[str, Any]] = {}

        def async_get_or_create(self, **kwargs: Any) -> Any:
            self._next_id += 1
            dev_id = f"dev_{self._next_id}"
            self.devices[dev_id] = dict(kwargs)
            return types.SimpleNamespace(id=dev_id, **kwargs)

    dr_mod.DeviceInfo = DeviceInfo
    dr_mod.async_get = lambda hass: (
        getattr(hass, "_device_registry", None)
        or (setattr(hass, "_device_registry", _DeviceRegistryStub()) or hass._device_registry)
    )

    def format_mac(mac: str) -> str:
        cleaned = mac.strip().lower().replace("-", "").replace(":", "").replace(".", "")
        if len(cleaned) == 12:
            return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))
        return mac.strip().lower()

    dr_mod.format_mac = format_mac

    # homeassistant.helpers.selector
    sel_mod = _pkg("homeassistant.helpers.selector")

    class _SelectorStub:
        def __init__(self, config: Any = None, **kwargs: Any) -> None:
            self.config = config
            self.kwargs = kwargs

    class TextSelectorType(StrEnum):
        TEXT = "text"
        PASSWORD = "password"

    class SelectSelectorMode(StrEnum):
        DROPDOWN = "dropdown"
        LIST = "list"

    class NumberSelectorMode(StrEnum):
        BOX = "box"
        SLIDER = "slider"

    sel_mod.BooleanSelector = _SelectorStub
    sel_mod.NumberSelector = _SelectorStub
    sel_mod.NumberSelectorConfig = _SelectorStub
    sel_mod.NumberSelectorMode = NumberSelectorMode
    sel_mod.SelectSelector = _SelectorStub
    sel_mod.SelectSelectorConfig = _SelectorStub
    sel_mod.SelectSelectorMode = SelectSelectorMode
    sel_mod.TextSelector = _SelectorStub
    sel_mod.TextSelectorConfig = _SelectorStub
    sel_mod.TextSelectorType = TextSelectorType

    # homeassistant.helpers.entity_platform / config_validation / typing
    ep_mod = _pkg("homeassistant.helpers.entity_platform")
    ep_mod.AddEntitiesCallback = Any

    cv_mod = _pkg("homeassistant.helpers.config_validation")
    cv_mod.string = str
    cv_mod.boolean = bool
    cv_mod.ensure_list = lambda x: x if isinstance(x, list) else [x]
    cv_mod.config_entry_only_config_schema = lambda domain: (lambda cfg: cfg)

    typ_mod = _pkg("homeassistant.helpers.typing")
    typ_mod.ConfigType = dict[str, Any]

    # homeassistant.helpers.update_coordinator
    uc_mod = _pkg("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item: Any) -> type:
            return cls

        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            name: str,
            update_interval: Any = None,
            config_entry: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.config_entry = config_entry
            self.data: Any = None
            self.last_update_success = True
            self._listeners: list[Any] = []
            self.refresh_requests: int = 0

        def async_set_updated_data(self, data: Any) -> None:
            self.data = data
            self.last_update_success = True
            for cb in list(self._listeners):
                cb()

        async def async_config_entry_first_refresh(self) -> None:
            try:
                self.data = await self._async_update_data()
                self.last_update_success = True
            except UpdateFailed as err:
                self.last_update_success = False
                raise ConfigEntryNotReady(str(err)) from err

        async def async_request_refresh(self) -> None:
            self.refresh_requests += 1

        def _schedule_refresh(self) -> None:
            """Mirror HA Core DataUpdateCoordinator._schedule_refresh() zero-arg signature."""
            return None

        def async_add_listener(self, cb: Any, context: Any = None) -> Any:
            self._listeners.append(cb)
            self._schedule_refresh()
            return lambda: self._listeners.remove(cb)

    class CoordinatorEntity:
        def __class_getitem__(cls, item: Any) -> type:
            return cls

        coordinator_context: Any = None

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

        def _handle_coordinator_update(self) -> None:
            return None

        async def async_added_to_hass(self) -> None:
            self.coordinator.async_add_listener(
                self._handle_coordinator_update, self.coordinator_context
            )

        @property
        def available(self) -> bool:
            return bool(self.coordinator.last_update_success)

    uc_mod.DataUpdateCoordinator = DataUpdateCoordinator
    uc_mod.CoordinatorEntity = CoordinatorEntity
    uc_mod.UpdateFailed = UpdateFailed

    # Entity platforms
    clim_mod = _pkg("homeassistant.components.climate")

    class HVACMode(StrEnum):
        OFF = "off"
        HEAT = "heat"
        COOL = "cool"
        HEAT_COOL = "heat_cool"
        FAN_ONLY = "fan_only"

    class HVACAction(StrEnum):
        OFF = "off"
        HEATING = "heating"
        COOLING = "cooling"
        FAN = "fan"
        IDLE = "idle"

    class ClimateEntityFeature(IntFlag):
        TARGET_TEMPERATURE = 1
        TARGET_HUMIDITY = 4
        FAN_MODE = 8
        PRESET_MODE = 16
        TURN_OFF = 128
        TURN_ON = 256

    class ClimateServiceArgument(StrEnum):
        HVAC_MODE = "hvac_mode"

    class ClimateEntity:
        @property
        def native_temperature_unit(self):
            return getattr(self, "_attr_native_temperature_unit", None)

        @property
        def native_current_temperature(self):
            return getattr(self, "_attr_native_current_temperature", None)

        @property
        def native_target_temperature(self):
            return getattr(self, "_attr_native_target_temperature", None)

        @property
        def current_temperature(self):
            return self.native_current_temperature

        @property
        def target_temperature(self):
            return self.native_target_temperature

        @property
        def hvac_modes(self):
            return getattr(self, "_attr_hvac_modes", [])

        @property
        def preset_modes(self):
            return getattr(self, "_attr_preset_modes", [])

    clim_mod.ATTR_HVAC_MODE = "hvac_mode"
    clim_mod.ClimateServiceArgument = ClimateServiceArgument
    clim_mod.HVACMode = HVACMode
    clim_mod.HVACAction = HVACAction
    clim_mod.ClimateEntityFeature = ClimateEntityFeature
    clim_mod.ClimateEntity = ClimateEntity

    fan_mod = _pkg("homeassistant.components.fan")

    class FanEntityFeature(IntFlag):
        SET_SPEED = 1
        PRESET_MODE = 8
        TURN_OFF = 16
        TURN_ON = 32

    fan_mod.FanEntityFeature = FanEntityFeature
    fan_mod.FanEntity = type("FanEntity", (), {})

    select_mod = _pkg("homeassistant.components.select")
    select_mod.SelectEntity = type("SelectEntity", (), {})

    switch_mod = _pkg("homeassistant.components.switch")

    class SwitchDeviceClass(StrEnum):
        SWITCH = "switch"

    switch_mod.SwitchDeviceClass = SwitchDeviceClass
    switch_mod.SwitchEntity = type("SwitchEntity", (), {})

    num_mod = _pkg("homeassistant.components.number")

    class NumberDeviceClass(StrEnum):
        TEMPERATURE = "temperature"
        DURATION = "duration"
        VOLUME_FLOW_RATE = "volume_flow_rate"

    class NumberMode(StrEnum):
        AUTO = "auto"
        BOX = "box"
        SLIDER = "slider"

    num_mod.NumberDeviceClass = NumberDeviceClass
    num_mod.NumberMode = NumberMode
    num_mod.NumberEntity = type("NumberEntity", (), {})

    btn_mod = _pkg("homeassistant.components.button")
    btn_mod.ButtonEntity = type("ButtonEntity", (), {})

    sensor_mod = _pkg("homeassistant.components.sensor")

    class SensorDeviceClass(StrEnum):
        TEMPERATURE = "temperature"
        HUMIDITY = "humidity"
        POWER = "power"
        VOLTAGE = "voltage"
        CO2 = "carbon_dioxide"
        TIMESTAMP = "timestamp"
        VOLUME_FLOW_RATE = "volume_flow_rate"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"
        TOTAL = "total"
        TOTAL_INCREASING = "total_increasing"

    sensor_mod.SensorDeviceClass = SensorDeviceClass
    sensor_mod.SensorStateClass = SensorStateClass
    sensor_mod.SensorEntity = type("SensorEntity", (), {})

    bs_mod = _pkg("homeassistant.components.binary_sensor")

    class BinarySensorDeviceClass(StrEnum):
        RUNNING = "running"
        OPENING = "opening"
        COLD = "cold"
        PROBLEM = "problem"
        SAFETY = "safety"
        BATTERY = "battery"
        CONNECTIVITY = "connectivity"

    bs_mod.BinarySensorDeviceClass = BinarySensorDeviceClass
    bs_mod.BinarySensorEntity = type("BinarySensorEntity", (), {})
