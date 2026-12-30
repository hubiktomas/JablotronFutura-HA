"""Number platform for Jablotron Futura, VarioBreeze, ALFA/UI/CO2 offsets, and CoolBreeze.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import (
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    MAX_BOOST_DURATION,
    MAX_CIRCULATION_DURATION,
    MAX_EXT_BTN_DURATION,
    MAX_NIGHT_DURATION,
    MAX_OVERPRESSURE_DURATION,
    MAX_PARTY_DURATION,
    MAX_TARGET_TEMP,
    MAX_TEMP_CORR,
    MAX_VZV_BOOST_VOLUME,
    MIN_TARGET_TEMP,
    MIN_TEMP_CORR,
    MIN_VZV_BOOST_VOLUME,
)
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
    HR_ALFA_CORR_STRIDE,
    HR_ALFA_NTC_CORR_BASE,
    HR_ALFA_TEMP_CORR_BASE,
    HR_BOOST_TM,
    HR_CIRCULATION_TM,
    HR_NIGHT_TM,
    HR_OVERPRESSURE_TM,
    HR_PARTY_TM,
    HR_SENS_TEMP_CORR_BASE,
    HR_SENS_TEMP_CORR_STRIDE,
    HR_TEMP_SET,
    HR_UI_TEMP_CORR_BASE,
    HR_UI_TEMP_CORR_STRIDE,
    HR_VZV_BOOST_VOLUME,
    HR_VZV_KITCHENHOOD_VOLUME,
    UTI_HR_POWER,
    FuturaData,
    encode_int16,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class _NumberSpec:
    key: str
    name: str
    register: int
    min_value: float
    max_value: float
    step: float
    unit: str | None
    getter: Callable[[FuturaData], float | None]
    setter: Callable[[FuturaData, float], None]
    scale: float = 1.0
    signed: bool = False
    icon: str | None = None
    device_class: NumberDeviceClass | None = None
    entity_category: EntityCategory | None = None
    mode: NumberMode = NumberMode.BOX
    available_fn: Callable[[FuturaData], bool] | None = None


def _require_finite(value: float, label: str) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ServiceValidationError(f"{label} must be a finite number, got {value}")
    return val


def _set_num(attr: str, as_int: bool = True) -> Callable[[FuturaData, float], None]:
    def _mutate(d: FuturaData, val: float) -> None:
        setattr(d, attr, int(round(val)) if as_int else round(float(val), 1))

    return _mutate


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FuturaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Jablotron Futura number entities."""
    coordinator = entry.runtime_data
    data = coordinator.data
    if data is None:
        return
    dev = data.device_info
    hub_info = build_hub_device_info(entry, data)

    entities: list[NumberEntity] = [
        FuturaHoldingNumber(
            entry,
            coordinator,
            hub_info,
            _NumberSpec(
                key="target_temperature",
                name="Target Temperature",
                register=HR_TEMP_SET,
                min_value=MIN_TARGET_TEMP,
                max_value=MAX_TARGET_TEMP,
                step=0.5,
                unit=UnitOfTemperature.CELSIUS,
                scale=10.0,
                getter=lambda d: d.target_temp_c,
                setter=_set_num("target_temp_c", as_int=False),
                device_class=NumberDeviceClass.TEMPERATURE,
                icon="mdi:thermometer",
                mode=NumberMode.SLIDER,
            ),
        ),
        FuturaHoldingNumber(
            entry,
            coordinator,
            hub_info,
            _NumberSpec(
                key="boost_timer",
                name="Boost Timer",
                register=HR_BOOST_TM,
                min_value=0,
                max_value=MAX_BOOST_DURATION,
                step=60,
                unit=UnitOfTime.SECONDS,
                getter=lambda d: float(d.boost_timer_s),
                setter=_set_num("boost_timer_s"),
                device_class=NumberDeviceClass.DURATION,
                icon="mdi:fan-plus",
            ),
        ),
        FuturaHoldingNumber(
            entry,
            coordinator,
            hub_info,
            _NumberSpec(
                key="overpressure_timer",
                name="Overpressure Timer",
                register=HR_OVERPRESSURE_TM,
                min_value=0,
                max_value=MAX_OVERPRESSURE_DURATION,
                step=60,
                unit=UnitOfTime.SECONDS,
                getter=lambda d: float(d.overpressure_timer_s),
                setter=_set_num("overpressure_timer_s"),
                device_class=NumberDeviceClass.DURATION,
                icon="mdi:gauge-full",
            ),
        ),
        FuturaHoldingNumber(
            entry,
            coordinator,
            hub_info,
            _NumberSpec(
                key="night_timer",
                name="Night Mode Timer",
                register=HR_NIGHT_TM,
                min_value=0,
                max_value=MAX_NIGHT_DURATION,
                step=60,
                unit=UnitOfTime.SECONDS,
                getter=lambda d: float(d.night_timer_s),
                setter=_set_num("night_timer_s"),
                device_class=NumberDeviceClass.DURATION,
                icon="mdi:weather-night",
            ),
        ),
        FuturaHoldingNumber(
            entry,
            coordinator,
            hub_info,
            _NumberSpec(
                key="party_timer",
                name="Party Mode Timer",
                register=HR_PARTY_TM,
                min_value=0,
                max_value=MAX_PARTY_DURATION,
                step=300,
                unit=UnitOfTime.SECONDS,
                getter=lambda d: float(d.party_timer_s),
                setter=_set_num("party_timer_s"),
                device_class=NumberDeviceClass.DURATION,
                icon="mdi:party-popper",
            ),
        ),
    ]

    if dev.supports_circulation:
        entities.append(
            FuturaHoldingNumber(
                entry,
                coordinator,
                hub_info,
                _NumberSpec(
                    key="circulation_timer",
                    name="Circulation Timer",
                    register=HR_CIRCULATION_TM,
                    min_value=0,
                    max_value=MAX_CIRCULATION_DURATION,
                    step=60,
                    unit=UnitOfTime.SECONDS,
                    getter=lambda d: float(d.circulation_timer_s),
                    setter=_set_num("circulation_timer_s"),
                    device_class=NumberDeviceClass.DURATION,
                    icon="mdi:autorenew",
                ),
            )
        )

    # VarioBreeze configuration & external button durations
    if has_variobreeze_device(coordinator):
        vzv_info = build_variobreeze_device_info(entry)
        if data.vzv_available:
            entities.extend(
                [
                    FuturaHoldingNumber(
                        entry,
                        coordinator,
                        vzv_info,
                        _NumberSpec(
                            key="vzv_boost_volume",
                            name="Zone Boost Volume",
                            register=HR_VZV_BOOST_VOLUME,
                            min_value=MIN_VZV_BOOST_VOLUME,
                            max_value=MAX_VZV_BOOST_VOLUME,
                            step=5,
                            unit=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
                            device_class=NumberDeviceClass.VOLUME_FLOW_RATE,
                            getter=lambda d: (
                                float(d.vzv_boost_volume_per_run)
                                if d.vzv_boost_volume_per_run is not None
                                else None
                            ),
                            setter=_set_num("vzv_boost_volume_per_run"),
                            icon="mdi:weather-windy",
                            entity_category=EntityCategory.CONFIG,
                            available_fn=lambda d: (
                                d.vzv_available and d.vzv_boost_volume_per_run is not None
                            ),
                        ),
                    ),
                    FuturaHoldingNumber(
                        entry,
                        coordinator,
                        vzv_info,
                        _NumberSpec(
                            key="vzv_kitchenhood_volume",
                            name="Kitchen Hood Boost Volume",
                            register=HR_VZV_KITCHENHOOD_VOLUME,
                            min_value=MIN_VZV_BOOST_VOLUME,
                            max_value=MAX_VZV_BOOST_VOLUME,
                            step=5,
                            unit=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
                            device_class=NumberDeviceClass.VOLUME_FLOW_RATE,
                            getter=lambda d: (
                                float(d.vzv_kitchenhood_boost_volume)
                                if d.vzv_kitchenhood_boost_volume is not None
                                else None
                            ),
                            setter=_set_num("vzv_kitchenhood_boost_volume"),
                            icon="mdi:stove",
                            entity_category=EntityCategory.CONFIG,
                            available_fn=lambda d: (
                                d.vzv_available and d.vzv_kitchenhood_boost_volume is not None
                            ),
                        ),
                    ),
                ]
            )
        for slot in range(1, coordinator.external_buttons_count + 1):
            entities.append(ExternalButtonDurationNumber(entry, coordinator, vzv_info, slot))

    # Temperature calibration offsets for connected Wall UI, CO2 Sensors, and ALFA controllers
    known_peripherals: set[tuple[str, int]] = set()

    def _discover_peripheral_numbers(snapshot: FuturaData) -> list[NumberEntity]:
        new_entities: list[NumberEntity] = []
        for slot, reading in sorted(snapshot.ui_controllers.items()):
            if ("ui", slot) in known_peripherals:
                continue
            known_peripherals.add(("ui", slot))
            ui_info = build_peripheral_device_info(entry, "ui", slot, reading.modbus_address)
            new_entities.append(
                PeripheralTempOffsetNumber(
                    entry,
                    coordinator,
                    ui_info,
                    kind="ui",
                    slot=slot,
                    register=HR_UI_TEMP_CORR_BASE + (slot - 1) * HR_UI_TEMP_CORR_STRIDE,
                    ntc=False,
                )
            )
        for slot, reading in sorted(snapshot.co2_sensors.items()):
            if ("sensor", slot) in known_peripherals:
                continue
            known_peripherals.add(("sensor", slot))
            sens_info = build_peripheral_device_info(entry, "sensor", slot, reading.modbus_address)
            new_entities.append(
                PeripheralTempOffsetNumber(
                    entry,
                    coordinator,
                    sens_info,
                    kind="sensor",
                    slot=slot,
                    register=HR_SENS_TEMP_CORR_BASE + (slot - 1) * HR_SENS_TEMP_CORR_STRIDE,
                    ntc=False,
                )
            )
        for slot, reading in sorted(snapshot.alfa_controllers.items()):
            if ("alfa", slot) in known_peripherals:
                continue
            known_peripherals.add(("alfa", slot))
            alfa_info = build_peripheral_device_info(entry, "alfa", slot, reading.modbus_address)
            new_entities.append(
                PeripheralTempOffsetNumber(
                    entry,
                    coordinator,
                    alfa_info,
                    kind="alfa",
                    slot=slot,
                    register=HR_ALFA_TEMP_CORR_BASE + (slot - 1) * HR_ALFA_CORR_STRIDE,
                    ntc=False,
                )
            )
            new_entities.append(
                PeripheralTempOffsetNumber(
                    entry,
                    coordinator,
                    alfa_info,
                    kind="alfa",
                    slot=slot,
                    register=HR_ALFA_NTC_CORR_BASE + (slot - 1) * HR_ALFA_CORR_STRIDE,
                    ntc=True,
                )
            )
        return new_entities

    entities.extend(_discover_peripheral_numbers(data))

    # Optional direct CoolBreeze UTI-INV-485(E) capacity setpoint
    if coordinator.coolbreeze_client is not None and coordinator.coolbreeze_allow_control:
        cb_info = build_coolbreeze_device_info(entry, data)
        entities.append(CoolBreezeCapacityNumber(entry, coordinator, cb_info))

    async_add_entities(entities)

    def _on_coordinator_update() -> None:
        snap = coordinator.data
        if snap is None:
            return
        added = _discover_peripheral_numbers(snap)
        if added:
            async_add_entities(added)

    entry.async_on_unload(coordinator.async_add_listener(_on_coordinator_update))


