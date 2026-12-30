"""Sensor platform for Jablotron Futura, CoolBreeze (incl. UTI-INV-485), VarioBreeze, and ALFA/UI/CO2.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

try:
    from homeassistant.const import UnitOfRatio

    _UNIT_PPM: str = UnitOfRatio.PARTS_PER_MILLION
except ImportError:
    from homeassistant.const import CONCENTRATION_PARTS_PER_MILLION

    _UNIT_PPM = CONCENTRATION_PARTS_PER_MILLION

from .coordinator import FuturaConfigEntry, FuturaCoordinator
from .entity import (
    FuturaEntity,
    build_coolbreeze_device_info,
    build_hub_device_info,
    build_peripheral_device_info,
    build_variobreeze_device_info,
    has_variobreeze_device,
)
from .registers import (
    FuturaData,
    count_set_bits,
    list_set_bit_indices,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class _SensorSpec:
    key: str
    name: str
    value_fn: Callable[[FuturaData], Any]
    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None
    icon: str | None = None
    entity_category: EntityCategory | None = None
    attrs_fn: Callable[[FuturaData], dict[str, Any]] | None = None
    precision: int | None = None
    enabled_default: bool = True
    available_fn: Callable[[FuturaData], bool] | None = None


def _ts_to_datetime(ts: int) -> datetime | None:
    """Convert non-zero Futura local-time Unix timestamp to a timezone-aware datetime.

    FU_DOC_TCP_CS40.pdf stores `func_away_begin`/`end` as local wall-clock seconds
    since 1970-01-01, so attach Home Assistant's configured local timezone directly.
    """
    if not ts or ts <= 0:
        return None
    try:
        local_tz = dt_util.get_default_time_zone() or UTC
        return datetime.fromtimestamp(ts, tz=UTC).replace(tzinfo=local_tz)
    except (OverflowError, OSError, ValueError):
        return None


HUB_SENSORS: tuple[_SensorSpec, ...] = (
    # Air temperatures (IR 30..33, IR 38)
    _SensorSpec(
        key="temp_ambient",
        name="Ambient Air Temperature",
        value_fn=lambda d: d.temp_ambient,
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="temp_fresh",
        name="Supply Air Temperature",
        value_fn=lambda d: d.temp_fresh,
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="temp_indoor",
        name="Extract Air Temperature",
        value_fn=lambda d: d.temp_indoor,
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="temp_waste",
        name="Exhaust Air Temperature",
        value_fn=lambda d: d.temp_waste,
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="temp_external_ntc",
        name="External Outdoor NTC Temperature",
        value_fn=lambda d: d.temp_external_ntc,
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    # Air humidities (IR 34..37)
    _SensorSpec(
        key="humi_ambient",
        name="Ambient Air Humidity",
        value_fn=lambda d: d.humi_ambient,
        unit=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="humi_fresh",
        name="Supply Air Humidity",
        value_fn=lambda d: d.humi_fresh,
        unit=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="humi_indoor",
        name="Extract Air Humidity",
        value_fn=lambda d: d.humi_indoor,
        unit=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    _SensorSpec(
        key="humi_waste",
        name="Exhaust Air Humidity",
        value_fn=lambda d: d.humi_waste,
        unit=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        precision=1,
    ),
    # Derived efficiency & performance metrics (IR 40..48)
    _SensorSpec(
        key="heat_recovery_efficiency",
        name="Heat Recovery Efficiency",
        value_fn=lambda d: d.heat_recovery_efficiency,
        unit=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:recycle",
        precision=1,
    ),
    _SensorSpec(
        key="filter_wear_level",
        name="Filter Wear",
        value_fn=lambda d: d.filter_wear_level,
        unit=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:air-filter",
    ),
    _SensorSpec(
        key="power_consumption",
        name="Power Consumption",
        value_fn=lambda d: d.power_consumption,
        unit=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    _SensorSpec(
        key="heat_recovering",
        name="Heat Recovery Power",
        value_fn=lambda d: d.heat_recovering,
        unit=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:heat-wave",
    ),
    _SensorSpec(
        key="heating_power",
        name="Heating Power",
        value_fn=lambda d: d.heating_power,
        unit=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:radiator",
    ),
    _SensorSpec(
        key="air_flow",
        name="Air Flow",
        value_fn=lambda d: d.air_flow,
        unit=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:weather-windy",
    ),
    _SensorSpec(
        key="fan_pwm_supply",
        name="Supply Fan PWM",
        value_fn=lambda d: d.fan_pwm_supply,
        unit=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
    ),
    _SensorSpec(
        key="fan_pwm_exhaust",
        name="Exhaust Fan PWM",
        value_fn=lambda d: d.fan_pwm_exhaust,
        unit=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
    ),
    _SensorSpec(
        key="fan_rpm_supply",
        name="Supply Fan Speed",
        value_fn=lambda d: d.fan_rpm_supply,
        unit="rpm",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
    ),
    _SensorSpec(
        key="fan_rpm_exhaust",
        name="Exhaust Fan Speed",
        value_fn=lambda d: d.fan_rpm_exhaust,
        unit="rpm",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
    ),
    # Status summaries & Away schedule (HR 6..9)
    _SensorSpec(
        key="active_modes",
        name="Active Modes",
        value_fn=lambda d: ", ".join(d.active_modes) if d.active_modes else "none",
        icon="mdi:information-outline",
        attrs_fn=lambda d: {
            "modes": d.active_modes,
            "bitmask": d.mode_mask,
            "bitmask_hex": f"0x{d.mode_mask:08X}",
        },
    ),
    _SensorSpec(
        key="active_error_count",
        name="Active Errors",
        value_fn=lambda d: len(d.active_errors),
        icon="mdi:alert-circle-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        attrs_fn=lambda d: {
            "errors": d.active_errors,
            "bitmask": d.error_mask,
            "bitmask_hex": f"0x{d.error_mask:08X}",
        },
    ),
    _SensorSpec(
        key="active_warning_count",
        name="Active Warnings",
        value_fn=lambda d: len(d.active_warnings),
        icon="mdi:alert-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        attrs_fn=lambda d: {
            "warnings": d.active_warnings,
            "bitmask": d.warning_mask,
            "bitmask_hex": f"0x{d.warning_mask:08X}",
        },
    ),
    _SensorSpec(
        key="away_start",
        name="Away Start",
        value_fn=lambda d: _ts_to_datetime(d.away_begin_ts),
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:airplane-takeoff",
    ),
    _SensorSpec(
        key="away_end",
        name="Away End",
        value_fn=lambda d: _ts_to_datetime(d.away_end_ts),
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:airplane-landing",
    ),
    # Hardware & RS-485 bus diagnostics (IR 6..9, IR 49..52, IR 60..65)
    _SensorSpec(
        key="hardware_version",
        name="Hardware Version",
        value_fn=lambda d: d.device_info.hw_revision,
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        attrs_fn=lambda d: {"raw": d.device_info.hw_revision_raw},
    ),
    _SensorSpec(
        key="firmware_version",
        name="Firmware Version",
        value_fn=lambda d: d.device_info.fw_revision,
        icon="mdi:memory",
        entity_category=EntityCategory.DIAGNOSTIC,
        attrs_fn=lambda d: {"raw": d.device_info.fw_revision_raw},
    ),
    _SensorSpec(
        key="uin1_voltage",
        name="UIN1 Voltage",
        value_fn=lambda d: d.uin1_voltage_v,
        unit=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        precision=3,
    ),
    _SensorSpec(
        key="uin2_voltage",
        name="UIN2 Voltage",
        value_fn=lambda d: d.uin2_voltage_v,
        unit=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        precision=3,
    ),
    _SensorSpec(
        key="rtc_battery_voltage",
        name="RTC Battery Voltage",
        value_fn=lambda d: d.rtc_battery_voltage_v,
        unit=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        precision=3,
    ),
    _SensorSpec(
        key="mbdev_stat_reads",
        name="Internal Bus Reads",
        value_fn=lambda d: d.mbdev_stat_reads,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
        entity_category=EntityCategory.DIAGNOSTIC,
        enabled_default=False,
    ),
    _SensorSpec(
        key="mbdev_stat_writes",
        name="Internal Bus Writes",
        value_fn=lambda d: d.mbdev_stat_writes,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
        entity_category=EntityCategory.DIAGNOSTIC,
        enabled_default=False,
    ),
    _SensorSpec(
        key="mbdev_stat_fails",
        name="Internal Bus Errors",
        value_fn=lambda d: d.mbdev_stat_fails,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:alert-octagon-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        enabled_default=False,
    ),
    _SensorSpec(
        key="regmap_version",
        name="Register Map Version",
        value_fn=lambda d: d.device_info.regmap_version,
        icon="mdi:file-document-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        attrs_fn=lambda d: {
            "word_order": d.word_order,
            "hw_revision": d.device_info.hw_revision,
            "fw_revision": d.device_info.fw_revision,
            "config_mask": f"0x{d.device_info.config_mask:04X}",
        },
    ),
)


def _format_vzv_identifying(mask: int) -> str:
    sup = list_set_bit_indices(mask & 0xFF, 8)
    exh = list_set_bit_indices((mask >> 8) & 0xFF, 8)
    parts: list[str] = []
    if sup:
        parts.append("Supply " + ",".join(str(z) for z in sup))
    if exh:
        parts.append("Exhaust " + ",".join(str(z) for z in exh))
    return "; ".join(parts) if parts else "none"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Jablotron Futura sensor entities across hub and all sub-devices."""
    coordinator = entry.runtime_data
    data = coordinator.data
    if data is None:
        return
    hub_info = build_hub_device_info(entry, data)

    entities: list[SensorEntity] = [
        FuturaCallbackSensor(entry, coordinator, hub_info, spec) for spec in HUB_SENSORS
    ]

    # VarioBreeze sub-device sensors
    if has_variobreeze_device(coordinator):
        vzv_info = build_variobreeze_device_info(entry)
        vzv_specs: tuple[_SensorSpec, ...] = (
            _SensorSpec(
                key="vzv_supply_dampers",
                name="Connected Supply Dampers",
                value_fn=lambda d: count_set_bits(d.connected_valve_supply_mask, 32),
                icon="mdi:valve",
                entity_category=EntityCategory.DIAGNOSTIC,
                attrs_fn=lambda d: {
                    "damper_indices": list_set_bit_indices(d.connected_valve_supply_mask, 32),
                    "bitmask_hex": f"0x{d.connected_valve_supply_mask:08X}",
                },
            ),
            _SensorSpec(
                key="vzv_exhaust_dampers",
                name="Connected Exhaust Dampers",
                value_fn=lambda d: count_set_bits(d.connected_valve_exhaust_mask, 32),
                icon="mdi:valve",
                entity_category=EntityCategory.DIAGNOSTIC,
                attrs_fn=lambda d: {
                    "damper_indices": list_set_bit_indices(d.connected_valve_exhaust_mask, 32),
                    "bitmask_hex": f"0x{d.connected_valve_exhaust_mask:08X}",
                },
            ),
            _SensorSpec(
                key="vzv_boost_buttons",
                name="Connected Boost Buttons",
                value_fn=lambda d: count_set_bits(d.connected_button_mask, 16),
                icon="mdi:gesture-tap-button",
                entity_category=EntityCategory.DIAGNOSTIC,
                attrs_fn=lambda d: {
                    "button_indices": list_set_bit_indices(d.connected_button_mask, 16),
                    "bitmask_hex": f"0x{d.connected_button_mask:04X}",
                },
            ),
            _SensorSpec(
                key="vzv_identifying_zones",
                name="Identifying Zones",
                value_fn=lambda d: _format_vzv_identifying(d.vzv_identify_mask),
                icon="mdi:map-marker-radius",
                entity_category=EntityCategory.DIAGNOSTIC,
                attrs_fn=lambda d: {
                    "supply_zones": list_set_bit_indices(d.vzv_identify_mask & 0xFF, 8),
                    "exhaust_zones": list_set_bit_indices((d.vzv_identify_mask >> 8) & 0xFF, 8),
                    "bitmask_hex": f"0x{d.vzv_identify_mask:04X}",
                },
            ),
        )
        for spec in vzv_specs:
            entities.append(FuturaCallbackSensor(entry, coordinator, vzv_info, spec))

        for slot in range(1, coordinator.external_sensors_count + 1):
            entities.append(ExternalVirtualSensorMonitor(entry, coordinator, vzv_info, slot))

    # Connected Wall UI [1..3], Wall CO2 Sensors [1..8], and ALFA [1..8]
    known_peripherals: set[tuple[str, int]] = set()

    def _discover_peripheral_sensors(snapshot: FuturaData) -> list[SensorEntity]:
        new_entities: list[SensorEntity] = []
        for kind, collection in (
            ("ui", snapshot.ui_controllers),
            ("sensor", snapshot.co2_sensors),
            ("alfa", snapshot.alfa_controllers),
        ):
            for slot, reading in sorted(collection.items()):
                if (kind, slot) in known_peripherals:
                    continue
                known_peripherals.add((kind, slot))
                dev_info = build_peripheral_device_info(
                    entry, kind, slot, reading.modbus_address
                )
                new_entities.extend(
                    _build_peripheral_sensors(entry, coordinator, dev_info, kind, slot)
                )
        return new_entities

    entities.extend(_discover_peripheral_sensors(data))

    # Optional Direct CoolBreeze UTI-INV-485(E) telemetry sensors
    if coordinator.coolbreeze_client is not None:
        cb_info = build_coolbreeze_device_info(entry, data)
        entities.extend(_build_coolbreeze_uti_sensors(entry, coordinator, cb_info))

    async_add_entities(entities)

    def _on_coordinator_update() -> None:
        snap = coordinator.data
        if snap is None:
            return
        added = _discover_peripheral_sensors(snap)
        if added:
            async_add_entities(added)

    entry.async_on_unload(coordinator.async_add_listener(_on_coordinator_update))


