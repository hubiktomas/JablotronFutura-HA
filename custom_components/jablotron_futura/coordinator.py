"""DataUpdateCoordinator and runtime state for Jablotron Futura.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DEFAULT_BOOST_DURATION,
    DEFAULT_CIRCULATION_DURATION,
    DEFAULT_CLOSE_AFTER_POLL,
    DEFAULT_EXTERNAL_BUTTONS_COUNT,
    DEFAULT_EXTERNAL_SENSORS_COUNT,
    DEFAULT_NIGHT_DURATION,
    DEFAULT_OVERPRESSURE_DURATION,
    DEFAULT_PARTY_DURATION,
    DEFAULT_POST_WRITE_REFRESH_DELAY,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WORD_ORDER,
    DOMAIN,
    MAX_EXT_BTN_DURATION,
    WORD_ORDER_AUTO,
    WORD_ORDER_LITTLE,
)
from .modbus import AsyncModbusClient, ModbusError, ModbusExceptionError
from .registers import (
    HR_ACCESS_CODE,
    HR_ALFA_CORR_STRIDE,
    HR_ALFA_NTC_CORR_BASE,
    HR_ALFA_TEMP_CORR_BASE,
    HR_AWAY_BEGIN,
    HR_BLOCK_CORE,
    HR_BLOCK_VZV,
    HR_EXT_BTN_BASE,
    HR_EXT_BTN_STRIDE,
    HR_EXT_BTN_WIDTH,
    HR_EXT_SENS_BASE,
    HR_EXT_SENS_STRIDE,
    HR_EXT_SENS_WIDTH,
    HR_SENS_TEMP_CORR_BASE,
    HR_SENS_TEMP_CORR_STRIDE,
    HR_UI_TEMP_CORR_BASE,
    HR_UI_TEMP_CORR_STRIDE,
    IR_ALFA_BASE,
    IR_ALFA_COUNT,
    IR_ALFA_STRIDE,
    IR_ALFA_WIDTH,
    IR_BLOCK_AIR,
    IR_BLOCK_BUS,
    IR_BLOCK_PERF,
    IR_BLOCK_SYSTEM,
    IR_BLOCK_VZV,
    IR_FALLBACK_AIR,
    IR_FALLBACK_BUS,
    IR_FALLBACK_PERF,
    IR_FALLBACK_SYSTEM,
    IR_SENS_BASE,
    IR_SENS_COUNT,
    IR_SENS_STRIDE,
    IR_UI_BASE,
    IR_UI_COUNT,
    IR_UI_STRIDE,
    UTI_HR_CONFIG_BLOCK,
    UTI_HR_CONTROL_BLOCK,
    UTI_IR_BLOCK,
    CoolBreezeInverterState,
    ExternalButtonState,
    ExternalSensorState,
    FuturaData,
    PeripheralReading,
    compute_heat_recovery_efficiency,
    decode_device_info,
    decode_external_button,
    decode_external_sensor,
    decode_humidity_setpoint,
    decode_int16,
    decode_peripheral_input,
    decode_uint32,
    decode_uti_inverter,
    detect_word_order,
    encode_external_sensor,
    encode_uint32,
)

_LOGGER = logging.getLogger(__name__)

# Re-send optional HR 900 access code well before Futura's default 300 s timeout
_ACCESS_CODE_REFRESH_INTERVAL_S = 240.0


@dataclass(frozen=True)
class PresetDurations:
    """User-configured default durations (seconds) for quick timed modes."""

    boost: int = DEFAULT_BOOST_DURATION
    circulation: int = DEFAULT_CIRCULATION_DURATION
    overpressure: int = DEFAULT_OVERPRESSURE_DURATION
    night: int = DEFAULT_NIGHT_DURATION
    party: int = DEFAULT_PARTY_DURATION


class FuturaCoordinator(DataUpdateCoordinator[FuturaData]):
    """Coordinator managing atomic block polling and prioritized writes for Jablotron Futura."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        client: AsyncModbusClient,
        *,
        update_interval: timedelta = timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        word_order: str = DEFAULT_WORD_ORDER,
        close_after_poll: bool = DEFAULT_CLOSE_AFTER_POLL,
        access_code: int | None = None,
        external_buttons_count: int = DEFAULT_EXTERNAL_BUTTONS_COUNT,
        external_sensors_count: int = DEFAULT_EXTERNAL_SENSORS_COUNT,
        preset_durations: PresetDurations | None = None,
        coolbreeze_client: AsyncModbusClient | None = None,
        coolbreeze_allow_control: bool = False,
        initial_data: FuturaData | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self.client = client
        self.coolbreeze_client = coolbreeze_client
        self.coolbreeze_allow_control = coolbreeze_allow_control
        self.configured_word_order = word_order
        self.resolved_word_order: str = (
            initial_data.word_order if initial_data is not None else WORD_ORDER_LITTLE
        )
        self.close_after_poll = close_after_poll
        self.access_code = access_code
        self.external_buttons_count = max(0, min(8, int(external_buttons_count)))
        self.external_sensors_count = max(0, min(8, int(external_sensors_count)))
        self.preset_durations = preset_durations or PresetDurations()

        self._vzv_hr_supported: bool | None = None
        self._vzv_ir_supported: bool | None = None
        self._ir_block_plans: dict[str, list[tuple[int, int]]] = {}
        self._peripherals_probed: bool = False
        self._active_ui_slots: set[int] = set()
        self._active_sens_slots: set[int] = set()
        self._active_alfa_slots: set[int] = set()
        self._uti_cfg_regs: list[int] | None = None
        self._last_auth_ts: float | None = None
        self._pending_refresh_task: asyncio.Task[None] | None = None
        self.hub_device_id: str | None = None

        if initial_data is not None:
            self.data = initial_data

    async def _async_read_ir_block_resilient(
        self,
        plan_key: str,
        full_block: tuple[int, int],
        fallback_blocks: Sequence[tuple[int, int]],
        *,
        required_address: int | None = None,
    ) -> dict[int, int]:
        """Read a contiguous IR block, automatically caching atomic sub-block fallback on 0x02."""
        result: dict[int, int] = {}
        cached_plan = self._ir_block_plans.get(plan_key)
        if cached_plan is None:
            try:
                regs = await self.client.async_read_input_registers(*full_block)
                self._ir_block_plans[plan_key] = [full_block]
                start = full_block[0]
                return {start + idx: val for idx, val in enumerate(regs)}
            except ModbusExceptionError as err:
                if err.exception_code != 0x02:
                    raise
                _LOGGER.info(
                    "Futura rejected block %s (%s) with ILLEGAL_DATA_ADDRESS; "
                    "switching to compatible atomic sub-blocks",
                    plan_key,
                    full_block,
                )
                working_plan: list[tuple[int, int]] = []
                for sub_start, sub_count in fallback_blocks:
                    await self.client.async_yield_to_writes()
                    try:
                        sub_regs = await self.client.async_read_input_registers(
                            sub_start, sub_count
                        )
                        working_plan.append((sub_start, sub_count))
                        for idx, val in enumerate(sub_regs):
                            result[sub_start + idx] = val
                    except ModbusExceptionError as sub_err:
                        if sub_err.exception_code != 0x02:
                            raise
                        _LOGGER.debug(
                            "Optional IR sub-block (%d, %d) unsupported on this firmware",
                            sub_start,
                            sub_count,
                        )
                if required_address is not None and required_address not in result:
                    raise
                self._ir_block_plans[plan_key] = working_plan
                return result

        for sub_start, sub_count in cached_plan:
            await self.client.async_yield_to_writes()
            sub_regs = await self.client.async_read_input_registers(sub_start, sub_count)
            for idx, val in enumerate(sub_regs):
                result[sub_start + idx] = val
        return result

    async def async_fetch_snapshot(self) -> FuturaData:
        """Read all applicable contiguous register blocks and build a FuturaData snapshot."""
        try:
            sys_map = await self._async_read_ir_block_resilient(
                "system", IR_BLOCK_SYSTEM, IR_FALLBACK_SYSTEM, required_address=14
            )
            await self.client.async_yield_to_writes()
            air_map = await self._async_read_ir_block_resilient(
                "air", IR_BLOCK_AIR, IR_FALLBACK_AIR, required_address=30
            )
            await self.client.async_yield_to_writes()
            perf_map = await self._async_read_ir_block_resilient(
                "perf", IR_BLOCK_PERF, IR_FALLBACK_PERF, required_address=40
            )
            await self.client.async_yield_to_writes()
            bus_map = await self._async_read_ir_block_resilient(
                "bus", IR_BLOCK_BUS, IR_FALLBACK_BUS
            )
            await self.client.async_yield_to_writes()
            hr_core = await self.client.async_read_holding_registers(*HR_BLOCK_CORE)

            ir_sys = [sys_map.get(a, 0) for a in range(22)]
            ir_bus = [bus_map.get(60 + i, 0) for i in range(16)]

            word_order = (
                detect_word_order(ir_sys, ir_bus)
                if self.configured_word_order == WORD_ORDER_AUTO
                else self.configured_word_order
            )
            self.resolved_word_order = word_order

            dev_info = decode_device_info(ir_sys, word_order)
            mode_mask = decode_uint32(ir_sys[16], ir_sys[17], word_order)
            error_mask = decode_uint32(ir_sys[18], ir_sys[19], word_order)
            warning_mask = decode_uint32(ir_sys[20], ir_sys[21], word_order)

            # Air telemetry (IR 30..38)
            t_ambient = (
                round(decode_int16(air_map[30]) / 10.0, 1) if 30 in air_map else None
            )
            t_fresh = round(decode_int16(air_map[31]) / 10.0, 1) if 31 in air_map else None
            t_indoor = round(decode_int16(air_map[32]) / 10.0, 1) if 32 in air_map else None
            t_waste = round(decode_int16(air_map[33]) / 10.0, 1) if 33 in air_map else None
            def _decode_humi(addr: int) -> float | None:
                if addr not in air_map:
                    return None
                raw_h = decode_int16(air_map[addr])
                if raw_h < 0 or raw_h > 1000:
                    return None
                return round(raw_h / 10.0, 1)

            h_ambient = _decode_humi(34)
            h_fresh = _decode_humi(35)
            h_indoor = _decode_humi(36)
            h_waste = _decode_humi(37)
            t_ext_ntc: float | None = None
            if 38 in air_map:
                t_out_raw = decode_int16(air_map[38])
                # FU_DOC_TCP_CS40.pdf notes (-99 = disconnected); some FW versions report -990
                t_ext_ntc = None if t_out_raw in (-99, -990) else round(t_out_raw / 10.0, 1)

            # Performance, fans, IO, RTC battery (IR 40..52)
            filter_wear = int(perf_map[40]) if 40 in perf_map else None
            power_w = int(perf_map[41]) if 41 in perf_map else None
            heat_rec_w = int(perf_map[42]) if 42 in perf_map else None
            heating_w = int(perf_map[43]) if 43 in perf_map else None
            air_flow = int(perf_map[44]) if 44 in perf_map else None
            fan_pwm_sup = int(perf_map[45]) if 45 in perf_map else None
            fan_pwm_exh = int(perf_map[46]) if 46 in perf_map else None
            fan_rpm_sup = int(perf_map[47]) if 47 in perf_map else None
            fan_rpm_exh = int(perf_map[48]) if 48 in perf_map else None
            uin1_v = round(int(perf_map[49]) / 1000.0, 3) if 49 in perf_map else None
            uin2_v = round(int(perf_map[50]) / 1000.0, 3) if 50 in perf_map else None
            dig_inputs = int(perf_map.get(51, 0))
            rtc_batt_v = round(int(perf_map[52]) / 1000.0, 3) if 52 in perf_map else None

            # Internal RS-485 bus stats & connected peripheral bitmasks (IR 60..75)
            mb_reads = decode_uint32(ir_bus[0], ir_bus[1], word_order)
            mb_writes = decode_uint32(ir_bus[2], ir_bus[3], word_order)
            mb_fails = decode_uint32(ir_bus[4], ir_bus[5], word_order)
            conn_ui = int(ir_bus[6])
            conn_sens = decode_uint32(ir_bus[7], ir_bus[8], word_order)
            conn_cb = bool(ir_bus[9])
            conn_v_sup = decode_uint32(ir_bus[10], ir_bus[11], word_order)
            conn_v_exh = decode_uint32(ir_bus[12], ir_bus[13], word_order)
            conn_btn = int(ir_bus[14])
            conn_alfa = int(ir_bus[15])

            # Core holding registers (HR 0..17)
            vent_level = int(hr_core[0])
            boost_tm = int(hr_core[1])
            circ_tm = int(hr_core[2])
            overp_tm = int(hr_core[3])
            night_tm = int(hr_core[4])
            party_tm = int(hr_core[5])
            away_begin = decode_uint32(hr_core[6], hr_core[7], word_order)
            away_end = decode_uint32(hr_core[8], hr_core[9], word_order)
            temp_set = round(int(hr_core[10]) / 10.0, 1)
            humi_pct, humi_tenths = decode_humidity_setpoint(int(hr_core[11]))

            # VarioBreeze identification & config registers (IR 80, HR 20..23)
            vzv_identify = 0
            vzv_available = False
            vzv_priority = 0
            vzv_hood_no = False
            vzv_boost_vol = 50
            vzv_hood_vol = 120

            has_vzv_hw = (
                dev_info.supports_variobreeze
                or conn_v_sup != 0
                or conn_v_exh != 0
                or conn_btn != 0
            )
            if has_vzv_hw:
                if self._vzv_ir_supported is not False:
                    await self.client.async_yield_to_writes()
                    try:
                        ir_vzv = await self.client.async_read_input_registers(*IR_BLOCK_VZV)
                        vzv_identify = int(ir_vzv[0])
                        self._vzv_ir_supported = True
                    except ModbusExceptionError:
                        self._vzv_ir_supported = False
                if self._vzv_hr_supported is not False:
                    await self.client.async_yield_to_writes()
                    try:
                        hr_vzv = await self.client.async_read_holding_registers(*HR_BLOCK_VZV)
                        vzv_priority = int(hr_vzv[0])
                        vzv_hood_no = bool(hr_vzv[1])
                        vzv_boost_vol = int(hr_vzv[2])
                        vzv_hood_vol = int(hr_vzv[3])
                        vzv_available = True
                        self._vzv_hr_supported = True
                    except ModbusExceptionError:
                        self._vzv_hr_supported = False

            # Connected Wall UI [1..3], Wall CO2 Sensors [1..8], ALFA Controllers [1..8].
            # On initial startup, probe every slot (in addition to `mbdev_connected_*` bitmasks)
            # so non-contiguous slots or firmware bitmask differences are always discovered.
            probe_all = not self._peripherals_probed

            ui_map: dict[int, PeripheralReading] = {}
            for idx in range(IR_UI_COUNT):
                in_mask = bool(conn_ui & (1 << idx))
                if probe_all or in_mask or idx in self._active_ui_slots:
                    await self.client.async_yield_to_writes()
                    try:
                        regs = await self.client.async_read_input_registers(
                            IR_UI_BASE + idx * IR_UI_STRIDE, IR_UI_STRIDE
                        )
                        is_present = in_mask or self._slot_has_live_data(regs)
                        if is_present:
                            self._active_ui_slots.add(idx)
                            corr = await self._safe_read_int16_tenth_hr(
                                HR_UI_TEMP_CORR_BASE + idx * HR_UI_TEMP_CORR_STRIDE
                            )
                            ui_map[idx + 1] = decode_peripheral_input(
                                idx + 1, "ui", regs, temp_corr=corr
                            )
                    except ModbusExceptionError as err:
                        _LOGGER.debug("Skipping UI slot %d: %s", idx + 1, err)

            sens_map: dict[int, PeripheralReading] = {}
            for idx in range(IR_SENS_COUNT):
                in_mask = bool(conn_sens & (1 << idx))
                if probe_all or in_mask or idx in self._active_sens_slots:
                    await self.client.async_yield_to_writes()
                    try:
                        regs = await self.client.async_read_input_registers(
                            IR_SENS_BASE + idx * IR_SENS_STRIDE, IR_SENS_STRIDE
                        )
                        is_present = in_mask or self._slot_has_live_data(regs)
                        if is_present:
                            self._active_sens_slots.add(idx)
                            corr = await self._safe_read_int16_tenth_hr(
                                HR_SENS_TEMP_CORR_BASE + idx * HR_SENS_TEMP_CORR_STRIDE
                            )
                            sens_map[idx + 1] = decode_peripheral_input(
                                idx + 1, "sensor", regs, temp_corr=corr
                            )
                    except ModbusExceptionError as err:
                        _LOGGER.debug("Skipping CO2 sensor slot %d: %s", idx + 1, err)

            alfa_map: dict[int, PeripheralReading] = {}
            for idx in range(IR_ALFA_COUNT):
                in_mask = bool(conn_alfa & (1 << idx))
                if probe_all or in_mask or idx in self._active_alfa_slots:
                    await self.client.async_yield_to_writes()
                    try:
                        regs = await self.client.async_read_input_registers(
                            IR_ALFA_BASE + idx * IR_ALFA_STRIDE, IR_ALFA_WIDTH
                        )
                        is_present = in_mask or self._slot_has_live_data(regs)
                        if is_present:
                            self._active_alfa_slots.add(idx)
                            corr = await self._safe_read_int16_tenth_hr(
                                HR_ALFA_TEMP_CORR_BASE + idx * HR_ALFA_CORR_STRIDE
                            )
                            ntc_corr = await self._safe_read_int16_tenth_hr(
                                HR_ALFA_NTC_CORR_BASE + idx * HR_ALFA_CORR_STRIDE
                            )
                            alfa_map[idx + 1] = decode_peripheral_input(
                                idx + 1,
                                "alfa",
                                regs,
                                temp_corr=corr,
                                ntc_corr=ntc_corr,
                            )
                    except ModbusExceptionError as err:
                        _LOGGER.debug("Skipping ALFA slot %d: %s", idx + 1, err)

            self._peripherals_probed = True

            # Optional External Virtual Sensors [1..N] (HR 300..375)
            ext_sensors: dict[int, ExternalSensorState] = {}
            for idx in range(self.external_sensors_count):
                await self.client.async_yield_to_writes()
                try:
                    regs = await self.client.async_read_holding_registers(
                        HR_EXT_SENS_BASE + idx * HR_EXT_SENS_STRIDE, HR_EXT_SENS_WIDTH
                    )
                    ext_sensors[idx + 1] = decode_external_sensor(idx + 1, regs)
                except ModbusExceptionError as err:
                    _LOGGER.debug("Skipping external sensor %d: %s", idx + 1, err)

            # Optional External Virtual Buttons [1..N] (HR 400..473)
            ext_buttons: dict[int, ExternalButtonState] = {}
            for idx in range(self.external_buttons_count):
                await self.client.async_yield_to_writes()
                try:
                    regs = await self.client.async_read_holding_registers(
                        HR_EXT_BTN_BASE + idx * HR_EXT_BTN_STRIDE, HR_EXT_BTN_WIDTH
                    )
                    ext_buttons[idx + 1] = decode_external_button(idx + 1, regs)
                except ModbusExceptionError as err:
                    _LOGGER.debug("Skipping external button %d: %s", idx + 1, err)
        finally:
            if self.close_after_poll:
                await self.client.async_close()
                self._last_auth_ts = None

        # Optional direct CoolBreeze UTI-INV-485(E) polling (resilient: never breaks Futura!)
        cb_inverter = await self._async_poll_coolbreeze_inverter()

        efficiency = compute_heat_recovery_efficiency(
            t_ambient,
            t_fresh,
            t_indoor,
            bypass_open=bool(mode_mask & (1 << 11)),
            heating_power_w=heating_w,
            coolbreeze_active=bool(cb_inverter and cb_inverter.compressor_running),
        )

        return FuturaData(
            word_order=word_order,
            device_info=dev_info,
            mode_mask=mode_mask,
            error_mask=error_mask,
            warning_mask=warning_mask,
            temp_ambient=t_ambient,
            temp_fresh=t_fresh,
            temp_indoor=t_indoor,
            temp_waste=t_waste,
            humi_ambient=h_ambient,
            humi_fresh=h_fresh,
            humi_indoor=h_indoor,
            humi_waste=h_waste,
            temp_external_ntc=t_ext_ntc,
            heat_recovery_efficiency=efficiency,
            filter_wear_level=filter_wear,
            power_consumption=power_w,
            heat_recovering=heat_rec_w,
            heating_power=heating_w,
            air_flow=air_flow,
            fan_pwm_supply=fan_pwm_sup,
            fan_pwm_exhaust=fan_pwm_exh,
            fan_rpm_supply=fan_rpm_sup,
            fan_rpm_exhaust=fan_rpm_exh,
            uin1_voltage_v=uin1_v,
            uin2_voltage_v=uin2_v,
            dig_inputs_mask=dig_inputs,
            rtc_battery_voltage_v=rtc_batt_v,
            mbdev_stat_reads=mb_reads,
            mbdev_stat_writes=mb_writes,
            mbdev_stat_fails=mb_fails,
            connected_ui_mask=conn_ui,
            connected_sens_mask=conn_sens,
            connected_coolbreeze=conn_cb,
            connected_valve_supply_mask=conn_v_sup,
            connected_valve_exhaust_mask=conn_v_exh,
            connected_button_mask=conn_btn,
            connected_alfa_mask=conn_alfa,
            vzv_identify_mask=vzv_identify,
            ventilation_level=vent_level,
            boost_timer_s=boost_tm,
            circulation_timer_s=circ_tm,
            overpressure_timer_s=overp_tm,
            night_timer_s=night_tm,
            party_timer_s=party_tm,
            away_begin_ts=away_begin,
            away_end_ts=away_end,
            target_temp_c=temp_set,
            target_humidity_pct=humi_pct,
            target_humidity_uses_tenths=humi_tenths,
            time_program_enabled=bool(hr_core[12]),
            antiradon_enabled=bool(hr_core[13]),
            bypass_enabled=bool(hr_core[14]),
            heating_enabled=bool(hr_core[15]),
            cooling_enabled=bool(hr_core[16]),
            comfort_enabled=bool(hr_core[17]),
            vzv_available=vzv_available,
            vzv_cb_priority_control=vzv_priority,
            vzv_kitchenhood_normally_open=vzv_hood_no,
            vzv_boost_volume_per_run=vzv_boost_vol,
            vzv_kitchenhood_boost_volume=vzv_hood_vol,
            ui_controllers=ui_map,
            co2_sensors=sens_map,
            alfa_controllers=alfa_map,
            external_sensors=ext_sensors,
            external_buttons=ext_buttons,
            coolbreeze_inverter=cb_inverter,
        )

    @staticmethod
    def _slot_has_live_data(regs: Sequence[int]) -> bool:
        """Return True if a probed UI/CO2/ALFA register block holds a real connected device."""
        if len(regs) < 5:
            return False
        mb_addr, _opts, co2_raw, temp_raw, humi_raw = regs[0], regs[1], regs[2], regs[3], regs[4]
        if mb_addr not in (0, 0xFFFF):
            return True
        if co2_raw not in (0, 0xFFFF):
            return True
        return temp_raw not in (0, 0xFFFF) and humi_raw not in (0, 0xFFFF)

    async def _safe_read_int16_tenth_hr(self, address: int) -> float | None:
        """Read a single signed 0.1°C temperature correction holding register safely."""
        try:
            regs = await self.client.async_read_holding_registers(address, 1)
            return round(decode_int16(regs[0]) / 10.0, 1)
        except ModbusExceptionError:
            return None

    async def _async_poll_coolbreeze_inverter(self) -> CoolBreezeInverterState | None:
        """Poll optional direct UTI-INV-485(E) module without failing main Futura poll."""
        if self.coolbreeze_client is None:
            return None
        try:
            ir_regs = await self.coolbreeze_client.async_read_input_registers(*UTI_IR_BLOCK)
            ctrl_regs: list[int] | None = None
            try:
                ctrl_regs = await self.coolbreeze_client.async_read_holding_registers(
                    *UTI_HR_CONTROL_BLOCK
                )
            except ModbusExceptionError:
                ctrl_regs = None

            if self._uti_cfg_regs is None:
                try:
                    # UTI-INV-485 spec requires reading HR 16..31 as a single 16-register block
                    self._uti_cfg_regs = (
                        await self.coolbreeze_client.async_read_holding_registers(
                            *UTI_HR_CONFIG_BLOCK
                        )
                    )
                except ModbusExceptionError:
                    self._uti_cfg_regs = []

            return decode_uti_inverter(
                ir_regs,
                ctrl_regs=ctrl_regs,
                cfg_regs=self._uti_cfg_regs if len(self._uti_cfg_regs) >= 16 else None,
            )
        except ModbusError as err:
            _LOGGER.warning("Direct CoolBreeze UTI-INV-485 poll failed: %s", err)
            return None
        finally:
            if self.close_after_poll:
                await self.coolbreeze_client.async_close()

    async def _async_update_data(self) -> FuturaData:
        """DataUpdateCoordinator polling entrypoint."""
        try:
            return await self.async_fetch_snapshot()
        except ModbusError as err:
            raise UpdateFailed(f"Jablotron Futura Modbus poll failed: {err}") from err

    async def _async_ensure_access_code(self) -> None:
        """Write optional Modbus user access code (HR 900) if configured and stale or reconnected."""
        if self.access_code is None:
            return
        if not self.client.is_connected:
            self._last_auth_ts = None
        now = time.monotonic()
        if (
            self._last_auth_ts is not None
            and now - self._last_auth_ts < _ACCESS_CODE_REFRESH_INTERVAL_S
        ):
            return
        await self.client.async_write_register(HR_ACCESS_CODE, self.access_code)
        self._last_auth_ts = now

    async def async_write_register(
        self,
        address: int,
        value: int,
        *,
        optimistic: Callable[[FuturaData], None] | None = None,
        refresh_delay: float = DEFAULT_POST_WRITE_REFRESH_DELAY,
    ) -> None:
        """Write a single holding register (FC 06) with optimistic UI update and refresh."""
        try:
            await self._async_ensure_access_code()
            await self.client.async_write_register(address, value)
        except ModbusError as err:
            self._last_auth_ts = None
            raise HomeAssistantError(
                f"Failed to write Futura holding register {address}: {err}"
            ) from err
        finally:
            if self.close_after_poll:
                await self.client.async_close()
                self._last_auth_ts = None

        self._apply_optimistic(optimistic)
        self._schedule_post_write_refresh(delay=refresh_delay)

    async def async_write_registers(
        self,
        address: int,
        values: Sequence[int],
        *,
        optimistic: Callable[[FuturaData], None] | None = None,
        refresh_delay: float = DEFAULT_POST_WRITE_REFRESH_DELAY,
    ) -> None:
        """Write contiguous holding registers atomically (FC 16) with optimistic UI update."""
        try:
            await self._async_ensure_access_code()
            await self.client.async_write_registers(address, values)
        except ModbusError as err:
            self._last_auth_ts = None
            raise HomeAssistantError(
                f"Failed to write Futura holding registers {address}..{address + len(values) - 1}: {err}"
            ) from err
        finally:
            if self.close_after_poll:
                await self.client.async_close()
                self._last_auth_ts = None

        self._apply_optimistic(optimistic)
        self._schedule_post_write_refresh(delay=refresh_delay)

    async def async_write_away(self, begin_ts: int, end_ts: int) -> None:
        """Write `func_away_begin` (HR 6-7) and `func_away_end` (HR 8-9) atomically via FC 16."""
        w_begin = encode_uint32(begin_ts, self.resolved_word_order)
        w_end = encode_uint32(end_ts, self.resolved_word_order)

        def _opt(data: FuturaData) -> None:
            data.away_begin_ts = begin_ts
            data.away_end_ts = end_ts

        await self.async_write_registers(
            HR_AWAY_BEGIN, [w_begin[0], w_begin[1], w_end[0], w_end[1]], optimistic=_opt
        )

    async def async_write_external_sensor(
        self,
        slot: int,
        *,
        present: bool = True,
        temperature_c: float | None = None,
        humidity_pct: int | None = None,
        co2_ppm: int | None = None,
        floor_temperature_c: float | None = None,
    ) -> None:
        """Write all 6 holding registers of External Virtual Sensor slot 1..8 via FC 16."""
        if not 1 <= slot <= 8:
            raise HomeAssistantError(f"External sensor slot must be 1..8, got {slot}")
        base = HR_EXT_SENS_BASE + (slot - 1) * HR_EXT_SENS_STRIDE
        regs = encode_external_sensor(
            present=present,
            temperature_c=temperature_c,
            humidity_pct=humidity_pct,
            co2_ppm=co2_ppm,
            floor_temperature_c=floor_temperature_c,
        )

        def _opt(data: FuturaData) -> None:
            if slot in data.external_sensors:
                data.external_sensors[slot] = decode_external_sensor(slot, regs)

        await self.async_write_registers(base, regs, optimistic=_opt)

    async def async_write_external_button(
        self,
        slot: int,
        *,
        present: bool = True,
        mode: int = 0,
        timer_s: int = 1800,
        active: bool = True,
    ) -> None:
        """Write all 4 holding registers of External Virtual Button slot 1..8 via FC 16."""
        if not 1 <= slot <= 8:
            raise HomeAssistantError(f"External button slot must be 1..8, got {slot}")
        base = HR_EXT_BTN_BASE + (slot - 1) * HR_EXT_BTN_STRIDE
        clamped_tm = max(0, min(MAX_EXT_BTN_DURATION, int(timer_s)))
        clamped_mode = 1 if int(mode) else 0
        regs = [1 if present else 0, clamped_mode, clamped_tm, 1 if active else 0]

        def _opt(data: FuturaData) -> None:
            if slot in data.external_buttons:
                data.external_buttons[slot] = decode_external_button(slot, regs)

        await self.async_write_registers(base, regs, optimistic=_opt)

    async def async_write_coolbreeze_register(
        self,
        address: int,
        value: int,
        *,
        optimistic: Callable[[FuturaData], None] | None = None,
    ) -> None:
        """Write a holding register directly to optional UTI-INV-485(E) module."""
        if self.coolbreeze_client is None:
            raise HomeAssistantError("Direct CoolBreeze UTI-INV-485 connection is not configured")
        if not self.coolbreeze_allow_control:
            raise HomeAssistantError(
                "Direct CoolBreeze UTI-INV-485 write control is disabled in integration options"
            )
        try:
            await self.coolbreeze_client.async_write_register(address, value)
        except ModbusError as err:
            raise HomeAssistantError(
                f"Failed to write CoolBreeze UTI-INV-485 register {address}: {err}"
            ) from err
        finally:
            if self.close_after_poll:
                await self.coolbreeze_client.async_close()

        self._apply_optimistic(optimistic)
        self._schedule_post_write_refresh(delay=DEFAULT_POST_WRITE_REFRESH_DELAY)

    def _apply_optimistic(
        self, optimistic: Callable[[FuturaData], None] | None
    ) -> None:
        """Clone coordinator snapshot, mutate optimistically, and push to listeners."""
        if optimistic is None or self.data is None:
            return
        updated = copy.deepcopy(self.data)
        optimistic(updated)
        self.async_set_updated_data(updated)

    def _schedule_post_write_refresh(self, *, delay: float) -> None:
        """Schedule a debounced verification poll shortly after a write command."""
        if self._pending_refresh_task and not self._pending_refresh_task.done():
            self._pending_refresh_task.cancel()

        async def _do_refresh() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                fresh = await self.async_fetch_snapshot()
                self.async_set_updated_data(fresh)
            except asyncio.CancelledError:
                return
            except ModbusError as err:
                _LOGGER.debug("Post-write verification poll failed: %s", err)
            finally:
                if self._pending_refresh_task is asyncio.current_task():
                    self._pending_refresh_task = None

        self._pending_refresh_task = self.hass.async_create_task(_do_refresh())

    async def async_shutdown_clients(self) -> None:
        """Cancel pending refresh tasks and close TCP sockets cleanly on unload."""
        task = self._pending_refresh_task
        self._pending_refresh_task = None
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await self.client.async_close()
        self._last_auth_ts = None
        if self.coolbreeze_client is not None:
            await self.coolbreeze_client.async_close()


type FuturaConfigEntry = ConfigEntry[FuturaCoordinator]
