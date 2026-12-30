"""Button platform for quick Jablotron Futura timed mode triggers and resets.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import FuturaEntity, build_hub_device_info

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class _TimedButtonSpec:
    key: str
    name: str
    mode_key: str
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
        _TimedButtonSpec("start_boost", "Start Boost", "boost", "mdi:fan-plus"),
        _TimedButtonSpec(
            "start_overpressure", "Start Overpressure", "overpressure", "mdi:gauge-full"
        ),
        _TimedButtonSpec("start_night", "Start Night Mode", "night", "mdi:weather-night"),
        _TimedButtonSpec("start_party", "Start Party Mode", "party", "mdi:party-popper"),
    ]
    if data.device_info.supports_circulation:
        specs.insert(
            1,
            _TimedButtonSpec(
                "start_circulation", "Start Circulation", "circulation", "mdi:autorenew"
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
        await self.coordinator.async_start_timed_mode(self._spec.mode_key, exclusive=True)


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
        await self.coordinator.async_cancel_timed_modes()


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