def _build_peripheral_sensors(
    entry: FuturaConfigEntry,
    coordinator: FuturaCoordinator,
    device_info,
    kind: str,
    slot: int,
) -> list[SensorEntity]:
    """Create CO2, temperature, humidity, and (for ALFA) NTC sensors for a bus peripheral."""

    def _get_reading(d: FuturaData):
        if kind == "ui":
            return d.ui_controllers.get(slot)
        if kind == "sensor":
            return d.co2_sensors.get(slot)
        return d.alfa_controllers.get(slot)

    def _is_present(d: FuturaData) -> bool:
        return _get_reading(d) is not None

    specs: list[_SensorSpec] = [
        _SensorSpec(
            key=f"{kind}_{slot}_co2",
            name="CO2",
            value_fn=lambda d: r.co2_ppm if (r := _get_reading(d)) else None,
            unit=_UNIT_PPM,
            device_class=SensorDeviceClass.CO2,
            state_class=SensorStateClass.MEASUREMENT,
            attrs_fn=lambda d: (
                {"modbus_address": r.modbus_address, "ignored_by_unit": r.ignore_co2}
                if (r := _get_reading(d))
                else {}
            ),
            available_fn=_is_present,
        ),
        _SensorSpec(
            key=f"{kind}_{slot}_temp",
            name="Temperature",
            value_fn=lambda d: r.temperature_c if (r := _get_reading(d)) else None,
            unit=UnitOfTemperature.CELSIUS,
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            precision=1,
            attrs_fn=lambda d: (
                {"modbus_address": r.modbus_address, "ignored_by_unit": r.ignore_temp}
                if (r := _get_reading(d))
                else {}
            ),
            available_fn=_is_present,
        ),
        _SensorSpec(
            key=f"{kind}_{slot}_humi",
            name="Humidity",
            value_fn=lambda d: r.humidity_pct if (r := _get_reading(d)) else None,
            unit=PERCENTAGE,
            device_class=SensorDeviceClass.HUMIDITY,
            state_class=SensorStateClass.MEASUREMENT,
            precision=1,
            attrs_fn=lambda d: (
                {"modbus_address": r.modbus_address, "ignored_by_unit": r.ignore_humidity}
                if (r := _get_reading(d))
                else {}
            ),
            available_fn=_is_present,
        ),
    ]
    if kind == "alfa":
        specs.append(
            _SensorSpec(
                key=f"alfa_{slot}_ntc_temp",
                name="NTC Temperature",
                value_fn=lambda d: r.ntc_temperature_c if (r := _get_reading(d)) else None,
                unit=UnitOfTemperature.CELSIUS,
                device_class=SensorDeviceClass.TEMPERATURE,
                state_class=SensorStateClass.MEASUREMENT,
                precision=1,
                available_fn=_is_present,
            )
        )
    return [FuturaCallbackSensor(entry, coordinator, device_info, spec) for spec in specs]


