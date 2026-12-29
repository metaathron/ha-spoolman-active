"""Tests of printers with AFC lanes, run against a simulated Moonraker."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import aiohttp
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from .conftest import FakeResponse, FakeSession, client_response_error
from .test_moonraker import SESSION_PATH

LANE_SENSOR = "sensor.spoolman_active_snapmaker_u1_e0_spool"

ROUTES: list[tuple[str, Any]] = [
    ("/printer/objects/list", {"objects": ["extruder", "AFC_lane E0"]}),
    ("/printer/objects/query", {"status": {"AFC_lane E0": {"spool_id": 7}}}),
    ("/server/spoolman/status", {"spool_id": None, "spoolman_connected": True}),
]


async def test_lane_sensor_survives_a_restart(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """The sensor found in the registry is still a lane sensor."""
    printer_entry.add_to_hass(hass)
    with patch(SESSION_PATH, return_value=FakeSession(ROUTES)):
        assert await hass.config_entries.async_setup(printer_entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(LANE_SENSOR).state == "7"

        assert await hass.config_entries.async_reload(printer_entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(LANE_SENSOR).state == "7"


async def test_rejected_api_key_at_startup(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """Moonraker refuses every request, not only the one for the status."""
    printer_entry.add_to_hass(hass)
    session = FakeSession([("", client_response_error(401))])
    with patch(SESSION_PATH, return_value=session):
        await hass.config_entries.async_setup(printer_entry.entry_id)
        await hass.async_block_till_done()
    assert printer_entry.state is ConfigEntryState.SETUP_ERROR
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == "reauth"


async def test_failed_lane_detection_is_retried(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """A short outage does not turn the printer into one without lanes."""
    printer_entry.add_to_hass(hass)
    with (
        patch(SESSION_PATH, return_value=FakeSession(ROUTES)),
        patch.object(
            FakeResponse,
            "raise_for_status",
            side_effect=[None, aiohttp.ClientError("blip"), None, None, None],
        ),
    ):
        await hass.config_entries.async_setup(printer_entry.entry_id)
        await hass.async_block_till_done()
    assert printer_entry.state is ConfigEntryState.SETUP_RETRY
