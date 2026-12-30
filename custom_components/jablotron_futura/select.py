"""Select platform for Jablotron Futura, VarioBreeze, and optional CoolBreeze inverter.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    EXT_BTN_MODE_OPTION_TO_RAW,
    EXT_BTN_MODE_RAW_TO_OPTION,
    HUMIDITY_OPTION_TO_PCT,
    HUMIDITY_PCT_TO_OPTION,
    UTI_MODE_OPTION_TO_RAW,
    UTI_MODE_RAW_TO_OPTION,
    VENTILATION_OPTION_TO_RAW,
    VENTILATION_RAW_TO_OPTION,
    VZV_PRIORITY_OPTION_TO_RAW,
    VZV_PRIORITY_RAW_TO_OPTION,
)
from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import (
    FuturaEntity,
    build_coolbreeze_device_info,
    build_hub_device_info,
    build_variobreeze_device_info,
    has_variobreeze_device,
)
from .registers import (
    HR_EXT_BTN_BASE,
    HR_EXT_BTN_STRIDE,
    HR_HUMI_SET,
    HR_VENTILATION,
    HR_VZV_CB_PRIORITY,
    UTI_HR_MODE,
    FuturaData,
    encode_humidity_setpoint,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Jablotron Futura select entities."""
    coordinator = entry.runtime_data
    data = coordinator.data
    if data is None:
        return
    hub_info = build_hub_device_info(entry, data)

    entities: list[SelectEntity] = [
        FuturaVentilationModeSelect(entry, coordinator, hub_info),
        FuturaHumidityPreferenceSelect(entry, coordinator, hub_info),
    ]

    if has_variobreeze_device(coordinator):
        vzv_info = build_variobreeze_device_info(entry)
        if data.vzv_available:
            entities.append(VarioBreezePrioritySelect(entry, coordinator, vzv_info))
        for slot in range(1, coordinator.external_buttons_count + 1):
            entities.append(ExternalButtonModeSelect(entry, coordinator, vzv_info, slot))

    if coordinator.coolbreeze_client is not None and coordinator.coolbreeze_allow_control:
        cb_info = build_coolbreeze_device_info(entry, data)
        entities.append(CoolBreezeInverterModeSelect(entry, coordinator, cb_info))

    async_add_entities(entities)


class FuturaVentilationModeSelect(FuturaEntity, SelectEntity):
    """Select entity for HR 0 `func_ventilation` (Off / Level 1..5 / Auto)."""

    _attr_options = list(VENTILATION_OPTION_TO_RAW.keys())
    _attr_translation_key = "ventilation_mode"

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="ventilation_mode",
            name="Ventilation Mode",
            device_info=device_info,
            icon="mdi:fan-auto",
        )

    @property
    def current_option(self) -> str | None:
        data = self.futura_data
        return VENTILATION_RAW_TO_OPTION.get(data.ventilation_level) if data else None

    async def async_select_option(self, option: str) -> None:
        if option not in VENTILATION_OPTION_TO_RAW:
            raise HomeAssistantError(f"Invalid ventilation mode: {option}")
        raw = VENTILATION_OPTION_TO_RAW[option]

        def _opt(d: FuturaData) -> None:
            d.ventilation_level = raw

        await self.coordinator.async_write_register(HR_VENTILATION, raw, optimistic=_opt)


class FuturaHumidityPreferenceSelect(FuturaEntity, SelectEntity):
    """Select entity for HR 11 `cfg_humi_set` (Dry 25% / Comfort 50% / Humid 75%)."""

    _attr_options = list(HUMIDITY_OPTION_TO_PCT.keys())
    _attr_translation_key = "humidity_preference"

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="humidity_preference",
            name="Humidity Preference",
            device_info=device_info,
            icon="mdi:water-percent",
        )

    @property
    def current_option(self) -> str | None:
        data = self.futura_data
        if data is None:
            return None
        pct = data.target_humidity_pct
        if pct in HUMIDITY_PCT_TO_OPTION:
            return HUMIDITY_PCT_TO_OPTION[pct]
        if pct <= 37:
            return "dry"
        if pct <= 62:
            return "comfort"
        return "humid"

    async def async_select_option(self, option: str) -> None:
        if option not in HUMIDITY_OPTION_TO_PCT:
            raise HomeAssistantError(f"Invalid humidity preference: {option}")
        pct = HUMIDITY_OPTION_TO_PCT[option]
        data = self.futura_data
        uses_tenths = data.target_humidity_uses_tenths if data else True
        raw = encode_humidity_setpoint(pct, uses_tenths=uses_tenths)

        def _opt(d: FuturaData) -> None:
            d.target_humidity_pct = pct

        await self.coordinator.async_write_register(HR_HUMI_SET, raw, optimistic=_opt)