def _build_coolbreeze_uti_sensors(
    entry: FuturaConfigEntry,
    coordinator: FuturaCoordinator,
    device_info,
) -> list[SensorEntity]:
    """Create direct CoolBreeze UTI-INV-485(E) telemetry sensors."""
    specs: tuple[_SensorSpec, ...] = (
        _SensorSpec(
            key="coolbreeze_uti_mode",
            name="Inverter Mode",
            value_fn=lambda d: d.coolbreeze_inverter.mode if d.coolbreeze_inverter else None,
            icon="mdi:heat-pump",
            attrs_fn=lambda d: (
                {
                    "status_raw": f"0x{inv.status_raw:04X}",
                    "demanded_mode": inv.demanded_mode,
                    "mode_limit": inv.mode_limit,
                }
                if (inv := d.coolbreeze_inverter)
                else {}
            ),
        ),
        _SensorSpec(
            key="coolbreeze_uti_capacity",
            name="Inverter Capacity",
            value_fn=lambda d: (
                d.coolbreeze_inverter.current_capacity if d.coolbreeze_inverter else None
            ),
            state_class=SensorStateClass.MEASUREMENT,
            icon="mdi:speedometer",
            attrs_fn=lambda d: (
                {
                    "capacity_pct": round((inv.current_capacity / 30.0) * 100.0, 1),
                    "demanded_capacity": inv.demanded_capacity,
                    "max_cool": inv.max_cool,
                    "max_heat": inv.max_heat,
                }
                if (inv := d.coolbreeze_inverter)
                else {}
            ),
        ),
        _SensorSpec(
            key="coolbreeze_uti_exchanger_temp",
            name="Exchanger Temperature",
            value_fn=lambda d: (
                d.coolbreeze_inverter.exchanger_temp_c if d.coolbreeze_inverter else None
            ),
            unit=UnitOfTemperature.CELSIUS,
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            precision=1,
        ),
        _SensorSpec(
            key="coolbreeze_uti_outdoor_temp",
            name="Outdoor Unit Temperature",
            value_fn=lambda d: (
                d.coolbreeze_inverter.outdoor_temp_c if d.coolbreeze_inverter else None
            ),
            unit=UnitOfTemperature.CELSIUS,
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            precision=1,
        ),
        _SensorSpec(
            key="coolbreeze_uti_error",
            name="Inverter Error",
            value_fn=lambda d: (
                (
                    "OK"
                    if inv.error_code_raw == 0
                    else f"{inv.error_code_short}: {inv.error_description}"
                )
                if (inv := d.coolbreeze_inverter)
                else None
            ),
            icon="mdi:alert-circle",
            entity_category=EntityCategory.DIAGNOSTIC,
            attrs_fn=lambda d: (
                {
                    "error_code_raw": inv.error_code_raw,
                    "error_code_hex": f"0x{inv.error_code_raw:04X}",
                    "error_code_short": inv.error_code_short,
                    "error_description": inv.error_description,
                }
                if (inv := d.coolbreeze_inverter)
                else {}
            ),
        ),
        _SensorSpec(
            key="coolbreeze_uti_outdoor_model",
            name="Outdoor Unit Model",
            value_fn=lambda d: (
                d.coolbreeze_inverter.outdoor_unit_model if d.coolbreeze_inverter else None
            ),
            icon="mdi:hvac",
            entity_category=EntityCategory.DIAGNOSTIC,
            attrs_fn=lambda d: (
                {
                    "unit_code1": inv.unit_code1,
                    "unit_code2": inv.unit_code2,
                    "firmware_version": inv.firmware_version,
                    "modbus_address": inv.modbus_address,
                    "commset": inv.commset,
                    "mode_limit": inv.mode_limit,
                    "max_cool": inv.max_cool,
                    "max_heat": inv.max_heat,
                    "response_delay_ms": inv.response_delay_ms,
                    "min_exchanger_temp_cool_c": inv.min_exchanger_temp_cool_c,
                    "max_exchanger_temp_heat_c": inv.max_exchanger_temp_heat_c,
                    "config_locked": inv.config_locked,
                }
                if (inv := d.coolbreeze_inverter)
                else {}
            ),
        ),
    )
    return [
        CoolBreezeInverterSensor(entry, coordinator, device_info, spec) for spec in specs
    ]


