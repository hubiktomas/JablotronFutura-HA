"""Config, Reconfigure, and Options flows for Jablotron Futura.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_ACCESS_CODE,
    CONF_ALLOW_RAW_WRITES,
    CONF_CLEAR_ACCESS_CODE,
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
    FUTURA_EXPECTED_DEVICE_ID,
    MAX_BOOST_DURATION,
    MAX_CIRCULATION_DURATION,
    MAX_NIGHT_DURATION,
    MAX_OVERPRESSURE_DURATION,
    MAX_PARTY_DURATION,
    MIN_SCAN_INTERVAL,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
    WORD_ORDER_AUTO,
    WORD_ORDER_BIG,
    WORD_ORDER_LITTLE,
)
from .modbus import AsyncModbusClient, ModbusError, ModbusExceptionError
from .registers import (
    IR_BLOCK_BUS,
    IR_BLOCK_SYSTEM,
    IR_FALLBACK_SYSTEM,
    UTI_IR_BLOCK,
    FuturaDeviceInfo,
    decode_device_info,
    detect_word_order,
)

_LOGGER = logging.getLogger(__name__)
_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")


def _validate_host(raw: Any) -> str:
    """Validate an IPv4/IPv6 address or hostname without URL schemes, brackets, or control chars."""
    text = str(raw or "").strip()
    if (
        not text
        or "://" in text
        or "/" in text
        or "[" in text
        or "]" in text
        or any(ch.isspace() or ord(ch) < 32 for ch in text)
        or not _HOST_RE.match(text)
    ):
        raise ValueError("invalid_host")
    return text


def _parse_access_code(raw: Any) -> int | None:
    """Parse optional uint16 access code from form input."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = int(text, 10)
    except ValueError as err:
        raise ValueError("invalid_access_code") from err
    if not 0 <= val <= 65535:
        raise ValueError("invalid_access_code")
    return val


async def _async_probe_futura(
    host: str, port: int, unit_id: int, request_timeout: float
) -> tuple[FuturaDeviceInfo, bool]:
    """Connect to a Jablotron Futura Modbus TCP server and read system info.

    Falls back to atomic sub-blocks if a firmware rejects the contiguous 0..21 block
    (e.g. unmapped unused register 10-11). Returns (device_info, has_device_id).
    """
    client = AsyncModbusClient(
        host=host.strip(),
        port=int(port),
        unit_id=int(unit_id),
        protocol=PROTOCOL_TCP,
        timeout=float(request_timeout),
    )
    try:
        has_device_id = True
        try:
            sys_regs = await client.async_read_input_registers(*IR_BLOCK_SYSTEM)
        except ModbusExceptionError as err:
            if err.exception_code != 0x02:
                raise
            sys_map: dict[int, int] = {}
            for sub_start, sub_count in IR_FALLBACK_SYSTEM:
                try:
                    sub_regs = await client.async_read_input_registers(sub_start, sub_count)
                    for idx, val in enumerate(sub_regs):
                        sys_map[sub_start + idx] = val
                except ModbusExceptionError as sub_err:
                    if sub_err.exception_code != 0x02:
                        raise
            if 14 not in sys_map:
                raise
            has_device_id = 0 in sys_map
            sys_regs = [sys_map.get(a, 0) for a in range(22)]

        try:
            bus_regs = await client.async_read_input_registers(*IR_BLOCK_BUS)
        except ModbusError:
            bus_regs = None
        word_order = detect_word_order(sys_regs, bus_regs)
        return decode_device_info(sys_regs, word_order), has_device_id
    finally:
        await client.async_close()


async def _async_probe_coolbreeze(
    host: str, port: int, unit_id: int, protocol: str, request_timeout: float
) -> None:
    """Verify optional direct CoolBreeze UTI-INV-485(E) Modbus reachability."""
    client = AsyncModbusClient(
        host=host.strip(),
        port=int(port),
        unit_id=int(unit_id),
        protocol=protocol,
        timeout=float(request_timeout),
    )
    try:
        await client.async_read_input_registers(*UTI_IR_BLOCK)
    finally:
        await client.async_close()


