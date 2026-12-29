"""Tests of the dropdown with the spools."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .conftest import add_spool
from .test_init import COORD, _patch_moonraker, _setup

SELECT = "select.spoolman_active_snapmaker_u1_spool"


async def _poll(hass: HomeAssistant, entry: MockConfigEntry, spool_id: int | None):
    with patch(
        f"{COORD}.async_get_spoolman_status",
        new=AsyncMock(return_value={"spool_id": spool_id}),
    ):
        await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    return hass.states.get(SELECT)


async def test_name_of_a_new_spool(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """The device appears before the sensor with the name of the filament."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    add_spool(hass, 5, None)
    await hass.async_block_till_done()
    add_spool(hass, 5, "Galaxy Black")

    state = await _poll(hass, printer_entry, 5)
    assert state.state == "PLA - Prusament - Galaxy Black #5"
    assert state.attributes["options"][1:] == [state.state]


async def test_active_spool_without_a_device(
    hass: HomeAssistant, printer_entry: MockConfigEntry
) -> None:
    """A spool deleted from Spoolman is still active in Moonraker."""
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    assert (await _poll(hass, printer_entry, 99)).state == STATE_UNKNOWN
    state = await _poll(hass, printer_entry, None)
    assert state.state == state.attributes["options"][0]


@pytest.mark.parametrize(
    ("language", "none", "model"),
    [("en", "None", "Printer"), ("cs", "Žádná", "Tiskárna")],
)
async def test_language(
    hass: HomeAssistant,
    printer_entry: MockConfigEntry,
    language: str,
    none: str,
    model: str,
) -> None:
    """Texts without translation keys follow the language of Home Assistant."""
    hass.config.language = language
    await _setup(hass, printer_entry, _patch_moonraker(tool_count=1))
    assert hass.states.get(SELECT).state == none
    (device,) = dr.async_entries_for_config_entry(
        dr.async_get(hass), printer_entry.entry_id
    )
    assert device.model == model
