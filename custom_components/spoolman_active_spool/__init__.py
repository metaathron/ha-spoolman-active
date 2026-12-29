"""The Spoolman Active Spool (Moonraker) integration.

Two kinds of config entry:

- printer: adds a "Nastav na <printer>" button to every Spoolman spool
  device, and a device of its own with mirrored active-spool sensors, a
  select dropdown and a "clear active spool" button (see coordinator.py,
  button.py, sensor.py, select.py).
- webhook_hub (single instance): registers the shared QR-code webhook and
  adds a QR-code image entity to every Spoolman spool device, plus a
  diagnostic sensor showing the webhook URL (see webhook_hub.py, image.py,
  sensor.py).
"""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import CONF_ENTRY_TYPE, ENTRY_TYPE_HUB, ENTRY_TYPE_PRINTER
from .coordinator import ActiveSpoolConfigEntry, ActiveSpoolCoordinator
from .spoolman_registry import printer_device_identifier, remove_legacy_spool_devices
from .texts import text
from .webhook_hub import (
    async_load_strings,
    async_register_spool_show_view,
    async_register_webhook,
)

PLATFORMS_PRINTER: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.SELECT,
]
PLATFORMS_HUB: list[Platform] = [Platform.IMAGE, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ActiveSpoolConfigEntry) -> bool:
    """Set up a config entry (one printer, or the webhook hub)."""
    entry_type = entry.data.get(CONF_ENTRY_TYPE, ENTRY_TYPE_PRINTER)

    if entry_type == ENTRY_TYPE_HUB:
        await async_load_strings(hass)
        await async_register_webhook(hass, entry)
        async_register_spool_show_view(hass)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_HUB)
        # Entities are registered by now - drop the empty per-spool devices
        # earlier versions created (see remove_legacy_spool_devices()).
        remove_legacy_spool_devices(hass, entry.entry_id)
        return True

    coordinator = ActiveSpoolCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    # Create the printer's own device up front (instead of leaving it to
    # whichever entity happens to be added first) so the per-toolhead
    # "Tool <n>" devices can point at it with via_device_id - the
    # replacement for the deprecated via_device identifier pair, which no
    # longer unambiguously names a device now that identifiers are only
    # unique per config entry.
    device_reg = dr.async_get(hass)
    identifier = printer_device_identifier(entry.entry_id)
    coordinator.previous_name = next(
        (
            device.name
            for device in dr.async_entries_for_config_entry(device_reg, entry.entry_id)
            if identifier in device.identifiers
        ),
        None,
    )
    printer_device = device_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={identifier},
        name=entry.title,
        manufacturer="Spoolman Active Spool (Moonraker)",
        model=text(hass, "printer_model"),
    )
    coordinator.printer_device_id = printer_device.id

    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_PRINTER)
    # Entities are registered by now - drop the empty per-spool devices
    # earlier versions created (see remove_legacy_spool_devices()).
    remove_legacy_spool_devices(hass, entry.entry_id)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: ActiveSpoolConfigEntry
) -> bool:
    """Unload a config entry."""
    entry_type = entry.data.get(CONF_ENTRY_TYPE, ENTRY_TYPE_PRINTER)
    platforms = PLATFORMS_HUB if entry_type == ENTRY_TYPE_HUB else PLATFORMS_PRINTER
    return await hass.config_entries.async_unload_platforms(entry, platforms)
