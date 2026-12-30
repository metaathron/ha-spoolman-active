"""Tests for the Moonraker helpers (toolhead detection and status)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import aiohttp
from homeassistant.core import HomeAssistant
import pytest

from custom_components.spoolman_active_spool.moonraker import (
    async_detect_tool_count,
    async_get_tool_status,
    async_set_lane_spool,
)

from .conftest import (
    PRINTER_URL,
    U1_FEED_ONLY,
    U1_OBJECTS,
    U1_QUERY,
    FakeSession,
)

SESSION_PATH = (
    "custom_components.spoolman_active_spool.moonraker.async_get_clientsession"
)


async def test_detect_four_toolheads(hass: HomeAssistant) -> None:
    """A Snapmaker U1 is detected as four toolheads."""
    session = FakeSession(
        [("/printer/objects/list", U1_OBJECTS), ("filament_feed", U1_FEED_ONLY)]
    )
    with patch(SESSION_PATH, return_value=session):
        assert await async_detect_tool_count(hass, PRINTER_URL, True) == 4


async def test_detect_single_extruder(hass: HomeAssistant) -> None:
    """A normal single-extruder printer has no toolhead devices."""
    session = FakeSession([("/printer/objects/list", {"objects": ["extruder"]})])
    with patch(SESSION_PATH, return_value=session):
        assert await async_detect_tool_count(hass, PRINTER_URL, True) == 1


async def test_detect_needs_print_task_config(hass: HomeAssistant) -> None:
    """Several extruders without Snapmaker's print_task_config stay at 1."""
    session = FakeSession(
        [("/printer/objects/list", {"objects": ["extruder", "extruder1"]})]
    )
    with patch(SESSION_PATH, return_value=session):
        assert await async_detect_tool_count(hass, PRINTER_URL, True) == 1


async def test_detect_unreachable_returns_none(hass: HomeAssistant) -> None:
    """An unreachable Moonraker is not mistaken for a single toolhead."""
    session = FakeSession([("/printer/objects/list", aiohttp.ClientError("down"))])
    with patch(SESSION_PATH, return_value=session):
        assert await async_detect_tool_count(hass, PRINTER_URL, True) is None


async def test_detect_uses_filament_feed_as_second_source(
    hass: HomeAssistant,
) -> None:
    """A missing extruder3 object does not drop the fourth toolhead."""
    objects = {"objects": ["extruder", "extruder1", "extruder2", "print_task_config"]}
    session = FakeSession(
        [("/printer/objects/list", objects), ("filament_feed", U1_FEED_ONLY)]
    )
    with patch(SESSION_PATH, return_value=session):
        assert await async_detect_tool_count(hass, PRINTER_URL, True) == 4


async def test_tool_status(hass: HomeAssistant) -> None:
    """Spool ids and channel states are merged per toolhead."""
    session = FakeSession([("/printer/objects/query", U1_QUERY)])
    with patch(SESSION_PATH, return_value=session):
        status = await async_get_tool_status(hass, PRINTER_URL, True, 4)

    assert [status[tool]["spool_id"] for tool in range(4)] == [30, 31, 21, None]
    assert all(status[tool]["channel_state"] == "load_finish" for tool in range(4))
    assert status[3]["filament_detected"] is True
    # One request covers everything.
    assert len(session.urls) == 1


async def test_tool_status_single_toolhead_is_empty(hass: HomeAssistant) -> None:
    """Nothing is queried for printers with one toolhead."""
    session = FakeSession([])
    with patch(SESSION_PATH, return_value=session):
        assert await async_get_tool_status(hass, PRINTER_URL, True, 1) == {}
    assert session.urls == []


@pytest.mark.parametrize(
    ("spool_id", "script"),
    [
        (5, "SET_SPOOL_ID LANE=E1 SPOOL_ID=5"),
        # AFC-Klipper-Add-On would look for a spool with the ID 0.
        (None, "SET_SPOOL_ID LANE=E1 SPOOL_ID="),
    ],
)
async def test_set_lane_spool(
    hass: HomeAssistant,
    spool_id: int | None,
    script: str,
) -> None:
    """Only an empty ID clears a lane."""
    session = MagicMock()
    session.post.return_value.__aenter__.return_value.raise_for_status = MagicMock()
    with patch(SESSION_PATH, return_value=session):
        await async_set_lane_spool(hass, PRINTER_URL, True, "E1", spool_id)
    assert session.post.call_args.args == (f"{PRINTER_URL}/printer/gcode/script",)
    assert session.post.call_args.kwargs["json"] == {"script": script}
