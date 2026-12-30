"""Climate platform for Jablotron Futura (with CoolBreeze heating/cooling).

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    MAX_TARGET_TEMP,
    MIN_TARGET_TEMP,
    VENTILATION_AUTO,
    VENTILATION_OFF,
    VENTILATION_OPTION_TO_RAW,
    VENTILATION_RAW_TO_OPTION,
)
from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import FuturaEntity, build_hub_device_info
from .registers import (
    HR_BOOST_TM,
    HR_CIRCULATION_TM,
    HR_COOLING_ENABLE,
    HR_HEATING_ENABLE,
    HR_HUMI_SET,
    HR_NIGHT_TM,
    HR_OVERPRESSURE_TM,
    HR_PARTY_TM,
    HR_TEMP_SET,
    HR_VENTILATION,
    FuturaData,
    encode_humidity_setpoint,
)

try:
    from homeassistant.components.climate import ClimateServiceArgument

    _ATTR_HVAC_MODE: str = ClimateServiceArgument.HVAC_MODE
except ImportError:
    from homeassistant.components.climate import ATTR_HVAC_MODE as _ATTR_HVAC_MODE

_USE_NATIVE_CLIMATE_TEMP = hasattr(ClimateEntity, "native_temperature_unit")

PRESET_NONE = "none"
PRESET_BOOST = "boost"
PRESET_CIRCULATION = "circulation"
PRESET_OVERPRESSURE = "overpressure"
PRESET_NIGHT = "night"
PRESET_PARTY = "party"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Jablotron Futura climate entity."""
    coordinator = entry.runtime_data
    if coordinator.data is None:
        return
    async_add_entities([FuturaClimate(entry, coordinator, coordinator.data)])