class FuturaHoldingNumber(FuturaEntity, NumberEntity):
    """Numeric holding register control for Jablotron Futura / VarioBreeze."""

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        spec: _NumberSpec,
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
        self._attr_native_min_value = spec.min_value
        self._attr_native_max_value = spec.max_value
        self._attr_native_step = spec.step
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_mode = spec.mode
        if spec.device_class is not None:
            self._attr_device_class = spec.device_class

    @property
    def available(self) -> bool:
        data = self.futura_data
        if not super().available or data is None:
            return False
        if self._spec.available_fn is not None:
            return self._spec.available_fn(data)
        return True

    @property
    def native_value(self) -> float | None:
        data = self.futura_data
        return self._spec.getter(data) if data else None

    async def async_set_native_value(self, value: float) -> None:
        finite_val = _require_finite(value, self._spec.name)
        clamped = max(self._spec.min_value, min(self._spec.max_value, finite_val))
        scaled = int(round(clamped * self._spec.scale))
        raw = encode_int16(scaled) if self._spec.signed else (scaled & 0xFFFF)
        await self.coordinator.async_write_register(
            self._spec.register,
            raw,
            optimistic=lambda d: self._spec.setter(d, clamped),
        )


class ExternalButtonDurationNumber(FuturaEntity, NumberEntity):
    """Duration (0..10800 s) for External Virtual Button slot 1..8."""

    _attr_native_min_value = 0
    _attr_native_max_value = MAX_EXT_BTN_DURATION
    _attr_native_step = 60
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_mode = NumberMode.BOX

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
            unique_suffix=f"ext_btn_{slot}_duration",
            name=f"External Button {slot} Duration",
            device_info=device_info,
            icon="mdi:timer-outline",
            entity_category=EntityCategory.CONFIG,
        )

    @property
    def native_value(self) -> float | None:
        data = self.futura_data
        if data is None or self._slot not in data.external_buttons:
            return None
        return float(data.external_buttons[self._slot].timer_s)

    async def async_set_native_value(self, value: float) -> None:
        """Start or stop a timed countdown boost (`HR 402`) with `present=1, active=0`."""
        finite_val = _require_finite(value, f"External Button {self._slot} Duration")
        clamped = max(0, min(MAX_EXT_BTN_DURATION, int(round(finite_val))))
        data = self.futura_data
        btn = data.external_buttons.get(self._slot) if data else None
        mode = btn.mode if btn else 0
        await self.coordinator.async_write_external_button(
            self._slot,
            present=True,
            mode=mode,
            timer_s=clamped,
            active=False,
        )


