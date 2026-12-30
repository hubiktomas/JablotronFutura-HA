"""Switch platform for Jablotron Futura, CoolBreeze, and VarioBreeze.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import (
    FuturaEntity,
    build_coolbreeze_device_info,
    build_hub_device_info,
    build_variobreeze_device_info,
    has_coolbreeze_device,
    has_variobreeze_device,
)
from .registers import (
    HR_ANTIRADON,
    HR_BYPASS_ENABLE,
    HR_COMFORT_ENABLE,
    HR_COOLING_ENABLE,
    HR_HEATING_ENABLE,
    HR_TIME_PROG,
    HR_VZV_KITCHENHOOD_NO,
    FuturaData,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class _SwitchSpec:
    key: str
    name: str
    register: int
    getter: Callable[[FuturaData], bool | None]
    setter: Callable[[FuturaData, bool], None]
    icon: str
    entity_category: EntityCategory | None = None
    available_fn: Callable[[FuturaData], bool] | None = None


def _set_attr(attr: str) -> Callable[[FuturaData, bool], None]:
    def _mutate(d: FuturaData, val: bool) -> None:
        setattr(d, attr, val)

    return _mutate


HUB_SWITCHES: tuple[_SwitchSpec, ...] = (
    _SwitchSpec(
        key="time_program",
        name="Time Program",
        register=HR_TIME_PROG,
        getter=lambda d: d.time_program_enabled,
        setter=_set_attr("time_program_enabled"),
        icon="mdi:calendar-clock",
    ),
    _SwitchSpec(
        key="antiradon",
        name="Anti-Radon Protection",
        register=HR_ANTIRADON,
        getter=lambda d: d.antiradon_enabled,
        setter=_set_attr("antiradon_enabled"),
        icon="mdi:radioactive",
    ),
    _SwitchSpec(
        key="comfort_control",
        name="Comfort Temperature Control",
        register=HR_COMFORT_ENABLE,
        getter=lambda d: d.comfort_enabled,
        setter=_set_attr("comfort_enabled"),
        icon="mdi:home-thermometer",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Jablotron Futura switch entities."""
    coordinator = entry.runtime_data
    data = coordinator.data
    if data is None:
        return
    dev = data.device_info
    hub_info = build_hub_device_info(entry, data)

    entities: list[SwitchEntity] = [
        FuturaHoldingSwitch(entry, coordinator, hub_info, spec) for spec in HUB_SWITCHES
    ]

    if dev.supports_bypass:
        entities.append(
            FuturaHoldingSwitch(
                entry,
                coordinator,
                hub_info,
                _SwitchSpec(
                    key="bypass_enable",
                    name="Bypass",
                    register=HR_BYPASS_ENABLE,
                    getter=lambda d: d.bypass_enabled,
                    setter=_set_attr("bypass_enabled"),
                    icon="mdi:valve",
                ),
            )
        )

    if dev.supports_any_heating:
        entities.append(
            FuturaHoldingSwitch(
                entry,
                coordinator,
                hub_info,
                _SwitchSpec(
                    key="heating_enable",
                    name="Heating",
                    register=HR_HEATING_ENABLE,
                    getter=lambda d: d.heating_enabled,
                    setter=_set_attr("heating_enabled"),
                    icon="mdi:fire",
                ),
            )
        )

    if has_coolbreeze_device(coordinator):
        cb_info = build_coolbreeze_device_info(entry, data)
        entities.append(
            FuturaHoldingSwitch(
                entry,
                coordinator,
                cb_info,
                _SwitchSpec(
                    key="cooling_enable",
                    name="Cooling",
                    register=HR_COOLING_ENABLE,
                    getter=lambda d: d.cooling_enabled,
                    setter=_set_attr("cooling_enabled"),
                    icon="mdi:snowflake",
                ),
            )
        )

    if has_variobreeze_device(coordinator):
        vzv_info = build_variobreeze_device_info(entry)
        if data.vzv_available:
            entities.append(
                FuturaHoldingSwitch(
                    entry,
                    coordinator,
                    vzv_info,
                    _SwitchSpec(
                        key="vzv_kitchenhood_normally_open",
                        name="Kitchen Hood Normally Open",
                        register=HR_VZV_KITCHENHOOD_NO,
                        getter=lambda d: d.vzv_kitchenhood_normally_open,
                        setter=_set_attr("vzv_kitchenhood_normally_open"),
                        icon="mdi:stove",
                        entity_category=EntityCategory.CONFIG,
                        available_fn=lambda d: (
                            d.vzv_available and d.vzv_kitchenhood_normally_open is not None
                        ),
                    ),
                )
            )
        for slot in range(1, coordinator.external_buttons_count + 1):
            entities.append(ExternalVirtualButtonSwitch(entry, coordinator, vzv_info, slot))

    async_add_entities(entities)


class FuturaHoldingSwitch(FuturaEntity, SwitchEntity):
    """Switch bound to a 0/1 Jablotron Futura holding register."""

    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        spec: _SwitchSpec,
    ) -> None:
        self._spec = spec
        super().__init__(
            entry,
            coordinator,
            unique_suffix=spec.key,
            name=spec.name,
            device_info=device_info,
            icon=spec.icon,
            entity_category=spec.entity_category,
        )

    @property
    def available(self) -> bool:
        data = self.futura_data
        if not super().available or data is None:
            return False
        if self._spec.available_fn is not None:
            return self._spec.available_fn(data)
        return True

    @property
    def is_on(self) -> bool | None:
        data = self.futura_data
        return self._spec.getter(data) if data else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write_register(
            self._spec.register,
            1,
            optimistic=lambda d: self._spec.setter(d, True),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write_register(
            self._spec.register,
            0,
            optimistic=lambda d: self._spec.setter(d, False),
        )


class ExternalVirtualButtonSwitch(FuturaEntity, SwitchEntity):
    """Switch activating an External Virtual Button slot (HR 400..473) via FC 16."""

    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        slot: int,
    ) -> None:
        self._slot = slot
        super().__init__(
            entry,
            coordinator,
            unique_suffix=f"ext_btn_{slot}_active",
            name=f"External Button {slot}",
            device_info=device_info,
            icon="mdi:radiobox-marked",
        )

    @property
    def is_on(self) -> bool | None:
        data = self.futura_data
        if data is None or self._slot not in data.external_buttons:
            return None
        btn = data.external_buttons[self._slot]
        return btn.active or btn.timer_s > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.futura_data
        if data is None or self._slot not in data.external_buttons:
            return {}
        btn = data.external_buttons[self._slot]
        return {
            "slot": self._slot,
            "present": btn.present,
            "mode": "kitchen_hood" if btn.mode == 1 else "boost",
            "timer_s": btn.timer_s,
            "hold_active": btn.active,
        }

    async def _async_set_active(self, active: bool) -> None:
        """Hold zone boost active (`HR 403 = 1`) or stop both hold & countdown (`0`).

        On Futura firmware, `ext_btn_active` (HR 403) and `ext_btn_tm` (HR 402) are
        separate trigger modes: holding `HR 403 = 1` automatically zeros `HR 402`.
        Writing `timer_s=0` avoids a transient UI blink on the Duration entity.
        """
        data = self.futura_data
        btn = data.external_buttons.get(self._slot) if data else None
        mode = btn.mode if btn else 0
        await self.coordinator.async_write_external_button(
            self._slot,
            present=True,
            mode=mode,
            timer_s=0,
            active=active,
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set_active(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set_active(False)
