"""Diagnostics support for Jablotron Futura.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_ACCESS_CODE, CONF_COOLBREEZE_HOST, CONF_HOST
from .coordinator import FuturaConfigEntry

TO_REDACT = {
    CONF_ACCESS_CODE,
    CONF_HOST,
    CONF_COOLBREEZE_HOST,
    "mac_address",
    "serial_number",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FuturaConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a Jablotron Futura config entry."""
    coord = entry.runtime_data
    snapshot = asdict(coord.data) if coord.data is not None else None

    return {
        "config_entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "polling": {
            "last_update_success": coord.last_update_success,
            "configured_word_order": coord.configured_word_order,
            "resolved_word_order": coord.resolved_word_order,
            "close_after_poll": coord.close_after_poll,
            "external_buttons_count": coord.external_buttons_count,
            "external_sensors_count": coord.external_sensors_count,
            "allow_raw_writes": coord.allow_raw_writes,
            "coolbreeze_direct_enabled": coord.coolbreeze_client is not None,
            "coolbreeze_allow_control": coord.coolbreeze_allow_control,
        },
        "futura_client_metrics": asdict(coord.client.metrics),
        "coolbreeze_client_metrics": (
            asdict(coord.coolbreeze_client.metrics)
            if coord.coolbreeze_client is not None
            else None
        ),
        "snapshot": async_redact_data(snapshot, TO_REDACT) if snapshot else None,
    }