def _build_unique_id(
    info: FuturaDeviceInfo, host: str, port: int, unit_id: int
) -> tuple[str, bool]:
    """Derive a unique ID and return (unique_id, is_hardware_stable)."""
    if info.mac_address and info.mac_address != "00:00:00:00:00:00":
        return (format_mac(info.mac_address), True)
    if info.serial_number:
        return (f"futura_sn_{info.serial_number}", True)
    return (f"futura_{host.strip().lower()}_{port}_{unit_id}", False)


def _user_schema(
    defaults: dict[str, Any] | None = None, *, is_reconfigure: bool = False
) -> vol.Schema:
    """Build schema for Futura Modbus TCP connection / reconfigure step.

    Never pre-fills stored `access_code` into the frontend form on reconfigure.
    """
    d = defaults or {}
    fields: dict[Any, Any] = {
        vol.Required(CONF_HOST, default=d.get(CONF_HOST, "")): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT)
        ),
        vol.Required(CONF_PORT, default=d.get(CONF_PORT, DEFAULT_PORT)): NumberSelector(
            NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(
            CONF_UNIT_ID, default=d.get(CONF_UNIT_ID, DEFAULT_UNIT_ID)
        ): NumberSelector(
            NumberSelectorConfig(min=1, max=247, step=1, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(
            CONF_TIMEOUT, default=d.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)
        ): NumberSelector(
            NumberSelectorConfig(min=1, max=30, step=0.5, mode=NumberSelectorMode.BOX)
        ),
        vol.Optional(
            CONF_ACCESS_CODE,
            default="" if is_reconfigure else str(d.get(CONF_ACCESS_CODE) or ""),
        ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    }
    if is_reconfigure:
        fields[
            vol.Required(
                CONF_CLEAR_ACCESS_CODE,
                default=bool(d.get(CONF_CLEAR_ACCESS_CODE, False)),
            )
        ] = BooleanSelector()
    fields[
        vol.Required(
            CONF_COOLBREEZE_ENABLED,
            default=bool(d.get(CONF_COOLBREEZE_ENABLED, False)),
        )
    ] = BooleanSelector()
    return vol.Schema(fields)


def _coolbreeze_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Build schema for optional direct CoolBreeze UTI-INV-485(E) connection step."""
    d = defaults or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_COOLBREEZE_HOST, default=d.get(CONF_COOLBREEZE_HOST, "")
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
            vol.Required(
                CONF_COOLBREEZE_PORT,
                default=d.get(CONF_COOLBREEZE_PORT, DEFAULT_COOLBREEZE_PORT),
            ): NumberSelector(
                NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
            ),
            vol.Required(
                CONF_COOLBREEZE_UNIT_ID,
                default=d.get(CONF_COOLBREEZE_UNIT_ID, DEFAULT_COOLBREEZE_UNIT_ID),
            ): NumberSelector(
                NumberSelectorConfig(min=1, max=247, step=1, mode=NumberSelectorMode.BOX)
            ),
            vol.Required(
                CONF_COOLBREEZE_PROTOCOL,
                default=d.get(CONF_COOLBREEZE_PROTOCOL, DEFAULT_COOLBREEZE_PROTOCOL),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[PROTOCOL_TCP, PROTOCOL_RTU_OVER_TCP],
                    translation_key="coolbreeze_protocol",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_COOLBREEZE_ALLOW_CONTROL,
                default=bool(
                    d.get(CONF_COOLBREEZE_ALLOW_CONTROL, DEFAULT_COOLBREEZE_ALLOW_CONTROL)
                ),
            ): BooleanSelector(),
        }
    )


class JablotronFuturaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config and reconfigure flows for Jablotron Futura."""

    VERSION = 1

    def __init__(self) -> None:
        self._pending_data: dict[str, Any] = {}
        self._pending_title: str = "Jablotron Futura"
        self._reconfiguring: bool = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the OptionsFlow handler."""
        return JablotronFuturaOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Connect to Jablotron Futura over Modbus TCP."""
        errors: dict[str, str] = {}
        if user_input is not None:
            port = int(user_input[CONF_PORT])
            unit_id = int(user_input[CONF_UNIT_ID])
            timeout = float(user_input[CONF_TIMEOUT])
            coolbreeze_enabled = bool(user_input.get(CONF_COOLBREEZE_ENABLED, False))
            host = ""
            access_code: int | None = None

            try:
                host = _validate_host(user_input.get(CONF_HOST))
            except ValueError:
                errors[CONF_HOST] = "invalid_host"

            if not errors:
                try:
                    access_code = _parse_access_code(user_input.get(CONF_ACCESS_CODE))
                except ValueError:
                    errors[CONF_ACCESS_CODE] = "invalid_access_code"

            if not errors:
                try:
                    dev_info, has_device_id = await _async_probe_futura(
                        host, port, unit_id, timeout
                    )
                except ModbusError as err:
                    _LOGGER.warning(
                        "Cannot connect to Jablotron Futura at %s:%d: %s", host, port, err
                    )
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error probing Jablotron Futura")
                    errors["base"] = "unknown"
                else:
                    if has_device_id and dev_info.device_id != FUTURA_EXPECTED_DEVICE_ID:
                        _LOGGER.warning(
                            "Unexpected fact_device_id=%s at %s:%d (expected %d)",
                            dev_info.device_id,
                            host,
                            port,
                            FUTURA_EXPECTED_DEVICE_ID,
                        )
                        errors["base"] = "not_futura"
                    else:
                        unique_id, _ = _build_unique_id(dev_info, host, port, unit_id)
                        await self.async_set_unique_id(unique_id)
                        self._abort_if_unique_id_configured()

                        self._pending_data = {
                            CONF_HOST: host,
                            CONF_PORT: port,
                            CONF_UNIT_ID: unit_id,
                            CONF_TIMEOUT: timeout,
                            CONF_ACCESS_CODE: access_code,
                            CONF_COOLBREEZE_ENABLED: coolbreeze_enabled,
                        }
                        self._pending_title = f"Jablotron {dev_info.model_name}"
                        if coolbreeze_enabled:
                            return await self.async_step_coolbreeze()
                        return self.async_create_entry(
                            title=self._pending_title, data=self._pending_data
                        )

        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input),
            errors=errors,
        )

    def _finish_reconfigure(
        self, entry: ConfigEntry, **update_kwargs: Any
    ) -> ConfigFlowResult:
        """Update config entry on reconfigure and recover unloaded entries with one reload."""
        has_listeners = bool(getattr(entry, "update_listeners", None))
        result = self.async_update_and_abort(entry, **update_kwargs)
        if not has_listeners and self.hass is not None:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return result

    async def async_step_coolbreeze(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optional Step 2: Configure direct CoolBreeze UTI-INV-485(E) Modbus link."""
        errors: dict[str, str] = {}
        defaults = dict(self._pending_data)
        if self._reconfiguring:
            defaults.update(self._get_reconfigure_entry().data)
        if user_input is not None:
            defaults.update(user_input)
            cb_port = int(user_input[CONF_COOLBREEZE_PORT])
            cb_unit_id = int(user_input[CONF_COOLBREEZE_UNIT_ID])
            cb_protocol = str(user_input[CONF_COOLBREEZE_PROTOCOL])
            cb_allow_ctrl = bool(user_input.get(CONF_COOLBREEZE_ALLOW_CONTROL, False))
            timeout = float(self._pending_data.get(CONF_TIMEOUT, DEFAULT_TIMEOUT))
            cb_host = ""

            try:
                cb_host = _validate_host(user_input.get(CONF_COOLBREEZE_HOST))
            except ValueError:
                errors[CONF_COOLBREEZE_HOST] = "invalid_host"

            if not errors:
                try:
                    await _async_probe_coolbreeze(
                        cb_host, cb_port, cb_unit_id, cb_protocol, timeout
                    )
                except ModbusError as err:
                    _LOGGER.warning(
                        "Cannot connect to CoolBreeze UTI-INV-485 at %s:%d: %s",
                        cb_host,
                        cb_port,
                        err,
                    )
                    errors["base"] = "cannot_connect_coolbreeze"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error probing CoolBreeze UTI-INV-485")
                    errors["base"] = "unknown"

            if not errors:
                full_data = {
                    **self._pending_data,
                    CONF_COOLBREEZE_ENABLED: True,
                    CONF_COOLBREEZE_HOST: cb_host,
                    CONF_COOLBREEZE_PORT: cb_port,
                    CONF_COOLBREEZE_UNIT_ID: cb_unit_id,
                    CONF_COOLBREEZE_PROTOCOL: cb_protocol,
                    CONF_COOLBREEZE_ALLOW_CONTROL: cb_allow_ctrl,
                }
                if self._reconfiguring:
                    entry = self._get_reconfigure_entry()
                    update_kwargs: dict[str, Any] = {"data": full_data}
                    if getattr(self, "_reconfigure_upgrade_uid", None):
                        update_kwargs["unique_id"] = self._reconfigure_upgrade_uid
                    return self._finish_reconfigure(entry, **update_kwargs)
                return self.async_create_entry(title=self._pending_title, data=full_data)

        return self.async_show_form(
            step_id="coolbreeze",
            data_schema=_coolbreeze_schema(defaults),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reconfigure Futura host, port, unit ID, access code, or CoolBreeze bridge."""
        self._reconfiguring = True
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            port = int(user_input[CONF_PORT])
            unit_id = int(user_input[CONF_UNIT_ID])
            timeout = float(user_input[CONF_TIMEOUT])
            coolbreeze_enabled = bool(user_input.get(CONF_COOLBREEZE_ENABLED, False))
            clear_code = bool(user_input.get(CONF_CLEAR_ACCESS_CODE, False))
            host = ""
            access_code: int | None = entry.data.get(CONF_ACCESS_CODE)

            try:
                host = _validate_host(user_input.get(CONF_HOST))
            except ValueError:
                errors[CONF_HOST] = "invalid_host"

            if not errors:
                raw_code = str(user_input.get(CONF_ACCESS_CODE) or "").strip()
                if clear_code:
                    access_code = None
                elif raw_code:
                    try:
                        access_code = _parse_access_code(raw_code)
                    except ValueError:
                        errors[CONF_ACCESS_CODE] = "invalid_access_code"

            if not errors:
                try:
                    dev_info, has_device_id = await _async_probe_futura(
                        host, port, unit_id, timeout
                    )
                except ModbusError as err:
                    _LOGGER.warning("Reconfigure probe failed at %s:%d: %s", host, port, err)
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error during reconfigure")
                    errors["base"] = "unknown"
                else:
                    if has_device_id and dev_info.device_id != FUTURA_EXPECTED_DEVICE_ID:
                        errors["base"] = "not_futura"
                    else:
                        unique_id, hw_stable = _build_unique_id(dev_info, host, port, unit_id)
                        self._reconfigure_upgrade_uid: str | None = None
                        if hw_stable:
                            existing_uid = entry.unique_id or ""
                            if existing_uid.startswith("futura_"):
                                # Upgrade host-derived fallback unique_id to hardware MAC/serial
                                await self.async_set_unique_id(unique_id)
                                self._abort_if_unique_id_configured()
                                self._reconfigure_upgrade_uid = unique_id
                            else:
                                await self.async_set_unique_id(unique_id)
                                self._abort_if_unique_id_mismatch(reason="wrong_device")

                        self._pending_data = {
                            CONF_HOST: host,
                            CONF_PORT: port,
                            CONF_UNIT_ID: unit_id,
                            CONF_TIMEOUT: timeout,
                            CONF_ACCESS_CODE: access_code,
                            CONF_COOLBREEZE_ENABLED: coolbreeze_enabled,
                        }
                        if coolbreeze_enabled:
                            return await self.async_step_coolbreeze()
                        # Replace data wholesale to strip stale CONF_COOLBREEZE_* keys;
                        # _finish_reconfigure reloads exactly once (for both loaded & failed entries).
                        update_kwargs: dict[str, Any] = {"data": self._pending_data}
                        if self._reconfigure_upgrade_uid:
                            update_kwargs["unique_id"] = self._reconfigure_upgrade_uid
                        return self._finish_reconfigure(entry, **update_kwargs)

        defaults = dict(entry.data)
        defaults.pop(CONF_ACCESS_CODE, None)
        if user_input is not None:
            defaults.update({k: v for k, v in user_input.items() if k != CONF_ACCESS_CODE})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_user_schema(defaults, is_reconfigure=True),
            errors=errors,
        )