class FuturaCallbackSensor(FuturaEntity, SensorEntity):
    """Generic callback-backed sensor bound to FuturaData."""

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        spec: _SensorSpec,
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
        if spec.unit is not None:
            self._attr_native_unit_of_measurement = spec.unit
        if spec.device_class is not None:
            self._attr_device_class = spec.device_class
        if spec.state_class is not None:
            self._attr_state_class = spec.state_class
        if spec.precision is not None:
            self._attr_suggested_display_precision = spec.precision

    @property
    def available(self) -> bool:
        data = self.futura_data
        if not super().available or data is None:
            return False
        if self._spec.available_fn is not None:
            return self._spec.available_fn(data)
        return True

    @property
    def native_value(self) -> Any:
        data = self.futura_data
        return self._spec.value_fn(data) if data is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.futura_data
        if data is None or self._spec.attrs_fn is None:
            return {}
        return self._spec.attrs_fn(data)


class CoolBreezeInverterSensor(FuturaCallbackSensor):
    """UTI-INV-485(E) sensor that reports unavailable when direct inverter link is down."""

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.futura_data is not None
            and self.futura_data.coolbreeze_inverter is not None
        )


class ExternalVirtualSensorMonitor(FuturaEntity, SensorEntity):
    """Diagnostic sensor reflecting External Virtual Sensor slot 1..8 (HR 300..375)."""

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
            unique_suffix=f"ext_sens_{slot}",
            name=f"External Sensor {slot}",
            device_info=device_info,
            icon="mdi:thermometer-check",
            entity_category=EntityCategory.DIAGNOSTIC,
        )

    @property
    def native_value(self) -> str | None:
        data = self.futura_data
        if data is None or self._slot not in data.external_sensors:
            return None
        ext = data.external_sensors[self._slot]
        if not ext.present:
            return "not_present"
        parts: list[str] = []
        if ext.temperature_c is not None:
            parts.append(f"{ext.temperature_c:.1f}°C")
        if ext.humidity_pct is not None:
            parts.append(f"{ext.humidity_pct}%")
        if ext.co2_ppm is not None:
            parts.append(f"{ext.co2_ppm} ppm")
        if ext.floor_temperature_c is not None:
            parts.append(f"floor {ext.floor_temperature_c:.1f}°C")
        return ", ".join(parts) if parts else "present"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.futura_data
        if data is None or self._slot not in data.external_sensors:
            return {}
        ext = data.external_sensors[self._slot]
        return {
            "slot": ext.slot,
            "present": ext.present,
            "invalidate_mask": ext.invalidate_mask,
            "temperature_c": ext.temperature_c,
            "humidity_pct": ext.humidity_pct,
            "co2_ppm": ext.co2_ppm,
            "floor_temperature_c": ext.floor_temperature_c,
        }
