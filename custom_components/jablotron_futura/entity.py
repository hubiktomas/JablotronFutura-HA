"""Base entity and DeviceInfo helpers for Jablotron Futura.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import COOLBREEZE_INVERTER_MANUFACTURER, DOMAIN, MANUFACTURER
from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .registers import FuturaData

_SUPPORTS_VIA_DEVICE_ID = (
    "via_device_id" in getattr(DeviceInfo, "__dataclass_fields__", {})
    or "via_device_id" in getattr(DeviceInfo, "__annotations__", {})
)


def entry_stable_id(entry: FuturaConfigEntry) -> str:
    """Return hardware-stable identifier (MAC or serial unique_id) with entry_id fallback."""
    return entry.unique_id or entry.entry_id


def _parent_device_kwargs(entry: FuturaConfigEntry) -> dict[str, Any]:
    """Return modern `via_device_id` (HA 2026.8+) or legacy `via_device` link kwargs."""
    coord = getattr(entry, "runtime_data", None)
    hub_device_id = getattr(coord, "hub_device_id", None) if coord is not None else None
    if _SUPPORTS_VIA_DEVICE_ID:
        return {"via_device_id": hub_device_id} if hub_device_id else {}
    return {"via_device": (DOMAIN, entry_stable_id(entry))}


def build_hub_device_info(entry: FuturaConfigEntry, data: FuturaData) -> DeviceInfo:
    """Build DeviceInfo for the main Jablotron Futura L/M MVHR hub."""
    stable_id = entry_stable_id(entry)
    dev = data.device_info
    kwargs: dict[str, Any] = {
        "identifiers": {(DOMAIN, stable_id)},
        "name": entry.title or f"Jablotron {dev.model_name}",
        "manufacturer": MANUFACTURER,
        "model": dev.model_name,
        "sw_version": dev.fw_revision,
        "hw_version": dev.hw_revision,
        "serial_number": str(dev.serial_number) if dev.serial_number else None,
    }
    if dev.mac_address:
        kwargs["connections"] = {(CONNECTION_NETWORK_MAC, dev.mac_address)}
    return DeviceInfo(**kwargs)


def build_coolbreeze_device_info(
    entry: FuturaConfigEntry, data: FuturaData
) -> DeviceInfo:
    """Build DeviceInfo for the CoolBreeze heat pump module sub-device."""
    stable_id = entry_stable_id(entry)
    inv = data.coolbreeze_inverter
    model = "CoolBreeze"
    manufacturer = MANUFACTURER
    sw_version: str | None = None
    if inv is not None:
        model = (
            f"CoolBreeze ({inv.outdoor_unit_model})"
            if inv.outdoor_unit_model
            else "CoolBreeze (UTI-INV-485)"
        )
        manufacturer = f"{MANUFACTURER} / {COOLBREEZE_INVERTER_MANUFACTURER}"
        sw_version = inv.firmware_version
    return DeviceInfo(
        identifiers={(DOMAIN, f"{stable_id}:coolbreeze")},
        name="CoolBreeze",
        manufacturer=manufacturer,
        model=model,
        sw_version=sw_version,
        **_parent_device_kwargs(entry),
    )


def build_variobreeze_device_info(entry: FuturaConfigEntry) -> DeviceInfo:
    """Build DeviceInfo for the VarioBreeze zone ventilation sub-device."""
    stable_id = entry_stable_id(entry)
    return DeviceInfo(
        identifiers={(DOMAIN, f"{stable_id}:variobreeze")},
        name="VarioBreeze",
        manufacturer=MANUFACTURER,
        model="VarioBreeze Zone Ventilation",
        **_parent_device_kwargs(entry),
    )


def build_peripheral_device_info(
    entry: FuturaConfigEntry, kind: str, slot: int, modbus_address: int | None = None
) -> DeviceInfo:
    """Build DeviceInfo for a connected ALFA [1-8], Wall UI [1-3], or CO2 Sensor [1-8]."""
    stable_id = entry_stable_id(entry)
    if kind == "alfa":
        name = f"ALFA Controller {slot}"
        model = "Jablotron ALFA"
    elif kind == "ui":
        name = f"Wall Controller {slot}"
        model = "Jablotron Wall UI"
    else:
        name = f"CO2 Sensor {slot}"
        model = "Jablotron CO2 Sensor"

    if modbus_address:
        model = f"{model} (Bus #{modbus_address})"

    return DeviceInfo(
        identifiers={(DOMAIN, f"{stable_id}:{kind}_{slot}")},
        name=name,
        manufacturer=MANUFACTURER,
        model=model,
        **_parent_device_kwargs(entry),
    )


def has_coolbreeze_device(coordinator: FuturaCoordinator) -> bool:
    """Return True if CoolBreeze entities/device should be created."""
    data = coordinator.data
    if data is None:
        return False
    return (
        data.device_info.supports_coolbreeze
        or data.device_info.supports_coolbreeze_cooling
        or data.device_info.supports_coolbreeze_heating
        or data.connected_coolbreeze
        or coordinator.coolbreeze_client is not None
    )


def has_variobreeze_device(coordinator: FuturaCoordinator) -> bool:
    """Return True if VarioBreeze entities/device should be created."""
    data = coordinator.data
    if data is None:
        return False
    return (
        data.device_info.supports_variobreeze
        or data.vzv_available
        or data.connected_valve_supply_mask != 0
        or data.connected_valve_exhaust_mask != 0
        or data.connected_button_mask != 0
        or coordinator.external_buttons_count > 0
        or coordinator.external_sensors_count > 0
    )


class FuturaEntity(CoordinatorEntity[FuturaCoordinator]):
    """Base CoordinatorEntity for all Jablotron Futura platforms."""

    _attr_has_entity_name = True

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        *,
        unique_suffix: str,
        name: str,
        device_info: DeviceInfo,
        icon: str | None = None,
        entity_category: EntityCategory | None = None,
        enabled_default: bool = True,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry_stable_id(entry)}_{unique_suffix}"
        self._attr_name = name
        self._attr_device_info = device_info
        if icon:
            self._attr_icon = icon
        if entity_category is not None:
            self._attr_entity_category = entity_category
        if not enabled_default:
            self._attr_entity_registry_enabled_default = False

    @property
    def futura_data(self) -> FuturaData | None:
        """Typed shortcut to the latest coordinator snapshot."""
        return self.coordinator.data