class PeripheralTempOffsetNumber(FuturaEntity, NumberEntity):
    """Signed 0.1°C temperature calibration offset for Wall UI, CO2 Sensor, or ALFA."""

    _attr_native_min_value = MIN_TEMP_CORR
    _attr_native_max_value = MAX_TEMP_CORR
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        entry: FuturaConfigEntry,
        coordinator: FuturaCoordinator,
        device_info,
        *,
        kind: str,
        slot: int,
        register: int,
        ntc: bool,
    ) -> None:
        self._kind = kind
        self._slot = slot
        self._register = register
        self._ntc = ntc
        suffix = f"{kind}_{slot}_{'ntc_' if ntc else ''}temp_offset"
        label = "NTC Temperature Offset" if ntc else "Temperature Offset"
        super().__init__(
            entry,
            coordinator,
            unique_suffix=suffix,
            name=label,
            device_info=device_info,
            icon="mdi:thermometer-lines",
            entity_category=EntityCategory.CONFIG,
        )

    def _get_collection(self, data: FuturaData):
        if self._kind == "ui":
            return data.ui_controllers
        if self._kind == "sensor":
            return data.co2_sensors
        return data.alfa_controllers

    @property
    def available(self) -> bool:
        data = self.futura_data
        return (
            super().available
            and data is not None
            and self._slot in self._get_collection(data)
        )

    @property
    def native_value(self) -> float | None:
        data = self.futura_data
        if data is None:
            return None
        reading = self._get_collection(data).get(self._slot)
        if reading is None:
            return None
        return reading.ntc_temp_correction_c if self._ntc else reading.temp_correction_c

    async def async_set_native_value(self, value: float) -> None:
        finite_val = _require_finite(value, "Temperature offset")
        clamped = round(max(MIN_TEMP_CORR, min(MAX_TEMP_CORR, finite_val)), 1)
        raw = encode_int16(int(round(clamped * 10.0)))

        def _opt(d: FuturaData) -> None:
            reading = self._get_collection(d).get(self._slot)
            if reading is not None:
                if self._ntc:
                    reading.ntc_temp_correction_c = clamped
                else:
                    reading.temp_correction_c = clamped

        await self.coordinator.async_write_register(self._register, raw, optimistic=_opt)