class JablotronFuturaOptionsFlow(OptionsFlow):
    """Runtime polling, word-order, preset durations, and VarioBreeze options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save integration options."""
        if user_input is not None:
            cleaned = {
                CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                CONF_WORD_ORDER: str(user_input[CONF_WORD_ORDER]),
                CONF_CLOSE_AFTER_POLL: bool(user_input[CONF_CLOSE_AFTER_POLL]),
                CONF_DEFAULT_BOOST_DURATION: int(user_input[CONF_DEFAULT_BOOST_DURATION]),
                CONF_DEFAULT_CIRCULATION_DURATION: int(
                    user_input[CONF_DEFAULT_CIRCULATION_DURATION]
                ),
                CONF_DEFAULT_OVERPRESSURE_DURATION: int(
                    user_input[CONF_DEFAULT_OVERPRESSURE_DURATION]
                ),
                CONF_DEFAULT_NIGHT_DURATION: int(user_input[CONF_DEFAULT_NIGHT_DURATION]),
                CONF_DEFAULT_PARTY_DURATION: int(user_input[CONF_DEFAULT_PARTY_DURATION]),
                CONF_EXTERNAL_BUTTONS_COUNT: int(user_input[CONF_EXTERNAL_BUTTONS_COUNT]),
                CONF_EXTERNAL_SENSORS_COUNT: int(user_input[CONF_EXTERNAL_SENSORS_COUNT]),
                CONF_ALLOW_RAW_WRITES: bool(
                    user_input.get(CONF_ALLOW_RAW_WRITES, DEFAULT_ALLOW_RAW_WRITES)
                ),
            }
            return self.async_create_entry(title="", data=cleaned)

        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=int(opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL, max=300, step=1, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_WORD_ORDER,
                    default=str(opts.get(CONF_WORD_ORDER, DEFAULT_WORD_ORDER)),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[WORD_ORDER_AUTO, WORD_ORDER_BIG, WORD_ORDER_LITTLE],
                        translation_key="word_order",
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_CLOSE_AFTER_POLL,
                    default=bool(opts.get(CONF_CLOSE_AFTER_POLL, DEFAULT_CLOSE_AFTER_POLL)),
                ): BooleanSelector(),
                vol.Required(
                    CONF_DEFAULT_BOOST_DURATION,
                    default=int(
                        opts.get(CONF_DEFAULT_BOOST_DURATION, DEFAULT_BOOST_DURATION)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=60, max=MAX_BOOST_DURATION, step=60, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_DEFAULT_CIRCULATION_DURATION,
                    default=int(
                        opts.get(
                            CONF_DEFAULT_CIRCULATION_DURATION, DEFAULT_CIRCULATION_DURATION
                        )
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=60,
                        max=MAX_CIRCULATION_DURATION,
                        step=60,
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_DEFAULT_OVERPRESSURE_DURATION,
                    default=int(
                        opts.get(
                            CONF_DEFAULT_OVERPRESSURE_DURATION,
                            DEFAULT_OVERPRESSURE_DURATION,
                        )
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=60,
                        max=MAX_OVERPRESSURE_DURATION,
                        step=60,
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_DEFAULT_NIGHT_DURATION,
                    default=int(
                        opts.get(CONF_DEFAULT_NIGHT_DURATION, DEFAULT_NIGHT_DURATION)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=60, max=MAX_NIGHT_DURATION, step=60, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_DEFAULT_PARTY_DURATION,
                    default=int(
                        opts.get(CONF_DEFAULT_PARTY_DURATION, DEFAULT_PARTY_DURATION)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=60, max=MAX_PARTY_DURATION, step=60, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_EXTERNAL_BUTTONS_COUNT,
                    default=int(
                        opts.get(CONF_EXTERNAL_BUTTONS_COUNT, DEFAULT_EXTERNAL_BUTTONS_COUNT)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=8, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_EXTERNAL_SENSORS_COUNT,
                    default=int(
                        opts.get(CONF_EXTERNAL_SENSORS_COUNT, DEFAULT_EXTERNAL_SENSORS_COUNT)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=8, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_ALLOW_RAW_WRITES,
                    default=bool(opts.get(CONF_ALLOW_RAW_WRITES, DEFAULT_ALLOW_RAW_WRITES)),
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
