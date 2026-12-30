"""Fan platform for Jablotron Futura ventilation speed & preset control.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

import math
from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import VENTILATION_AUTO, VENTILATION_OFF
from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import FuturaEntity, build_hub_device_info
from .registers import HR_VENTILATION, FuturaData

PARALLEL_UPDATES = 0

FAN_PRESET_AUTO = "auto"
FAN_PRESET_BOOST = "boost"
FAN_PRESET_CIRCULATION = "circulation"
FAN_PRESET_OVERPRESSURE = "overpressure"
FAN_PRESET_NIGHT = "night"
FAN_PRESET_PARTY = "party"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Jablotron Futura fan entity."""
    coordinator = entry.runtime_data
    if coordinator.data is None:
        return
    async_add_entities([FuturaFan(entry, coordinator, coordinator.data)])


class FuturaFan(FuturaEntity, FanEntity):
    """Ventilation fan entity mapping levels 1..5 (20..100%) and Auto/timed presets."""

    _attr_speed_count = 5
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    _attr_translation_key = "futura_fan"

    def __init__(
        self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, data: FuturaData
    ) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="fan",
            name="Ventilation",
            device_info=build_hub_device_info(entry, data),
            icon="mdi:fan",
        )
        presets = [FAN_PRESET_AUTO, FAN_PRESET_BOOST]
        if data.device_info.supports_circulation:
            presets.append(FAN_PRESET_CIRCULATION)
        presets.extend([FAN_PRESET_OVERPRESSURE, FAN_PRESET_NIGHT, FAN_PRESET_PARTY])
        self._attr_preset_modes = presets

    @property
    def is_on(self) -> bool | None:
        data = self.futura_data
        if data is None:
            return None
        return (
            data.ventilation_level > VENTILATION_OFF
            or data.boost_timer_s > 0
            or data.circulation_timer_s > 0
            or data.overpressure_timer_s > 0
            or data.night_timer_s > 0
            or data.party_timer_s > 0
        )

    @property
    def percentage(self) -> int | None:
        data = self.futura_data
        if data is None:
            return None
        level = data.ventilation_level
        if level == VENTILATION_OFF:
            return 0
        if 1 <= level <= 5:
            return level * 20
        # Automatic mode (6) and unknown levels have no fixed manual speed percentage
        # (actual supply fan PWM is exposed via the dedicated Supply Fan PWM sensor).
        return None

    @property
    def preset_mode(self) -> str | None:
        data = self.futura_data
        if data is None:
            return None
        if data.mode_bit(0) or data.boost_timer_s > 0:
            return FAN_PRESET_BOOST
        if (
            FAN_PRESET_CIRCULATION in (self._attr_preset_modes or ())
            and (data.mode_bit(1) or data.circulation_timer_s > 0)
        ):
            return FAN_PRESET_CIRCULATION
        if data.mode_bit(3) or data.overpressure_timer_s > 0:
            return FAN_PRESET_OVERPRESSURE
        if data.mode_bit(6) or data.night_timer_s > 0:
            return FAN_PRESET_NIGHT
        if data.mode_bit(5) or data.party_timer_s > 0:
            return FAN_PRESET_PARTY
        if data.ventilation_level == VENTILATION_AUTO:
            return FAN_PRESET_AUTO
        return None

    async def async_set_percentage(self, percentage: int) -> None:
        """Set manual ventilation speed level (0=Off, 20..100% -> levels 1..5)."""
        if percentage <= 0:
            await self.async_turn_off()
            return
        level = max(1, min(5, math.ceil(percentage / 20)))

        def _opt(d: FuturaData) -> None:
            d.ventilation_level = level

        await self.coordinator.async_write_register(HR_VENTILATION, level, optimistic=_opt)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Select Auto mode or start a timed ventilation preset via the shared helper."""
        if preset_mode not in (self._attr_preset_modes or ()):
            raise HomeAssistantError(f"Unsupported fan preset mode: {preset_mode}")
        if preset_mode == FAN_PRESET_AUTO:
            def _opt_auto(d: FuturaData) -> None:
                d.ventilation_level = VENTILATION_AUTO
                d.boost_timer_s = 0
                d.circulation_timer_s = 0
                d.overpressure_timer_s = 0
                d.night_timer_s = 0
                d.party_timer_s = 0
                d.mode_mask &= ~((1 << 0) | (1 << 1) | (1 << 3) | (1 << 5) | (1 << 6))

            await self.coordinator.async_write_registers(
                HR_VENTILATION, [VENTILATION_AUTO, 0, 0, 0, 0, 0], optimistic=_opt_auto
            )
            return

        await self.coordinator.async_start_timed_mode(preset_mode, exclusive=True)

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn ventilation on using requested preset, percentage, or Automatic mode."""
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
            return
        if percentage is not None:
            await self.async_set_percentage(percentage)
            return
        await self.async_set_preset_mode(FAN_PRESET_AUTO)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn ventilation off and cancel any active timed preset (HR 0..5 = 0)."""
        await self.coordinator.async_turn_off_ventilation()
