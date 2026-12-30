"""Binary sensor platform for Jablotron Futura modes, errors, warnings, CoolBreeze, and VarioBreeze.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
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
from .registers import FuturaData, list_set_bit_indices

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class _BinarySpec:
    key: str
    name: str
    value_fn: Callable[[FuturaData], bool]
    device_class: BinarySensorDeviceClass | None = None
    icon: str | None = None
    entity_category: EntityCategory | None = None
    attrs_fn: Callable[[FuturaData], dict[str, Any]] | None = None
    enabled_default: bool = True


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Jablotron Futura binary sensor entities."""
    coordinator = entry.runtime_data
    data = coordinator.data
    if data is None:
        return
    dev = data.device_info
    hub_info = build_hub_device_info(entry, data)

    hub_specs: list[_BinarySpec] = [
        # Operating modes (IR 16-17 `fut_mode`)
        _BinarySpec("mode_boost", "Boost Active", lambda d: d.mode_bit(0), icon="mdi:fan-plus"),
        _BinarySpec(
            "mode_time_program",
            "Time Program Active",
            lambda d: d.mode_bit(2),
            icon="mdi:calendar-clock",
        ),
        _BinarySpec(
            "mode_overpressure",
            "Overpressure Active",
            lambda d: d.mode_bit(3),
            icon="mdi:gauge-full",
        ),
        _BinarySpec("mode_away", "Away Active", lambda d: d.mode_bit(4), icon="mdi:airplane"),
        _BinarySpec(
            "mode_party", "Party Mode Active", lambda d: d.mode_bit(5), icon="mdi:party-popper"
        ),
        _BinarySpec(
            "mode_night", "Night Mode Active", lambda d: d.mode_bit(6), icon="mdi:weather-night"
        ),
        _BinarySpec(
            "mode_antiradon",
            "Anti-Radon Active",
            lambda d: d.mode_bit(7),
            icon="mdi:radioactive",
        ),
        _BinarySpec(
            "mode_powered_on",
            "Not in Low-Consumption Mode",
            lambda d: d.mode_bit(8),
            device_class=BinarySensorDeviceClass.POWER,
        ),
        _BinarySpec(
            "mode_filter_check",
            "Filter Check",
            lambda d: d.mode_bit(9),
            icon="mdi:air-filter",
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "mode_drying",
            "Drying",
            lambda d: d.mode_bit(10),
            icon="mdi:water-off",
        ),
        _BinarySpec(
            "mode_low_outdoor_temp",
            "Low Outdoor Temp Restriction",
            lambda d: d.mode_bit(12),
            device_class=BinarySensorDeviceClass.COLD,
        ),
        _BinarySpec(
            "mode_error_shutdown",
            "Error Shutdown",
            lambda d: d.mode_bit(13),
            device_class=BinarySensorDeviceClass.PROBLEM,
        ),
        _BinarySpec(
            "mode_starting_up",
            "Starting Up",
            lambda d: d.mode_bit(14),
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "mode_service",
            "Service Mode",
            lambda d: d.mode_bit(15),
            icon="mdi:wrench",
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "mode_waste_below_minus_3c",
            "Waste Air Below -3°C",
            lambda d: d.mode_bit(16),
            device_class=BinarySensorDeviceClass.COLD,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "mode_frost_protection",
            "Frost Protection Active",
            lambda d: d.mode_bit(17),
            device_class=BinarySensorDeviceClass.COLD,
        ),
        _BinarySpec(
            "mode_emergency_shutdown",
            "Emergency Shutdown",
            lambda d: d.mode_bit(18),
            device_class=BinarySensorDeviceClass.SAFETY,
        ),
        _BinarySpec(
            "mode_pressure_calibration",
            "Pressure Loss Calibration",
            lambda d: d.mode_bit(19),
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "mode_standby",
            "Standby",
            lambda d: d.mode_bit(20),
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        # Master Error & Warning rollups + specific fault flags
        _BinarySpec(
            "any_error",
            "Error",
            lambda d: d.error_mask != 0,
            device_class=BinarySensorDeviceClass.PROBLEM,
            attrs_fn=lambda d: {
                "errors": d.active_errors,
                "bitmask": d.error_mask,
                "bitmask_hex": f"0x{d.error_mask:08X}",
            },
        ),
        _BinarySpec(
            "any_warning",
            "Warning",
            lambda d: d.warning_mask != 0,
            device_class=BinarySensorDeviceClass.PROBLEM,
            attrs_fn=lambda d: {
                "warnings": d.active_warnings,
                "bitmask": d.warning_mask,
                "bitmask_hex": f"0x{d.warning_mask:08X}",
            },
        ),
        _BinarySpec(
            "filter_replacement_needed",
            "Filter Replacement Needed",
            lambda d: d.warning_bit(1) or d.warning_bit(2),
            device_class=BinarySensorDeviceClass.PROBLEM,
            icon="mdi:air-filter",
        ),
        # Individual Error flags (IR 18-19 `fut_error` bits 0..10; bits 11-12 on CoolBreeze)
        _BinarySpec(
            "err_ambient_sensor",
            "Ambient Air Sensor Error",
            lambda d: d.error_bit(0),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_indoor_sensor",
            "Indoor Air Sensor Error",
            lambda d: d.error_bit(1),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_fresh_sensor",
            "Fresh Air Sensor Error",
            lambda d: d.error_bit(2),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_waste_sensor",
            "Waste Air Sensor Error",
            lambda d: d.error_bit(3),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_supply_fan",
            "Supply Fan Error",
            lambda d: d.error_bit(4),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_exhaust_fan",
            "Exhaust Fan Error",
            lambda d: d.error_bit(5),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_exchanger_comm",
            "Heat Exchanger Comm Error",
            lambda d: d.error_bit(6),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_exchanger_flaps",
            "Heat Exchanger Flaps Error",
            lambda d: d.error_bit(7),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_io_board_comm",
            "IO Board Comm Error",
            lambda d: d.error_bit(8),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_supply_fan_blocked",
            "Supply Fan Blocked",
            lambda d: d.error_bit(9),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "err_exhaust_fan_blocked",
            "Exhaust Fan Blocked",
            lambda d: d.error_bit(10),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        # Individual Warning flags (IR 20-21 `fut_warning` bits 0..5, 8, 11..13; 9-10 on VarioBreeze)
        _BinarySpec(
            "warn_filter_uninitialized",
            "Filter Not Initialized",
            lambda d: d.warning_bit(0),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_filter_clogged",
            "Filter Too Clogged",
            lambda d: d.warning_bit(1),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_filter_too_old",
            "Filter Too Old",
            lambda d: d.warning_bit(2),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "rtc_battery_low",
            "RTC Battery Low",
            lambda d: d.warning_bit(3),
            device_class=BinarySensorDeviceClass.BATTERY,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_supply_fan_rpm_high",
            "Supply Fan RPM Too High",
            lambda d: d.warning_bit(4),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_exhaust_fan_rpm_high",
            "Exhaust Fan RPM Too High",
            lambda d: d.warning_bit(5),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_low_outdoor_temp",
            "Outdoor Temp Too Low Warning",
            lambda d: d.warning_bit(8),
            device_class=BinarySensorDeviceClass.COLD,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_emergency_shutdown",
            "Emergency Shutdown Warning",
            lambda d: d.warning_bit(11),
            device_class=BinarySensorDeviceClass.SAFETY,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_superbreeze_comm",
            "SuperBreeze Comm Warning",
            lambda d: d.warning_bit(12),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        _BinarySpec(
            "warn_superbreeze_general",
            "SuperBreeze General Warning",
            lambda d: d.warning_bit(13),
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        # Hardware Capability flags (IR 15 `fut_config` bits 0..7) — disabled by default
        _BinarySpec(
            "cfg_internal_heating_supported",
            "Internal Heating Supported",
            lambda d: d.device_info.supports_internal_heating,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_coolbreeze_cooling_available",
            "CoolBreeze Cooling Available",
            lambda d: d.device_info.supports_coolbreeze_cooling,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_coolbreeze_heating_available",
            "CoolBreeze Heating Available",
            lambda d: d.device_info.supports_coolbreeze_heating,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_bypass_supported",
            "Bypass Supported",
            lambda d: d.device_info.supports_bypass,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_variobreeze_supported",
            "VarioBreeze Supported",
            lambda d: d.device_info.supports_variobreeze,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_circulation_supported",
            "Internal Circulation Supported",
            lambda d: d.device_info.supports_circulation,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_coolbreeze_supported",
            "CoolBreeze Supported",
            lambda d: d.device_info.supports_coolbreeze,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "cfg_exchanger_control_supported",
            "Heat Exchanger Control Supported",
            lambda d: d.device_info.supports_exchanger_control,
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        # Digital Inputs (IR 51) — disabled by default
        _BinarySpec(
            "dig_in_user_button",
            "Digital Input User Button",
            lambda d: d.dig_input_bit(0),
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "dig_in_fact_button",
            "Digital Input Factory Button",
            lambda d: d.dig_input_bit(1),
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "dig_in_boost",
            "Digital Input Boost",
            lambda d: d.dig_input_bit(2),
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "dig_in_uin1",
            "Digital Input UIN1",
            lambda d: d.dig_input_bit(3),
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
        _BinarySpec(
            "dig_in_uin2",
            "Digital Input UIN2",
            lambda d: d.dig_input_bit(4),
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        ),
    ]

    if dev.supports_circulation:
        hub_specs.insert(
            1,
            _BinarySpec(
                "mode_circulation",
                "Circulation Active",
                lambda d: d.mode_bit(1),
                icon="mdi:autorenew",
            ),
        )
    if dev.supports_bypass:
        hub_specs.append(
            _BinarySpec(
                "mode_bypass_open",
                "Bypass Open",
                lambda d: d.mode_bit(11),
                device_class=BinarySensorDeviceClass.OPENING,
            )
        )

    entities: list[BinarySensorEntity] = [
        FuturaCallbackBinarySensor(entry, coordinator, hub_info, spec)
        for spec in hub_specs
    ]

    # CoolBreeze sub-device binary sensors
    if has_coolbreeze_device(coordinator):
        cb_info = build_coolbreeze_device_info(entry, data)
        cb_specs: tuple[_BinarySpec, ...] = (
            _BinarySpec(
                "coolbreeze_connected",
                "Connected",
                lambda d: d.connected_coolbreeze,
                device_class=BinarySensorDeviceClass.CONNECTIVITY,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
            _BinarySpec(
                "coolbreeze_comm_error",
                "Communication Error",
                lambda d: d.error_bit(11),
                device_class=BinarySensorDeviceClass.PROBLEM,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
            _BinarySpec(
                "coolbreeze_outdoor_error",
                "Outdoor Unit Error",
                lambda d: d.error_bit(12),
                device_class=BinarySensorDeviceClass.PROBLEM,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
        )
        for spec in cb_specs:
            entities.append(FuturaCallbackBinarySensor(entry, coordinator, cb_info, spec))

        # Direct UTI-INV-485(E) binary status bits (IR 0 STATUS bits 11..15)
        if coordinator.coolbreeze_client is not None:
            uti_specs: tuple[_BinarySpec, ...] = (
                _BinarySpec(
                    "coolbreeze_uti_compressor",
                    "Compressor Running",
                    lambda d: bool(
                        d.coolbreeze_inverter and d.coolbreeze_inverter.compressor_running
                    ),
                    device_class=BinarySensorDeviceClass.RUNNING,
                ),
                _BinarySpec(
                    "coolbreeze_uti_defrost",
                    "Defrost Active",
                    lambda d: bool(d.coolbreeze_inverter and d.coolbreeze_inverter.defrost),
                    device_class=BinarySensorDeviceClass.COLD,
                ),
                _BinarySpec(
                    "coolbreeze_uti_err_outdoor",
                    "Inverter Outdoor Error",
                    lambda d: bool(
                        d.coolbreeze_inverter and d.coolbreeze_inverter.err_outdoor_unit
                    ),
                    device_class=BinarySensorDeviceClass.PROBLEM,
                    entity_category=EntityCategory.DIAGNOSTIC,
                ),
                _BinarySpec(
                    "coolbreeze_uti_err_exchanger",
                    "Inverter Exchanger Sensor Error",
                    lambda d: bool(
                        d.coolbreeze_inverter and d.coolbreeze_inverter.err_exchanger_sensor
                    ),
                    device_class=BinarySensorDeviceClass.PROBLEM,
                    entity_category=EntityCategory.DIAGNOSTIC,
                ),
                _BinarySpec(
                    "coolbreeze_uti_err_comm",
                    "Inverter Comm Error",
                    lambda d: bool(d.coolbreeze_inverter and d.coolbreeze_inverter.err_comm),
                    device_class=BinarySensorDeviceClass.PROBLEM,
                    entity_category=EntityCategory.DIAGNOSTIC,
                ),
            )
            for spec in uti_specs:
                entities.append(
                    CoolBreezeInverterBinarySensor(entry, coordinator, cb_info, spec)
                )

    # VarioBreeze sub-device binary sensors
    if has_variobreeze_device(coordinator):
        vzv_info = build_variobreeze_device_info(entry)
        vzv_specs: tuple[_BinarySpec, ...] = (
            _BinarySpec(
                "vzv_zone_boost",
                "Zone Boost Active",
                lambda d: d.mode_bit(21),
                device_class=BinarySensorDeviceClass.RUNNING,
                icon="mdi:fan-plus",
            ),
            _BinarySpec(
                "vzv_zone_pressure_cal",
                "Zone Pressure Calibration",
                lambda d: d.mode_bit(22),
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
            _BinarySpec(
                "vzv_supply_config_warning",
                "Supply Zone Config Warning",
                lambda d: d.warning_bit(9),
                device_class=BinarySensorDeviceClass.PROBLEM,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
            _BinarySpec(
                "vzv_exhaust_config_warning",
                "Exhaust Zone Config Warning",
                lambda d: d.warning_bit(10),
                device_class=BinarySensorDeviceClass.PROBLEM,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
            _BinarySpec(
                "vzv_identifying",
                "Zone Identification Active",
                lambda d: d.vzv_identify_mask != 0,
                entity_category=EntityCategory.DIAGNOSTIC,
                attrs_fn=lambda d: {
                    "supply_zones": list_set_bit_indices(d.vzv_identify_mask & 0xFF, 8),
                    "exhaust_zones": list_set_bit_indices((d.vzv_identify_mask >> 8) & 0xFF, 8),
                },
            ),
        )
        for spec in vzv_specs:
            entities.append(FuturaCallbackBinarySensor(entry, coordinator, vzv_info, spec))

    async_add_entities(entities)


class FuturaCallbackBinarySensor(FuturaEntity, BinarySensorEntity):
    """Generic callback-backed binary sensor bound to FuturaData."""

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        spec: _BinarySpec,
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
            enabled_default=spec.enabled_default,
        )
        if spec.device_class is not None:
            self._attr_device_class = spec.device_class

    @property
    def is_on(self) -> bool | None:
        data = self.futura_data
        return self._spec.value_fn(data) if data is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.futura_data
        if data is None or self._spec.attrs_fn is None:
            return {}
        return self._spec.attrs_fn(data)


class CoolBreezeInverterBinarySensor(FuturaCallbackBinarySensor):
    """UTI-INV-485(E) binary sensor unavailable when direct inverter link is down."""

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.futura_data is not None
            and self.futura_data.coolbreeze_inverter is not None
        )
