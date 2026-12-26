"""Tests of who may open the QR-code pages."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.spoolman_active_spool.const import (
    CONF_ENTRY_TYPE,
    CONF_LOCAL_ONLY,
    CONF_WEBHOOK_ID,
    DOMAIN,
    ENTRY_TYPE_HUB,
)

WEBHOOK = "/api/webhook/abcdefgh1234"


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
) -> None:
    """Both addresses refuse Home Assistant Cloud when limited to the network."""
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