class FuturaClimate(FuturaEntity, ClimateEntity):
    """Unified ClimateEntity for Jablotron Futura ventilation + CoolBreeze HVAC."""

    _attr_min_temp = MIN_TARGET_TEMP
    _attr_max_temp = MAX_TARGET_TEMP
    _attr_target_temperature_step = 0.5
    _attr_min_humidity = 25
    _attr_max_humidity = 75
    _attr_fan_modes = ["off", "level_1", "level_2", "level_3", "level_4", "level_5", "auto"]
    _attr_translation_key = "futura_climate"

    if _USE_NATIVE_CLIMATE_TEMP:
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

        @property
        def native_current_temperature(self) -> float | None:
            data = self.futura_data
            return data.temp_indoor if data else None

        @property
        def native_target_temperature(self) -> float | None:
            data = self.futura_data
            return data.target_temp_c if data else None
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS

        @property
        def current_temperature(self) -> float | None:
            data = self.futura_data
            return data.temp_indoor if data else None

        @property
        def target_temperature(self) -> float | None:
            data = self.futura_data
            return data.target_temp_c if data else None

    def __init__(
        self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, data: FuturaData
    ) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="climate",
            name="Climate",
            device_info=build_hub_device_info(entry, data),
            icon="mdi:hvac",
        )
        dev = data.device_info
        modes: list[HVACMode] = [HVACMode.OFF, HVACMode.FAN_ONLY]
        can_heat = dev.supports_any_heating
        can_cool = dev.supports_coolbreeze_cooling or dev.supports_coolbreeze
        if can_heat:
            modes.append(HVACMode.HEAT)
        if can_cool:
            modes.append(HVACMode.COOL)
        if can_heat and can_cool:
            modes.append(HVACMode.HEAT_COOL)
        self._attr_hvac_modes = modes

        presets = [PRESET_NONE, PRESET_BOOST]
        if dev.supports_circulation:
            presets.append(PRESET_CIRCULATION)
        presets.extend([PRESET_OVERPRESSURE, PRESET_NIGHT, PRESET_PARTY])
        self._attr_preset_modes = presets

        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TARGET_HUMIDITY
            | ClimateEntityFeature.FAN_MODE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )

    @property
    def current_humidity(self) -> float | None:
        data = self.futura_data
        return data.humi_indoor if data else None

    @property
    def target_humidity(self) -> int | None:
        data = self.futura_data
        return data.target_humidity_pct if data else None

    @property
    def fan_mode(self) -> str | None:
        data = self.futura_data
        if data is None:
            return None
        return VENTILATION_RAW_TO_OPTION.get(data.ventilation_level, "auto")

    @property
    def preset_mode(self) -> str | None:
        data = self.futura_data
        if data is None:
            return None
        if data.mode_bit(0) or data.boost_timer_s > 0:
            return PRESET_BOOST
        if (
            PRESET_CIRCULATION in self.preset_modes
            and (data.mode_bit(1) or data.circulation_timer_s > 0)
        ):
            return PRESET_CIRCULATION
        if data.mode_bit(3) or data.overpressure_timer_s > 0:
            return PRESET_OVERPRESSURE
        if data.mode_bit(6) or data.night_timer_s > 0:
            return PRESET_NIGHT
        if data.mode_bit(5) or data.party_timer_s > 0:
            return PRESET_PARTY
        return PRESET_NONE

    @property
    def hvac_mode(self) -> HVACMode | None:
        data = self.futura_data
        if data is None:
            return None
        if data.ventilation_level == VENTILATION_OFF and self.preset_mode == PRESET_NONE:
            return HVACMode.OFF
        if data.heating_enabled and data.cooling_enabled and HVACMode.HEAT_COOL in self.hvac_modes:
            return HVACMode.HEAT_COOL
        if data.heating_enabled and HVACMode.HEAT in self.hvac_modes:
            return HVACMode.HEAT
        if data.cooling_enabled and HVACMode.COOL in self.hvac_modes:
            return HVACMode.COOL
        return HVACMode.FAN_ONLY

    @property
    def hvac_action(self) -> HVACAction | None:
        data = self.futura_data
        if data is None:
            return None
        if data.ventilation_level == VENTILATION_OFF and not data.mode_bit(8):
            return HVACAction.OFF
        inv = data.coolbreeze_inverter
        if inv is not None and inv.compressor_running:
            if inv.mode == "heat":
                return HVACAction.HEATING
            if inv.mode == "cool":
                return HVACAction.COOLING
        if data.heating_power is not None and data.heating_power > 0:
            return HVACAction.HEATING
        if (
            data.cooling_enabled
            and not data.mode_bit(11)
            and data.temp_fresh is not None
            and data.temp_indoor is not None
            and data.temp_ambient is not None
            and data.temp_fresh <= min(data.temp_indoor - 1.5, data.temp_ambient - 1.0)
        ):
            return HVACAction.COOLING
        if (data.air_flow is not None and data.air_flow > 0) or data.mode_bit(8):
            return HVACAction.FAN
        return HVACAction.IDLE

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set preferred temperature (HR 10 `cfg_temp_set`, 0.1°C)."""
        if _ATTR_HVAC_MODE in kwargs and kwargs[_ATTR_HVAC_MODE] is not None:
            await self.async_set_hvac_mode(kwargs[_ATTR_HVAC_MODE])
        if ATTR_TEMPERATURE not in kwargs:
            return
        temp = max(MIN_TARGET_TEMP, min(MAX_TARGET_TEMP, float(kwargs[ATTR_TEMPERATURE])))
        raw = int(round(temp * 10.0))

        def _opt(d: FuturaData) -> None:
            d.target_temp_c = round(raw / 10.0, 1)

        await self.coordinator.async_write_register(HR_TEMP_SET, raw, optimistic=_opt)

    async def async_set_humidity(self, humidity: int) -> None:
        """Snap requested humidity to Dry (25%), Comfort (50%), or Humid (75%) on HR 11."""
        data = self.futura_data
        uses_tenths = data.target_humidity_uses_tenths if data else True
        target_pct = 25 if humidity <= 37 else (50 if humidity <= 62 else 75)
        raw = encode_humidity_setpoint(target_pct, uses_tenths=uses_tenths)

        def _opt(d: FuturaData) -> None:
            d.target_humidity_pct = target_pct

        await self.coordinator.async_write_register(HR_HUMI_SET, raw, optimistic=_opt)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Write ventilation level 0..6 to HR 0 (`func_ventilation`)."""
        raw = VENTILATION_OPTION_TO_RAW.get(fan_mode)
        if raw is None:
            raise HomeAssistantError(f"Unsupported fan mode: {fan_mode}")

        def _opt(d: FuturaData) -> None:
            d.ventilation_level = raw

        await self.coordinator.async_write_register(HR_VENTILATION, raw, optimistic=_opt)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Start or cancel timed modes via HR 1..5."""
        if preset_mode not in self.preset_modes:
            raise HomeAssistantError(f"Unsupported preset mode: {preset_mode}")
        durs = self.coordinator.preset_durations
        if preset_mode == PRESET_NONE:
            def _opt_clear(d: FuturaData) -> None:
                d.boost_timer_s = 0
                d.circulation_timer_s = 0
                d.overpressure_timer_s = 0
                d.night_timer_s = 0
                d.party_timer_s = 0
                d.mode_mask &= ~((1 << 0) | (1 << 1) | (1 << 3) | (1 << 5) | (1 << 6))

            await self.coordinator.async_write_registers(
                HR_BOOST_TM, [0, 0, 0, 0, 0], optimistic=_opt_clear
            )
            return

        mapping: dict[str, tuple[int, int, str, int]] = {
            PRESET_BOOST: (HR_BOOST_TM, durs.boost, "boost_timer_s", 0),
            PRESET_CIRCULATION: (HR_CIRCULATION_TM, durs.circulation, "circulation_timer_s", 1),
            PRESET_OVERPRESSURE: (
                HR_OVERPRESSURE_TM,
                durs.overpressure,
                "overpressure_timer_s",
                3,
            ),
            PRESET_NIGHT: (HR_NIGHT_TM, durs.night, "night_timer_s", 6),
            PRESET_PARTY: (HR_PARTY_TM, durs.party, "party_timer_s", 5),
        }
        addr, duration, field_name, bit = mapping[preset_mode]
        values = [0, 0, 0, 0, 0]
        values[addr - HR_BOOST_TM] = duration

        def _opt(d: FuturaData) -> None:
            d.boost_timer_s = 0
            d.circulation_timer_s = 0
            d.overpressure_timer_s = 0
            d.night_timer_s = 0
            d.party_timer_s = 0
            d.mode_mask &= ~((1 << 0) | (1 << 1) | (1 << 3) | (1 << 5) | (1 << 6))
            setattr(d, field_name, duration)
            d.mode_mask |= 1 << bit

        await self.coordinator.async_write_registers(HR_BOOST_TM, values, optimistic=_opt)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set HVAC mode by coordinating HR 0 (`func_ventilation`) and HR 15..16."""
        if hvac_mode not in self.hvac_modes:
            raise HomeAssistantError(f"Unsupported HVAC mode: {hvac_mode}")
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
            return

        data = self.futura_data
        if data is None or data.ventilation_level == VENTILATION_OFF:
            def _opt_on(d: FuturaData) -> None:
                d.ventilation_level = VENTILATION_AUTO

            await self.coordinator.async_write_register(
                HR_VENTILATION, VENTILATION_AUTO, optimistic=_opt_on
            )

        can_heat = HVACMode.HEAT in self.hvac_modes
        can_cool = HVACMode.COOL in self.hvac_modes
        heat_val = 1 if hvac_mode in (HVACMode.HEAT, HVACMode.HEAT_COOL) else 0
        cool_val = 1 if hvac_mode in (HVACMode.COOL, HVACMode.HEAT_COOL) else 0

        if can_heat and can_cool:
            def _opt_hc(d: FuturaData) -> None:
                d.heating_enabled = bool(heat_val)
                d.cooling_enabled = bool(cool_val)

            await self.coordinator.async_write_registers(
                HR_HEATING_ENABLE, [heat_val, cool_val], optimistic=_opt_hc
            )
        elif can_heat:
            def _opt_h(d: FuturaData) -> None:
                d.heating_enabled = bool(heat_val)

            await self.coordinator.async_write_register(
                HR_HEATING_ENABLE, heat_val, optimistic=_opt_h
            )
        elif can_cool:
            def _opt_c(d: FuturaData) -> None:
                d.cooling_enabled = bool(cool_val)

            await self.coordinator.async_write_register(
                HR_COOLING_ENABLE, cool_val, optimistic=_opt_c
            )

    async def async_turn_on(self) -> None:
        """Turn ventilation on in Automatic mode (HR 0 = 6)."""
        def _opt(d: FuturaData) -> None:
            d.ventilation_level = VENTILATION_AUTO

        await self.coordinator.async_write_register(
            HR_VENTILATION, VENTILATION_AUTO, optimistic=_opt
        )

    async def async_turn_off(self) -> None:
        """Turn ventilation off and cancel any active timed preset (HR 0..5 = 0)."""
        def _opt(d: FuturaData) -> None:
            d.ventilation_level = VENTILATION_OFF
            d.boost_timer_s = 0
            d.circulation_timer_s = 0
            d.overpressure_timer_s = 0
            d.night_timer_s = 0
            d.party_timer_s = 0
            d.mode_mask &= ~((1 << 0) | (1 << 1) | (1 << 3) | (1 << 5) | (1 << 6))

        await self.coordinator.async_write_registers(
            HR_VENTILATION, [VENTILATION_OFF, 0, 0, 0, 0, 0], optimistic=_opt
        )
