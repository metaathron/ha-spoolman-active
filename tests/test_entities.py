"""Tests for small entity-level behaviour."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.spoolman_active_spool.const import DOMAIN
from custom_components.spoolman_active_spool.image import SpoolQrImage
from custom_components.spoolman_active_spool.sensor import _coerce_mirrored_value


def test_coerce_timestamp_to_datetime() -> None:
    """ISO strings of timestamp sensors become real datetimes."""
    value = _coerce_mirrored_value(
        "2026-12-01T10:00:00+00:00", SensorDeviceClass.TIMESTAMP
    )
    assert value.year == 2026
    assert value.tzinfo is not None


def test_coerce_naive_timestamp_gets_a_timezone() -> None:
    """Older Spoolman versions publish timestamps without a timezone."""
    value = _coerce_mirrored_value("2026-12-01T10:00:00", SensorDeviceClass.TIMESTAMP)
    assert value.tzinfo is not None


def test_coerce_date_to_date() -> None:
    value = _coerce_mirrored_value("2026-12-01", SensorDeviceClass.DATE)
    assert (value.year, value.month, value.day) == (2026, 12, 1)


def test_coerce_plain_value_is_untouched() -> None:
    assert _coerce_mirrored_value("PLA", None) == "PLA"


def test_coerce_malformed_timestamp_falls_back_to_raw() -> None:
    assert _coerce_mirrored_value("nonsense", SensorDeviceClass.TIMESTAMP) == "nonsense"


async def test_qr_image_exposes_url_attribute(hass: HomeAssistant) -> None:
    """The QR image carries the encoded address as a `url` attribute."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "spool_5")},
    )
    url = "http://ha.local:8123/api/webhook/abcdefgh?spool_id=5"

    with patch(
        "custom_components.spoolman_active_spool.image._generate_qr_svg",
        side_effect=AssertionError("drawn too early"),
    ):
        image = SpoolQrImage(hass, entry, device, 5, url)
    image.hass = hass

    assert image.extra_state_attributes == {"url": url}
    assert b"<svg" in await image.async_image()
