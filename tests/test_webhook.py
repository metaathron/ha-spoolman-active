"""Tests of who may open the QR-code pages."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.spoolman_active_spool import webhook_hub
from custom_components.spoolman_active_spool.const import (
    CONF_ENTRY_TYPE,
    CONF_LOCAL_ONLY,
    CONF_WEBHOOK_ID,
    DOMAIN,
    ENTRY_TYPE_HUB,
)

WEBHOOK = "/api/webhook/abcdefgh1234"


async def setup_hub(hass: HomeAssistant, *, local_only: bool = True) -> MockConfigEntry:
    """Set up the webhook hub."""
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ENTRY_TYPE: ENTRY_TYPE_HUB,
            CONF_WEBHOOK_ID: "abcdefgh1234",
            CONF_LOCAL_ONLY: local_only,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("path", [f"{WEBHOOK}?spool_id=5", f"{WEBHOOK}/spool/show/5"])
@pytest.mark.parametrize(
    ("local_only", "cloud", "served"),
    [
        (True, False, True),
        (True, True, False),
        (False, True, True),
    ],
)
async def test_local_only(
    hass: HomeAssistant,
    hass_client_no_auth,
    path: str,
    local_only: bool,
    cloud: bool,
    served: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Both addresses refuse Home Assistant Cloud when limited to the network."""
    await setup_hub(hass, local_only=local_only)
    client = await hass_client_no_auth()
    with (
        patch(
            "homeassistant.components.webhook.is_cloud_connection", return_value=cloud
        ),
        patch(
            "custom_components.spoolman_active_spool.webhook_hub.is_cloud_connection",
            return_value=cloud,
        ),
    ):
        response = await client.get(path)
    assert response.status == 200
    assert bool(await response.text()) is served
    # The address is all it takes to open the pages.
    logged = [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.")
    ]
    assert not [message for message in logged if "abcdefgh1234" in message]


async def test_translations_are_loaded_at_setup(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """Opening the page does not read files in the event loop."""
    webhook_hub._load_strings.cache_clear()
    await setup_hub(hass)
    client = await hass_client_no_auth()
    with patch("pathlib.Path.read_text", side_effect=OSError("blocking")):
        response = await client.get(f"{WEBHOOK}?spool_id=5")
        assert "No printer is configured." in await response.text()


async def test_disabled_hub_is_not_served(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """Disabling the hub turns both addresses off."""
    entry = await setup_hub(hass)
    client = await hass_client_no_auth()
    assert (await client.get(f"{WEBHOOK}/spool/show/5")).status == 200
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert (await client.get(f"{WEBHOOK}/spool/show/5")).status == 404


async def test_address_is_unknown(hass: HomeAssistant) -> None:
    """The sensor has no value instead of a sentence in one language."""
    with patch.object(webhook_hub, "get_url", side_effect=NoURLAvailableError):
        await setup_hub(hass)
    assert hass.states.get("sensor.spoolman_qr_webhook_url").state == STATE_UNKNOWN
