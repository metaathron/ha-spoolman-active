"""Image platform for Spoolman Active Spool (Moonraker) - QR codes.

Only set up by the webhook hub entry. For every existing (and later added)
Spoolman spool device, creates a QR-code image entity encoding the URL
that sets that spool active via the hub's webhook. Also creates one
spool-independent QR code that opens the "remove active spool" picker
(same URL, without a spool_id). The QR content never changes for a given
spool + webhook_id + base_url, so it is rendered when somebody first looks
at it and then cached - no polling.
"""

from __future__ import annotations

from functools import lru_cache
import io
import logging

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntry, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
import qrcode
import qrcode.image.svg

from .spoolman_registry import (
    iter_devices,
    printer_device_identifier,
    spool_id_from_device,
)
from .texts import text
from .webhook_hub import spool_qr_url, webhook_full_url

_LOGGER = logging.getLogger(__name__)

CONTENT_TYPE = "image/svg+xml"

# Static, cached images - no limit on parallel updates.
PARALLEL_UPDATES = 0


@lru_cache(maxsize=256)
def _generate_qr_svg(url: str) -> bytes:
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathFillImage)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    dev_reg = dr.async_get(hass)
    known_device_ids: set[str] = set()
    warned_no_url = False

    def _build(device: DeviceEntry) -> SpoolQrImage | None:
        nonlocal warned_no_url
        spool_id = spool_id_from_device(device)
        if spool_id is None:
            return None
        url = spool_qr_url(hass, entry, spool_id)
        if url is None:
            if not warned_no_url:
                warned_no_url = True
                _LOGGER.warning(
                    "Spoolman Active Spool: no base URL available for QR codes - "
                    "set one manually on the webhook hub, or configure Home "
                    "Assistant's URL under Settings > System > Network"
                )
            return None
        known_device_ids.add(device.id)
        return SpoolQrImage(hass, entry, device, spool_id, url)

    initial = [
        entity
        for device in iter_devices(dev_reg)
        if (entity := _build(device)) is not None
    ]

    remove_url = webhook_full_url(hass, entry)
    if remove_url is not None:
        initial.append(RemoveActiveSpoolQrImage(hass, entry, remove_url))
    elif not warned_no_url:
        warned_no_url = True
        _LOGGER.warning(
            "Spoolman Active Spool: no base URL available for QR codes - "
            "set one manually on the webhook hub, or configure Home "
            "Assistant's URL under Settings > System > Network"
        )

    if initial:
        async_add_entities(initial)

    @callback
    def _handle_device_registry_update(event: Event) -> None:
        if event.data.get("action") != "create":
            return
        device = dev_reg.async_get(event.data["device_id"])
        if device is None:
            return
        entity = _build(device)
        if entity is not None:
            async_add_entities([entity])

    entry.async_on_unload(
        hass.bus.async_listen(
            dr.EVENT_DEVICE_REGISTRY_UPDATED, _handle_device_registry_update
        )
    )


class SpoolQrImage(ImageEntity):
    """A QR code linking to "set this spool active" for one physical spool."""

    _attr_has_entity_name = True
    _attr_translation_key = "spool_qr"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        device: DeviceEntry,
        spool_id: int,
        url: str,
    ) -> None:
        super().__init__(hass)
        self._attr_unique_id = f"{entry.entry_id}_spool_{spool_id}_qr"
        self.entity_id = f"image.spoolman_spool_{spool_id}_qr_code"
        # Show up on the Spoolman integration's own spool device without
        # owning/creating a device ourselves (see SetActiveSpoolButton).
        self.device_entry = device
        self._attr_content_type = CONTENT_TYPE
        self._attr_image_last_updated = dt_util.utcnow()
        # The full URL the QR code encodes, for copy/paste, NFC tags or
        # automations.
        self._attr_extra_state_attributes = {"url": url}
        self._url = url

    def image(self) -> bytes:
        """Draw the QR code. Home Assistant calls this outside the event loop."""
        return _generate_qr_svg(self._url)


class RemoveActiveSpoolQrImage(ImageEntity):
    """A QR code linking to the "remove active spool" picker - not tied to
    any one spool, since it lets you pick which printer to clear."""

    _attr_has_entity_name = True
    _attr_translation_key = "remove_qr"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, url: str) -> None:
        super().__init__(hass)
        self._attr_unique_id = f"{entry.entry_id}_remove_active_spool_qr"
        self.entity_id = "image.spoolman_qr_remove_active_spool"
        self._attr_device_info = DeviceInfo(
            identifiers={printer_device_identifier(entry.entry_id)},
            name=entry.title,
            manufacturer="Spoolman Active Spool (Moonraker)",
            model=text(hass, "hub_model"),
        )
        self._attr_content_type = CONTENT_TYPE
        self._attr_image_last_updated = dt_util.utcnow()
        # The full URL the QR code encodes, for copy/paste, NFC tags or
        # automations.
        self._attr_extra_state_attributes = {"url": url}
        self._url = url

    def image(self) -> bytes:
        """Draw the QR code. Home Assistant calls this outside the event loop."""
        return _generate_qr_svg(self._url)