class VarioBreezePrioritySelect(FuturaEntity, SelectEntity):
    """Select entity for HR 20 `vzv_cb_priority_control` (Temperature vs CO2 priority)."""

    _attr_options = list(VZV_PRIORITY_OPTION_TO_RAW.keys())
    _attr_translation_key = "vzv_cb_priority"

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="vzv_cb_priority",
            name="CoolBreeze Auto Priority",
            device_info=device_info,
            icon="mdi:tune-variant",
            entity_category=EntityCategory.CONFIG,
        )

    @property
    def available(self) -> bool:
        data = self.futura_data
        return (
            super().available
            and data is not None
            and data.vzv_available
            and data.vzv_cb_priority_control is not None
        )

    @property
    def current_option(self) -> str | None:
        data = self.futura_data
        if data is None or data.vzv_cb_priority_control is None:
            return None
        return VZV_PRIORITY_RAW_TO_OPTION.get(data.vzv_cb_priority_control)

    async def async_select_option(self, option: str) -> None:
        if option not in VZV_PRIORITY_OPTION_TO_RAW:
            raise HomeAssistantError(f"Invalid VarioBreeze priority option: {option}")
        raw = VZV_PRIORITY_OPTION_TO_RAW[option]

        def _opt(d: FuturaData) -> None:
            d.vzv_cb_priority_control = raw

        await self.coordinator.async_write_register(HR_VZV_CB_PRIORITY, raw, optimistic=_opt)


class ExternalButtonModeSelect(FuturaEntity, SelectEntity):
    """Select entity for External Virtual Button slot mode (Boost vs Kitchen Hood)."""

    _attr_options = list(EXT_BTN_MODE_OPTION_TO_RAW.keys())
    _attr_translation_key = "ext_btn_mode"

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
            unique_suffix=f"ext_btn_{slot}_mode",
            name=f"External Button {slot} Mode",
            device_info=device_info,
            icon="mdi:gesture-tap-button",
            entity_category=EntityCategory.CONFIG,
        )

    @property
    def current_option(self) -> str | None:
        data = self.futura_data
        if data is None or self._slot not in data.external_buttons:
            return None
        return EXT_BTN_MODE_RAW_TO_OPTION.get(data.external_buttons[self._slot].mode)

    async def async_select_option(self, option: str) -> None:
        if option not in EXT_BTN_MODE_OPTION_TO_RAW:
            raise HomeAssistantError(f"Invalid external button mode: {option}")
        raw = EXT_BTN_MODE_OPTION_TO_RAW[option]
        addr = HR_EXT_BTN_BASE + (self._slot - 1) * HR_EXT_BTN_STRIDE + 1

        def _opt(d: FuturaData) -> None:
            if self._slot in d.external_buttons:
                d.external_buttons[self._slot].mode = raw

        await self.coordinator.async_write_register(addr, raw, optimistic=_opt)


class CoolBreezeInverterModeSelect(FuturaEntity, SelectEntity):
    """Optional direct UTI-INV-485(E) control select for HR 0 MODE (Stop/Cool/Heat)."""

    _attr_options = list(UTI_MODE_OPTION_TO_RAW.keys())
    _attr_translation_key = "coolbreeze_direct_mode"

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="coolbreeze_direct_mode",
            name="Inverter Direct Mode",
            device_info=device_info,
            icon="mdi:heat-pump",
        )

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.futura_data is not None
            and self.futura_data.coolbreeze_inverter is not None
        )

    @property
    def current_option(self) -> str | None:
        data = self.futura_data
        if data is None or data.coolbreeze_inverter is None:
            return None
        inv = data.coolbreeze_inverter
        raw = inv.demanded_mode_raw if inv.demanded_mode_raw is not None else inv.mode_raw
        return UTI_MODE_RAW_TO_OPTION.get(raw)

    async def async_select_option(self, option: str) -> None:
        if option not in UTI_MODE_OPTION_TO_RAW:
            raise HomeAssistantError(f"Invalid CoolBreeze inverter mode: {option}")
        raw = UTI_MODE_OPTION_TO_RAW[option]

        def _opt(d: FuturaData) -> None:
            if d.coolbreeze_inverter is not None:
                d.coolbreeze_inverter.demanded_mode_raw = raw
                d.coolbreeze_inverter.demanded_mode = option

        await self.coordinator.async_write_coolbreeze_register(
            UTI_HR_MODE, raw, optimistic=_opt
        )
