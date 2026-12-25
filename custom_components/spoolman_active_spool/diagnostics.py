"""Diagnostics for Spoolman Active Spool (Moonraker)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_API_KEY, CONF_ENTRY_TYPE, CONF_WEBHOOK_ID, ENTRY_TYPE_HUB
from .coordinator import ActiveSpoolConfigEntry

# The API key and the webhook id (which is effectively a secret URL
# component) must never end up in a shared diagnostics file.
TO_REDACT = {CONF_API_KEY, CONF_WEBHOOK_ID}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ActiveSpoolConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for one printer entry or the webhook hub."""
    result: dict[str, Any] = {"entry": async_redact_data(dict(entry.data), TO_REDACT)}
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
        return result

    coordinator = entry.runtime_data
    result["coordinator"] = {
        "last_update_success": coordinator.last_update_success,
        "tool_count": coordinator.tool_count,
        "lanes": coordinator.lanes,
        "data": coordinator.data,
    }
    return result
