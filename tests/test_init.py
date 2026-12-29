"""Tests for setting up, unloading and diagnosing a printer entry."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import aiohttp
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntry
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.spoolman_active_spool.const import DOMAIN
from custom_components.spoolman_active_spool.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.spoolman_active_spool.select import NO_SELECTION

from .conftest import add_spool, client_response_error

COORD = "custom_components.spoolman_active_spool.coordinator"

TOOL_STATUS = {
    tool: {
        "spool_id": spool_id,
        "filament_detected": True,
        "channel_state": "load_finish",
    }
    for tool, spool_id in enumerate([30, 31, 21, None])
}


def _find_device(
    hass: HomeAssistant, identifier: tuple[str, str]
) -> DeviceEntry | None:
    """Look a device up by identifier (async_get_device is deprecated)."""
    return next(
        (
            device
            for device in dr.async_get(hass).devices
            if identifier in device.identifiers
        ),
        None,
    )


def _patch_moonraker(*, tool_count: int | None, tool_status: dict | None = None):
    """Patch every Moonraker call the coordinator makes."""
    return (
        patch(f"{COORD}.async_list_afc_lanes", new=AsyncMock(return_value=[])),
        patch(
            f"{COORD}.async_detect_tool_count",
            new=AsyncMock(return_value=tool_count),
        ),
        patch(
            f"{COORD}.async_get_spoolman_status",
            new=AsyncMock(return_value={"spool_id": None, "spoolman_connected": True}),
        ),
        patch(
            f"{COORD}.async_get_tool_status",
            new=AsyncMock(return_value=tool_status or {}),
        ),
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, patches) -> None:
    entry.add_to_hass(hass)
    with patches[0], patches[1], patches[2], patches[3]:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def test_single_toolhead_printer(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """A normal printer gets its own device and no Tool devices."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    assert printer_entry.state is ConfigEntryState.LOADED

    assert _find_device(hass, (DOMAIN, printer_entry.entry_id))
    assert not _find_device(hass, (DOMAIN, f"{printer_entry.entry_id}_tool_0"))

    assert await hass.config_entries.async_unload(printer_entry.entry_id)
    assert printer_entry.state is ConfigEntryState.NOT_LOADED


async def test_multi_toolhead_printer(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """A four-toolhead printer gets Tool devices with a filament_loaded sensor."""
    await _setup(
        hass,
        printer_entry,
        _patch_moonraker(tool_count=4, tool_status=TOOL_STATUS),
    )
    assert printer_entry.state is ConfigEntryState.LOADED

    printer_device = _find_device(hass, (DOMAIN, printer_entry.entry_id))
    assert printer_device is not None

    entity_registry = er.async_get(hass)
    for tool in range(4):
        tool_device = _find_device(
            hass, (DOMAIN, f"{printer_entry.entry_id}_tool_{tool}")
        )
        assert tool_device is not None
        assert tool_device.name == f"Snapmaker U1 - Tool {tool}"
        assert tool_device.via_device_id == printer_device.id

        entity_id = entity_registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            f"{printer_entry.entry_id}_tool_{tool}_filament_loaded",
        )
        assert entity_id is not None
        # channel_state == "load_finish" means filament reaches the nozzle,
        # even for the toolhead without a Spoolman spool.
        assert hass.states.get(entity_id).state == "on"


async def test_moonraker_unreachable_at_startup_retries_setup(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """Failed toolhead detection retries setup instead of assuming one toolhead."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=None))
    assert printer_entry.state is ConfigEntryState.SETUP_RETRY


async def test_rejected_api_key_starts_reauth(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """HTTP 401 from Moonraker asks the user for a new API key."""
    printer_entry.add_to_hass(hass)
    with (
        patch(f"{COORD}.async_list_afc_lanes", new=AsyncMock(return_value=[])),
        patch(f"{COORD}.async_detect_tool_count", new=AsyncMock(return_value=1)),
        patch(
            f"{COORD}.async_get_spoolman_status",
            new=AsyncMock(side_effect=client_response_error(401)),
        ),
    ):
        await hass.config_entries.async_setup(printer_entry.entry_id)
        await hass.async_block_till_done()

    assert printer_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(flow["context"]["source"] == "reauth" for flow in flows)


async def test_transient_error_after_setup_keeps_data(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """A Moonraker hiccup after setup keeps the last known data."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    coordinator = printer_entry.runtime_data
    last = coordinator.data

    with patch(
        f"{COORD}.async_get_spoolman_status",
        new=AsyncMock(side_effect=aiohttp.ClientError("blip")),
    ):
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.data == last


async def test_diagnostics_redacts_secrets(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """The API key never appears in diagnostics."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    diagnostics = await async_get_config_entry_diagnostics(hass, printer_entry)

    assert diagnostics["entry"]["api_key"] == "**REDACTED**"
    assert diagnostics["coordinator"]["tool_count"] == 1


PLATFORM = "custom_components.spoolman_active_spool"


@pytest.mark.parametrize(
    ("domain", "service", "entity_id", "data"),
    [
        ("button", "press", "button.spoolman_active_snapmaker_u1_spool_clear", {}),
        (
            "select",
            "select_option",
            "select.spoolman_active_snapmaker_u1_spool",
            {"option": NO_SELECTION},
        ),
    ],
)
async def test_timeout_of_an_action_is_explained(
    hass: HomeAssistant,
    printer_entry: MockConfigEntry,
    domain: str,
    service: str,
    entity_id: str,
    data: dict[str, str],
) -> None:
    """A printer that is off does not answer at all."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    with (
        patch(f"{PLATFORM}.{domain}.async_set_active_spool", side_effect=TimeoutError),
        pytest.raises(HomeAssistantError, match="Moonraker failed: TimeoutError"),
    ):
        await hass.services.async_call(
            domain, service, {"entity_id": entity_id, **data}, blocking=True
        )


async def test_entity_ids_of_buttons(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """They follow the name of the printer, unless the user changed them."""
    add_spool(hass, 5, "Galaxy Black")
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    entity_registry = er.async_get(hass)
    entity_registry.async_update_entity(
        "button.spoolman_active_snapmaker_u1_spool_clear", new_entity_id="button.mine"
    )
    assert hass.states.get("button.spoolman_spool_5_set_active_snapmaker_u1")

    for title in ("Snapmaker U1", "Voron"):
        hass.config_entries.async_update_entry(printer_entry, title=title)
        patches = _patch_moonraker(tool_count=1)
        with patches[0], patches[1], patches[2], patches[3]:
            await hass.config_entries.async_reload(printer_entry.entry_id)
            await hass.async_block_till_done()
        assert hass.states.get("button.mine")
    assert hass.states.get("button.spoolman_spool_5_set_active_voron")
    assert not hass.states.get("button.spoolman_spool_5_set_active_snapmaker_u1")
