"""Diagnostics for Fitatu."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_EMAIL,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
)
from .coordinator import FitatuConfigEntry

TO_REDACT = {
    CONF_ACCESS_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_EMAIL,
    CONF_USER_ID,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FitatuConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry with tokens and identifiers redacted."""
    coordinator = entry.runtime_data.coordinator
    client = entry.runtime_data.client
    data = coordinator.data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "auth": client.token_metadata(),
        "last_update_success": coordinator.last_update_success,
        "today": None
        if data is None
        else {
            "date": data.day.isoformat(),
            "item_count": data.raw.get("item_count"),
            "totals": data.raw.get("totals"),
            "targets": data.raw.get("targets"),
            "water_ml": data.raw.get("water_ml"),
        },
    }