class CoolBreezeCapacityNumber(FuturaEntity, NumberEntity):
    """Optional direct UTI-INV-485(E) demanded capacity control (HR 1 POWER, 0..30)."""

    _attr_native_min_value = 0
    _attr_native_max_value = 30
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, entry: FuturaConfigEntry, coordinator: FuturaCoordinator, device_info) -> None:
        super().__init__(
            entry,
            coordinator,
            unique_suffix="coolbreeze_demanded_capacity",
            name="Inverter Demanded Capacity",
            device_info=device_info,
            icon="mdi:speedometer",
        )

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.futura_data is not None
            and self.futura_data.coolbreeze_inverter is not None
        )

    @property
    def native_value(self) -> float | None:
        data = self.futura_data
        if data is None or data.coolbreeze_inverter is None:
            return None
        inv = data.coolbreeze_inverter
        val = (
            inv.demanded_capacity
            if inv.demanded_capacity is not None
            else inv.current_capacity
        )
        return float(val)

    async def async_set_native_value(self, value: float) -> None:
        finite_val = _require_finite(value, "Inverter demanded capacity")
        clamped = max(0, min(30, int(round(finite_val))))

        def _opt(d: FuturaData) -> None:
            if d.coolbreeze_inverter is not None:
                d.coolbreeze_inverter.demanded_capacity = clamped

        await self.coordinator.async_write_coolbreeze_register(
            UTI_HR_POWER, clamped, optimistic=_opt
        )
