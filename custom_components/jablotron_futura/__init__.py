"""The Jablotron Futura Home Assistant integration.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ACTIVE,
    ATTR_ADDRESS,
    ATTR_CO2,
    ATTR_COUNT,
    ATTR_DURATION,
    ATTR_END,
    ATTR_ENTRY_ID,
    ATTR_FLOOR_TEMPERATURE,
    ATTR_HUMIDITY,
    ATTR_MODE,
    ATTR_PRESENT,
    ATTR_REGISTER_TYPE,
    ATTR_SLOT,
    ATTR_START,
    ATTR_TARGET,
    ATTR_TEMPERATURE,
    ATTR_VALUES,
    CONF_ACCESS_CODE,
    CONF_ALLOW_RAW_WRITES,
    CONF_CLOSE_AFTER_POLL,
    CONF_COOLBREEZE_ALLOW_CONTROL,
    CONF_COOLBREEZE_ENABLED,
    CONF_COOLBREEZE_HOST,
    CONF_COOLBREEZE_PORT,
    CONF_COOLBREEZE_PROTOCOL,
    CONF_COOLBREEZE_UNIT_ID,
    CONF_DEFAULT_BOOST_DURATION,
    CONF_DEFAULT_CIRCULATION_DURATION,
    CONF_DEFAULT_NIGHT_DURATION,
    CONF_DEFAULT_OVERPRESSURE_DURATION,
    CONF_DEFAULT_PARTY_DURATION,
    CONF_EXTERNAL_BUTTONS_COUNT,
    CONF_EXTERNAL_SENSORS_COUNT,
    CONF_HOST,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_TIMEOUT,
    CONF_UNIT_ID,
    CONF_WORD_ORDER,
    DEFAULT_ALLOW_RAW_WRITES,
    DEFAULT_BOOST_DURATION,
    DEFAULT_CIRCULATION_DURATION,
    DEFAULT_CLOSE_AFTER_POLL,
    DEFAULT_COOLBREEZE_ALLOW_CONTROL,
    DEFAULT_COOLBREEZE_PORT,
    DEFAULT_COOLBREEZE_PROTOCOL,
    DEFAULT_COOLBREEZE_UNIT_ID,
    DEFAULT_EXTERNAL_BUTTONS_COUNT,
    DEFAULT_EXTERNAL_SENSORS_COUNT,
    DEFAULT_NIGHT_DURATION,
    DEFAULT_OVERPRESSURE_DURATION,
    DEFAULT_PARTY_DURATION,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TIMEOUT,
    DEFAULT_UNIT_ID,
    DEFAULT_WORD_ORDER,
    DOMAIN,
    EXT_BTN_MODE_OPTION_TO_RAW,
    MANUFACTURER,
    MAX_EXT_BTN_DURATION,
    PLATFORMS,
    PROTOCOL_TCP,
    SERVICE_CLEAR_AWAY,
    SERVICE_READ_REGISTERS,
    SERVICE_REFRESH,
    SERVICE_SET_AWAY,
    SERVICE_SET_EXTERNAL_SENSOR,
    SERVICE_TRIGGER_EXTERNAL_BUTTON,
    SERVICE_WRITE_REGISTERS,
)
from .coordinator import FuturaConfigEntry, FuturaCoordinator, PresetDurations
from .entity import entry_stable_id
from .modbus import AsyncModbusClient, ModbusError
from .registers import HR_ACCESS_CODE, HR_AWAY_BEGIN, HR_AWAY_END

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_SERVICE_SET_AWAY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_START): cv.string,
        vol.Optional(ATTR_END): cv.string,
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

_SERVICE_CLEAR_AWAY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

def _round_int(value: float) -> int:
    """Round float sensor values cleanly to integer."""
    return int(round(value))


_SERVICE_SET_EXT_SENSOR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SLOT): vol.All(vol.Coerce(int), vol.Range(min=1, max=8)),
        vol.Optional(ATTR_PRESENT, default=True): cv.boolean,
        vol.Optional(ATTR_TEMPERATURE): vol.All(
            vol.Coerce(float), vol.Range(min=-20.0, max=100.0)
        ),
        vol.Optional(ATTR_HUMIDITY): vol.All(
            vol.Coerce(float), vol.Range(min=0.0, max=100.0), _round_int
        ),
        vol.Optional(ATTR_CO2): vol.All(
            vol.Coerce(float), vol.Range(min=0.0, max=10000.0), _round_int
        ),
        vol.Optional(ATTR_FLOOR_TEMPERATURE): vol.All(
            vol.Coerce(float), vol.Range(min=-20.0, max=100.0)
        ),
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

_SERVICE_TRIGGER_EXT_BTN_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SLOT): vol.All(vol.Coerce(int), vol.Range(min=1, max=8)),
        vol.Optional(ATTR_MODE, default="boost"): vol.In(["boost", "kitchen_hood"]),
        vol.Optional(ATTR_DURATION): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_EXT_BTN_DURATION)
        ),
        vol.Optional(ATTR_ACTIVE): cv.boolean,
        vol.Optional(ATTR_PRESENT, default=True): cv.boolean,
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

_SERVICE_READ_REGISTERS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ADDRESS): vol.All(vol.Coerce(int), vol.Range(min=0, max=65535)),
        vol.Optional(ATTR_COUNT, default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=125)),
        vol.Optional(ATTR_REGISTER_TYPE, default="input"): vol.In(["input", "holding"]),
        vol.Optional(ATTR_TARGET, default="futura"): vol.In(["futura", "coolbreeze"]),
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

_SERVICE_WRITE_REGISTERS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ADDRESS): vol.All(vol.Coerce(int), vol.Range(min=0, max=65535)),
        vol.Required(ATTR_VALUES): vol.All(
            cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=-32768, max=65535))]
        ),
        vol.Optional(ATTR_TARGET, default="futura"): vol.In(["futura", "coolbreeze"]),
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

_SERVICE_REFRESH_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)


_EPOCH_NAIVE = datetime(1970, 1, 1)


def _local_dt_to_futura_ts(local_dt: datetime) -> int:
    """Convert a local wall-clock datetime to Futura uint32 local-time seconds."""
    naive_local = local_dt.replace(tzinfo=None)
    ts = int((naive_local - _EPOCH_NAIVE).total_seconds())
    if not 1 <= ts <= 0xFFFFFFFF:
        raise ServiceValidationError(
            f"Away timestamp {local_dt.isoformat()} is outside Futura uint32 range (1970..2106)"
        )
    return ts


def _parse_local_unix_ts(raw: Any) -> int:
    """Parse an ISO-8601 datetime string or standard Unix epoch into Futura local-time seconds.

    FU_DOC_TCP_CS40.pdf specifies `func_away_begin` / `func_away_end` as
    'unix timestamp, local time, 0=off'. Timezone-aware ISO strings (including
    UTC `Z` or explicit offsets) and standard Unix epoch integers are converted
    to Home Assistant's configured local timezone; naive ISO strings are treated
    as Home Assistant local wall-clock time directly.
    """
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        epoch = int(raw)
        if not 1 <= epoch <= 0xFFFFFFFF:
            raise ServiceValidationError(
                "Away Unix timestamp must be between 1 and 4294967295"
            )
        local_dt = dt_util.as_local(datetime.fromtimestamp(epoch, tz=UTC))
        return _local_dt_to_futura_ts(local_dt)

    text = str(raw).strip()
    if text.isdigit():
        epoch = int(text)
        if not 1 <= epoch <= 0xFFFFFFFF:
            raise ServiceValidationError(
                "Away Unix timestamp must be between 1 and 4294967295"
            )
        local_dt = dt_util.as_local(datetime.fromtimestamp(epoch, tz=UTC))
        return _local_dt_to_futura_ts(local_dt)

    try:
        dt = datetime.fromisoformat(text)
    except ValueError as err:
        raise ServiceValidationError(
            f"Invalid datetime '{raw}'. Use ISO format such as '2026-12-30T08:00:00'."
        ) from err

    if dt.tzinfo is not None:
        return _local_dt_to_futura_ts(dt_util.as_local(dt))
    return _local_dt_to_futura_ts(dt)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up domain-level Jablotron Futura actions once."""
    _async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FuturaConfigEntry) -> bool:
    """Set up Jablotron Futura from a config entry."""
    data = entry.data
    opts = entry.options

    host: str = str(data[CONF_HOST])
    port: int = int(data.get(CONF_PORT, DEFAULT_PORT))
    unit_id: int = int(data.get(CONF_UNIT_ID, DEFAULT_UNIT_ID))
    timeout: float = float(data.get(CONF_TIMEOUT, DEFAULT_TIMEOUT))
    access_code_raw = data.get(CONF_ACCESS_CODE)
    access_code: int | None = int(access_code_raw) if access_code_raw is not None else None

    scan_interval = timedelta(
        seconds=int(opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    )
    word_order: str = str(opts.get(CONF_WORD_ORDER, DEFAULT_WORD_ORDER))
    close_after_poll: bool = bool(
        opts.get(CONF_CLOSE_AFTER_POLL, DEFAULT_CLOSE_AFTER_POLL)
    )
    ext_buttons_count: int = int(
        opts.get(CONF_EXTERNAL_BUTTONS_COUNT, DEFAULT_EXTERNAL_BUTTONS_COUNT)
    )
    ext_sensors_count: int = int(
        opts.get(CONF_EXTERNAL_SENSORS_COUNT, DEFAULT_EXTERNAL_SENSORS_COUNT)
    )
    allow_raw_writes: bool = bool(
        opts.get(CONF_ALLOW_RAW_WRITES, DEFAULT_ALLOW_RAW_WRITES)
    )
    preset_durations = PresetDurations(
        boost=int(opts.get(CONF_DEFAULT_BOOST_DURATION, DEFAULT_BOOST_DURATION)),
        circulation=int(
            opts.get(CONF_DEFAULT_CIRCULATION_DURATION, DEFAULT_CIRCULATION_DURATION)
        ),
        overpressure=int(
            opts.get(CONF_DEFAULT_OVERPRESSURE_DURATION, DEFAULT_OVERPRESSURE_DURATION)
        ),
        night=int(opts.get(CONF_DEFAULT_NIGHT_DURATION, DEFAULT_NIGHT_DURATION)),
        party=int(opts.get(CONF_DEFAULT_PARTY_DURATION, DEFAULT_PARTY_DURATION)),
    )

    client = AsyncModbusClient(
        host=host,
        port=port,
        unit_id=unit_id,
        protocol=PROTOCOL_TCP,
        timeout=timeout,
    )

    coolbreeze_client: AsyncModbusClient | None = None
    coolbreeze_allow_control = False
    if data.get(CONF_COOLBREEZE_ENABLED) and data.get(CONF_COOLBREEZE_HOST):
        coolbreeze_client = AsyncModbusClient(
            host=str(data[CONF_COOLBREEZE_HOST]),
            port=int(data.get(CONF_COOLBREEZE_PORT, DEFAULT_COOLBREEZE_PORT)),
            unit_id=int(data.get(CONF_COOLBREEZE_UNIT_ID, DEFAULT_COOLBREEZE_UNIT_ID)),
            protocol=str(data.get(CONF_COOLBREEZE_PROTOCOL, DEFAULT_COOLBREEZE_PROTOCOL)),
            timeout=timeout,
        )
        coolbreeze_allow_control = bool(
            data.get(CONF_COOLBREEZE_ALLOW_CONTROL, DEFAULT_COOLBREEZE_ALLOW_CONTROL)
        )

    coordinator = FuturaCoordinator(
        hass,
        entry,
        client,
        update_interval=scan_interval,
        word_order=word_order,
        close_after_poll=close_after_poll,
        access_code=access_code,
        external_buttons_count=ext_buttons_count,
        external_sensors_count=ext_sensors_count,
        allow_raw_writes=allow_raw_writes,
        preset_durations=preset_durations,
        coolbreeze_client=coolbreeze_client,
        coolbreeze_allow_control=coolbreeze_allow_control,
    )

    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        await coordinator.async_shutdown_clients()
        raise

    initial_data = coordinator.data
    if initial_data is None:
        await coordinator.async_shutdown_clients()
        raise ConfigEntryNotReady(
            f"Jablotron Futura at {host}:{port} returned no initial data"
        )
    entry.runtime_data = coordinator

    # Register hub device upfront so child sub-devices can reference its device_id
    # via modern `via_device_id` (avoiding deprecated `via_device` in HA 2026.8+).
    dev_reg = dr.async_get(hass)
    dev_info = initial_data.device_info
    hub_kwargs: dict[str, Any] = {
        "config_entry_id": entry.entry_id,
        "identifiers": {(DOMAIN, entry_stable_id(entry))},
        "name": entry.title or f"Jablotron {dev_info.model_name}",
        "manufacturer": MANUFACTURER,
        "model": dev_info.model_name,
        "sw_version": dev_info.fw_revision,
        "hw_version": dev_info.hw_revision,
        "serial_number": str(dev_info.serial_number) if dev_info.serial_number else None,
    }
    if dev_info.mac_address:
        hub_kwargs["connections"] = {(dr.CONNECTION_NETWORK_MAC, dev_info.mac_address)}
    hub_device = dev_reg.async_get_or_create(**hub_kwargs)
    coordinator.hub_device_id = hub_device.id

    _LOGGER.info(
        "Jablotron %s (FW %s, word_order=%s) connected: CoolBreeze=%s, VarioBreeze=%s, "
        "ALFA=%d, UI=%d, CO2=%d",
        initial_data.device_info.model_name,
        initial_data.device_info.fw_revision,
        initial_data.word_order,
        initial_data.connected_coolbreeze,
        initial_data.device_info.supports_variobreeze,
        len(initial_data.alfa_controllers),
        len(initial_data.ui_controllers),
        len(initial_data.co2_sensors),
    )

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await coordinator.async_shutdown_clients()
        raise
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    _async_register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FuturaConfigEntry) -> bool:
    """Unload Jablotron Futura config entry and release the single TCP socket."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_shutdown_clients()
    return unload_ok


async def _async_reload_entry(hass: HomeAssistant, entry: FuturaConfigEntry) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _resolve_entry(hass: HomeAssistant, entry_id: str | None) -> FuturaConfigEntry:
    """Resolve the target loaded config entry for a service call."""
    entries: list[FuturaConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("No loaded Jablotron Futura integration found")
    if entry_id:
        for entry in entries:
            if entry.entry_id == entry_id:
                return entry
        raise ServiceValidationError(
            f"Jablotron Futura config entry '{entry_id}' not found"
        )
    if len(entries) > 1:
        available = ", ".join(f"{e.title} ({e.entry_id})" for e in entries)
        raise ServiceValidationError(
            "Multiple Jablotron Futura units are configured; specify 'entry_id'. "
            f"Loaded entries: {available}"
        )
    return entries[0]


def _async_register_services(hass: HomeAssistant) -> None:
    """Register domain-level Jablotron Futura actions once."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_AWAY):
        return

    async def _handle_set_away(call: ServiceCall) -> None:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        now_local = dt_util.as_local(dt_util.now().replace(microsecond=0))
        now_ts = _local_dt_to_futura_ts(now_local)
        raw_start = call.data.get(ATTR_START)
        raw_end = call.data.get(ATTR_END)
        start_ts = now_ts if raw_start is None else _parse_local_unix_ts(raw_start)
        if raw_end is None:
            end_ts = start_ts + 7 * 24 * 3600
            if end_ts > 0xFFFFFFFF:
                raise ServiceValidationError(
                    "Default away end time exceeds Futura uint32 timestamp range"
                )
        else:
            end_ts = _parse_local_unix_ts(raw_end)
        if end_ts <= start_ts:
            raise ServiceValidationError("Away end time must be after start time")
        if end_ts <= now_ts:
            raise ServiceValidationError("Away end time must be in the future")
        await entry.runtime_data.async_write_away(start_ts, end_ts)

    async def _handle_clear_away(call: ServiceCall) -> None:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        await entry.runtime_data.async_write_away(0, 0)

    async def _handle_set_external_sensor(call: ServiceCall) -> None:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        temp_raw = call.data.get(ATTR_TEMPERATURE)
        floor_raw = call.data.get(ATTR_FLOOR_TEMPERATURE)
        humi_raw = call.data.get(ATTR_HUMIDITY)
        co2_raw = call.data.get(ATTR_CO2)

        temp_c: float | None = None
        if temp_raw is not None:
            temp_c = float(temp_raw)
            if not -20.0 <= temp_c <= 100.0:
                raise ServiceValidationError("External temperature must be between -20 and 100 °C")

        floor_c: float | None = None
        if floor_raw is not None:
            floor_c = float(floor_raw)
            if not -20.0 <= floor_c <= 100.0:
                raise ServiceValidationError(
                    "External floor temperature must be between -20 and 100 °C"
                )

        humi_pct: int | None = None
        if humi_raw is not None:
            humi_f = float(humi_raw)
            if not 0.0 <= humi_f <= 100.0:
                raise ServiceValidationError("External humidity must be between 0 and 100 %")
            humi_pct = int(round(humi_f))

        co2_ppm: int | None = None
        if co2_raw is not None:
            co2_f = float(co2_raw)
            if not 0.0 <= co2_f <= 10000.0:
                raise ServiceValidationError("External CO2 must be between 0 and 10000 ppm")
            co2_ppm = int(round(co2_f))

        await entry.runtime_data.async_write_external_sensor(
            int(call.data[ATTR_SLOT]),
            present=bool(call.data.get(ATTR_PRESENT, True)),
            temperature_c=temp_c,
            humidity_pct=humi_pct,
            co2_ppm=co2_ppm,
            floor_temperature_c=floor_c,
        )

    async def _handle_trigger_external_button(call: ServiceCall) -> None:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        coord = entry.runtime_data
        mode_str = str(call.data.get(ATTR_MODE, "boost"))
        mode_raw = EXT_BTN_MODE_OPTION_TO_RAW.get(mode_str, 0)
        has_duration = ATTR_DURATION in call.data
        has_active = ATTR_ACTIVE in call.data

        if has_duration:
            req_duration = max(0, int(call.data[ATTR_DURATION]))
            req_active = bool(call.data[ATTR_ACTIVE]) if has_active else (req_duration > 0)
            if req_active and req_duration > 0:
                # Timed countdown boost: Futura uses HR 402 > 0 with HR 403 = 0
                timer_s, active = req_duration, False
            elif req_active:
                # Continuous hold-ON boost (duration == 0, active == True): HR 403 = 1
                timer_s, active = 0, True
            else:
                # Deactivate (or explicit timer-only write when active=False & duration>0)
                timer_s, active = req_duration, False
        elif has_active:
            # Explicit level-triggered hold-ON / cancel: HR 402 = 0, HR 403 = 1/0
            timer_s, active = 0, bool(call.data[ATTR_ACTIVE])
        else:
            # Neither provided: start default timed boost countdown
            timer_s, active = coord.preset_durations.boost, False

        await coord.async_write_external_button(
            int(call.data[ATTR_SLOT]),
            present=bool(call.data.get(ATTR_PRESENT, True)),
            mode=mode_raw,
            timer_s=timer_s,
            active=active,
        )

    async def _handle_read_registers(call: ServiceCall) -> ServiceResponse:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        coord = entry.runtime_data
        target = str(call.data.get(ATTR_TARGET, "futura"))
        reg_type = str(call.data.get(ATTR_REGISTER_TYPE, "input"))
        addr = int(call.data[ATTR_ADDRESS])
        count = int(call.data.get(ATTR_COUNT, 1))
        if not 0 <= addr <= 65535 or not 1 <= count <= 125:
            raise HomeAssistantError(
                f"Invalid Modbus read range: address={addr} (0..65535), count={count} (1..125)"
            )

        if target == "coolbreeze":
            if coord.coolbreeze_client is None:
                raise HomeAssistantError("Direct CoolBreeze UTI-INV-485 is not configured")
            client = coord.coolbreeze_client
        else:
            client = coord.client

        try:
            vals = (
                await client.async_read_holding_registers(addr, count)
                if reg_type == "holding"
                else await client.async_read_input_registers(addr, count)
            )
        except ModbusError as err:
            raise HomeAssistantError(
                f"Failed to read {target} {reg_type} registers {addr}..{addr + count - 1}: {err}"
            ) from err
        finally:
            if coord.close_after_poll:
                await client.async_close()

        return {
            "target": target,
            "register_type": reg_type,
            "address": addr,
            "values": vals,
        }

    async def _handle_write_registers(call: ServiceCall) -> None:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        coord = entry.runtime_data
        target = str(call.data.get(ATTR_TARGET, "futura"))
        addr = int(call.data[ATTR_ADDRESS])
        values_input = call.data[ATTR_VALUES]
        if not isinstance(values_input, list):
            values_input = [values_input]
        raw_vals = [int(v) & 0xFFFF for v in values_input]
        if not raw_vals or len(raw_vals) > 123:
            raise HomeAssistantError("Register write count must be between 1 and 123")
        if not 0 <= addr <= 65535 or addr + len(raw_vals) - 1 > 65535:
            raise HomeAssistantError(f"Register write address out of range: {addr}")

        end_addr = addr + len(raw_vals) - 1
        if target == "coolbreeze":
            await coord.async_write_coolbreeze_registers(addr, raw_vals)
            return

        if not coord.allow_raw_writes:
            raise ServiceValidationError(
                "Raw Modbus register writes are disabled. Enable 'Allow raw Modbus register "
                "writes' in the integration options first."
            )

        # Safety guardrail: block authentication/password/service block HR 900..999
        if any(HR_ACCESS_CODE <= r <= 999 for r in range(addr, end_addr + 1)):
            raise ServiceValidationError(
                "Writing Futura authentication/password registers (HR 900..999) via raw "
                "service is blocked for safety."
            )

        # Guardrail: never split 32-bit away registers HR 6..7 or HR 8..9 across partial writes
        written_addrs = set(range(addr, end_addr + 1))
        for name, lo, hi in (
            ("func_away_begin", HR_AWAY_BEGIN, HR_AWAY_BEGIN + 1),
            ("func_away_end", HR_AWAY_END, HR_AWAY_END + 1),
        ):
            if (lo in written_addrs) ^ (hi in written_addrs):
                raise ServiceValidationError(
                    f"Partial write to 32-bit register {name} (HR {lo}..{hi}) is not allowed; "
                    "write both registers atomically or use the set_away action."
                )

        if len(raw_vals) == 1:
            await coord.async_write_register(addr, raw_vals[0])
        else:
            await coord.async_write_registers(addr, raw_vals)

    async def _handle_refresh(call: ServiceCall) -> None:
        entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID))
        await entry.runtime_data.async_request_refresh()

    hass.services.async_register(
        DOMAIN, SERVICE_SET_AWAY, _handle_set_away, schema=_SERVICE_SET_AWAY_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CLEAR_AWAY, _handle_clear_away, schema=_SERVICE_CLEAR_AWAY_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_EXTERNAL_SENSOR,
        _handle_set_external_sensor,
        schema=_SERVICE_SET_EXT_SENSOR_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_TRIGGER_EXTERNAL_BUTTON,
        _handle_trigger_external_button,
        schema=_SERVICE_TRIGGER_EXT_BTN_SCHEMA,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_READ_REGISTERS,
        _handle_read_registers,
        schema=_SERVICE_READ_REGISTERS_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_WRITE_REGISTERS,
        _handle_write_registers,
        schema=_SERVICE_WRITE_REGISTERS_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REFRESH, _handle_refresh, schema=_SERVICE_REFRESH_SCHEMA
    )
