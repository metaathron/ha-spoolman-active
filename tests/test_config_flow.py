"""Tests for the config flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import aiohttp
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.spoolman_active_spool.const import (
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_ENTRY_TYPE,
    CONF_LOCAL_ONLY,
    CONF_MOONRAKER_URL,
    CONF_NAME,
    CONF_POLL_INTERVAL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
    DOMAIN,
    ENTRY_TYPE_PRINTER,
)

from .conftest import PRINTER_URL, client_response_error

VALIDATE = "custom_components.spoolman_active_spool.config_flow._validate_moonraker"
SETUP = "custom_components.spoolman_active_spool.async_setup_entry"

USER_INPUT = {
    CONF_NAME: "Voron",
    CONF_MOONRAKER_URL: f"{PRINTER_URL}/",
    CONF_VERIFY_SSL: True,
    CONF_POLL_INTERVAL: 15,
    CONF_API_KEY: " key ",
}


async def _start_printer_flow(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "printer"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "printer"
    return result["flow_id"]


async def test_printer_flow_creates_entry(hass: HomeAssistant) -> None:
    """A reachable printer creates an entry with a normalised URL."""
    flow_id = await _start_printer_flow(hass)
    with patch(VALIDATE, new=AsyncMock()), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Voron"
    assert result["data"] == {
        CONF_ENTRY_TYPE: ENTRY_TYPE_PRINTER,
        CONF_MOONRAKER_URL: PRINTER_URL,
        CONF_VERIFY_SSL: True,
        CONF_POLL_INTERVAL: 15,
        CONF_API_KEY: "key",
    }


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (aiohttp.ClientError("boom"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (client_response_error(500), "cannot_connect"),
        (client_response_error(401), "invalid_auth"),
        (client_response_error(403), "invalid_auth"),
        (RuntimeError("bug"), "unknown"),
    ],
)
async def test_printer_flow_errors_and_recovery(
    hass: HomeAssistant, error: Exception, expected: str
) -> None:
    """Connection problems are shown on the form and can be retried."""
    flow_id = await _start_printer_flow(hass)
    with patch(VALIDATE, new=AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    with patch(VALIDATE, new=AsyncMock()), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_printer_flow_rejects_duplicate(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """The same Moonraker URL cannot be added twice."""
    printer_entry.add_to_hass(hass)
    flow_id = await _start_printer_flow(hass)
    with patch(VALIDATE, new=AsyncMock()):
        result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_api_key(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """Reauthentication stores the new API key and reloads the entry."""
    printer_entry.add_to_hass(hass)
    result = await printer_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    with patch(VALIDATE, new=AsyncMock(side_effect=client_response_error(401))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: "wrong"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    with (
        patch(VALIDATE, new=AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: " new-key "}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert printer_entry.data[CONF_API_KEY] == "new-key"


async def test_reconfigure_changes_the_address(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """A printer can move to another address, but not to one already used."""
    printer_entry.add_to_hass(hass)
    other = MockConfigEntry(domain=DOMAIN, unique_id="http://other.local:7125", data={})
    other.add_to_hass(hass)

    async def reconfigure(url: str) -> str:
        result = await printer_entry.start_reconfigure_flow(hass)
        assert result["step_id"] == "reconfigure_printer"
        with patch(VALIDATE, new=AsyncMock()), patch(SETUP, return_value=True):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {**USER_INPUT, CONF_MOONRAKER_URL: url}
            )
            await hass.async_block_till_done()
        assert result["type"] is FlowResultType.ABORT
        return result["reason"]

    assert await reconfigure("http://New.local:7125") == "reconfigure_successful"
    assert printer_entry.data[CONF_MOONRAKER_URL] == "http://New.local:7125"
    assert printer_entry.unique_id == "http://new.local:7125"
    assert await reconfigure("http://other.local:7125") == "already_configured"
    assert printer_entry.data[CONF_MOONRAKER_URL] == "http://New.local:7125"


async def test_forms_keep_the_input_after_an_error(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """Nobody has to type everything again because of one mistake."""
    flow = hass.config_entries.flow
    flow_id = await _start_printer_flow(hass)
    with patch(VALIDATE, new=AsyncMock(side_effect=TimeoutError)):
        result = await flow.async_configure(flow_id, USER_INPUT)
        assert result["data_schema"]({})[CONF_NAME] == "Voron"
        assert result["data_schema"]({})[CONF_MOONRAKER_URL] == PRINTER_URL

        printer_entry.add_to_hass(hass)
        result = await printer_entry.start_reconfigure_flow(hass)
        result = await flow.async_configure(result["flow_id"], USER_INPUT)
        assert result["data_schema"]({})[CONF_NAME] == "Voron"

    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    await flow.async_configure(result["flow_id"], {"next_step_id": "webhook"})
    values = {
        CONF_WEBHOOK_ID: "short",
        CONF_LOCAL_ONLY: False,
        CONF_BASE_URL: "https://ha.example.com",
    }
    result = await flow.async_configure(result["flow_id"], values)
    assert result["errors"] == {"base": "invalid_webhook_id"}
    assert result["data_schema"]({}) == values
