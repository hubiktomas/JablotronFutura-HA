"""Button platform for quick Jablotron Futura timed mode triggers and resets.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import FuturaEntity, build_hub_device_info
from .registers import (
    HR_BOOST_TM,
    HR_CIRCULATION_TM,
    HR_NIGHT_TM,
    HR_OVERPRESSURE_TM,
    HR_PARTY_TM,
    FuturaData,
)


@dataclass(frozen=True)
class _TimedButtonSpec:
    key: str
    name: str
    register: int
    duration_getter: Callable[[FuturaCoordinator], int]
    field_name: str
    mode_bit: int
    icon: str


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Jablotron Futura button entities."""
    coordinator = entry.runtime_data
    data = coordinator.data
    if data is None:
        return
    hub_info = build_hub_device_info(entry, data)

    specs: list[_TimedButtonSpec] = [
        _TimedButtonSpec(
            key="start_boost",
            name="Start Boost",
            register=HR_BOOST_TM,
            duration_getter=lambda c: c.preset_durations.boost,
            field_name="boost_timer_s",
            mode_bit=0,
            icon="mdi:fan-plus",
        ),
        _TimedButtonSpec(
            key="start_overpressure",
            name="Start Overpressure",
            register=HR_OVERPRESSURE_TM,
            duration_getter=lambda c: c.preset_durations.overpressure,
            field_name="overpressure_timer_s",
            mode_bit=3,
            icon="mdi:gauge-full",
        ),
        _TimedButtonSpec(
            key="start_night",
            name="Start Night Mode",
            register=HR_NIGHT_TM,
            duration_getter=lambda c: c.preset_durations.night,
            field_name="night_timer_s",
            mode_bit=6,
            icon="mdi:weather-night",
        ),
        _TimedButtonSpec(
            key="start_party",
            name="Start Party Mode",
            register=HR_PARTY_TM,
            duration_getter=lambda c: c.preset_durations.party,
            field_name="party_timer_s",
            mode_bit=5,
            icon="mdi:party-popper",
        ),
    ]
    if data.device_info.supports_circulation:
        specs.insert(
            1,
            _TimedButtonSpec(
                key="start_circulation",
                name="Start Circulation",
                register=HR_CIRCULATION_TM,
                duration_getter=lambda c: c.preset_durations.circulation,
                field_name="circulation_timer_s",
                mode_bit=1,
                icon="mdi:autorenew",
            ),
        )

    entities: list[ButtonEntity] = [
        FuturaTimedModeButton(entry, coordinator, hub_info, spec) for spec in specs
    ]
    entities.extend(
        [
            FuturaCancelTimedModesButton(entry, coordinator, hub_info),
            FuturaCancelAwayButton(entry, coordinator, hub_info),
        ]
    )
    async_add_entities(entities)


class FuturaTimedModeButton(FuturaEntity, ButtonEntity):
    """Button triggering a timed Futura mode with its configured default duration."""

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        spec: _TimedButtonSpec,
    ) -> None:
        self._spec = spec
        super().__init__(
            entry,
            coordinator,
            unique_suffix=spec.key,
            name=spec.name,
            device_info=device_info,
            icon=spec.icon,
        )

    async def async_press(self) -> None:
        duration = self._spec.duration_getter(self.coordinator)

        def _opt(d: FuturaData) -> None:
            setattr(d, self._spec.field_name, duration)
            d.mode_mask |= 1 << self._spec.mode_bit

        await self.coordinator.async_write_register(
            self._spec.register, duration, optimistic=_opt
        )


class FuturaCancelTimedModesButton(FuturaEntity, ButtonEntity):
    """Button cancelling all active timed modes (HR 1..5 = 0 via atomic FC 16)."""

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="cancel_timed_modes",
            name="Cancel Timed Modes",
            device_info=device_info,
            icon="mdi:stop-circle-outline",
        )

    async def async_press(self) -> None:
        def _opt(d: FuturaData) -> None:
            d.boost_timer_s = 0
            d.circulation_timer_s = 0
            d.overpressure_timer_s = 0
            d.night_timer_s = 0
            d.party_timer_s = 0
            d.mode_mask &= ~((1 << 0) | (1 << 1) | (1 << 3) | (1 << 5) | (1 << 6))

        await self.coordinator.async_write_registers(
            HR_BOOST_TM, [0, 0, 0, 0, 0], optimistic=_opt
        )


class FuturaCancelAwayButton(FuturaEntity, ButtonEntity):
    """Button clearing Away/Vacation schedule (HR 6..9 = 0 via atomic FC 16)."""

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="cancel_away",
            name="Cancel Away Mode",
            device_info=device_info,
            icon="mdi:airplane-off",
        )

    async def async_press(self) -> None:
        await self.coordinator.async_write_away(0, 0)
