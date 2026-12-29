"""Button platform for Spoolman Active Spool (Moonraker).

Two kinds of buttons:

- One "Nastav na <printer>" button per existing Spoolman spool device
  (attached to that device). Devices are matched purely via the device
  registry - see spoolman_registry.py.
- One "Vymaž aktivní cívku" button per printer, living on this
  integration's own printer device.

Cleanup for the per-spool buttons: when the spoolman integration removes a
spool device, Home Assistant core's entity registry automatically removes
every entity tied to that device - including our button - because our
config entry is registered against that shared device as soon as we add an
entity with matching device_info.identifiers. No extra cleanup code needed.
"""

from __future__ import annotations

import asyncio
import logging

import aiohttp
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntry, DeviceInfo
from homeassistant.helpers.entity import generate_entity_id
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ActiveSpoolCoordinator
from .moonraker import async_set_active_spool, async_set_lane_spool, error_text
from .spoolman_registry import (
    iter_devices,
    printer_device_identifier,
    printer_object_id,
    spool_id_from_device,
)
from .texts import text

_LOGGER = logging.getLogger(__name__)

# Button presses talk to Moonraker - one at a time per platform.
PARALLEL_UPDATES = 1


def _moonraker_error(err: Exception) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="moonraker_request_failed",
        translation_placeholders={"error": error_text(err)},
    )


def _resolve_entity_id(
    hass: HomeAssistant,
    ent_reg: er.EntityRegistry,
    unique_id: str,
    coordinator: ActiveSpoolCoordinator,
    object_id_template: str,
) -> str:
    """entity_id for a button, renamed in the registry if the printer was renamed.

    ``object_id_template`` contains {printer} in place of the printer's slug. Only
    an entity_id made from the previous name is renamed, never one that the
    user chose.
    """
    desired_object_id = object_id_template.format(
        printer=printer_object_id(coordinator.entry.title)
    )
    existing_entity_id = ent_reg.async_get_entity_id(Platform.BUTTON, DOMAIN, unique_id)
    if existing_entity_id is None:
        return generate_entity_id("button.{}", desired_object_id, hass=hass)

    desired_entity_id = f"{Platform.BUTTON}.{desired_object_id}"
    previous_name = coordinator.previous_name
    if (
        previous_name is None
        or existing_entity_id == desired_entity_id
        or existing_entity_id
        != f"{Platform.BUTTON}."
        + object_id_template.format(printer=printer_object_id(previous_name))
    ):
        return existing_entity_id

    try:
        updated = ent_reg.async_update_entity(
            existing_entity_id, new_entity_id=desired_entity_id
        )
    except ValueError:
        _LOGGER.warning(
            "Could not rename %s to %s, because the new entity_id already exists",
            existing_entity_id,
            desired_entity_id,
        )
        return existing_entity_id

    return updated.entity_id


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up per-spool "set active" buttons and the "clear active" button."""
    device_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    coordinator: ActiveSpoolCoordinator = entry.runtime_data
    known_device_ids: set[str] = set()
    lanes = coordinator.lanes  # detected during the first refresh, before setup

    def _build_set_active_buttons(device: DeviceEntry) -> list[SetActiveSpoolButton]:
        spool_id = spool_id_from_device(device)
        if spool_id is None:
            return []
        known_device_ids.add(device.id)
        if not lanes:
            return [
                SetActiveSpoolButton(
                    hass, ent_reg, entry, coordinator, device, spool_id
                )
            ]
        return [
            SetActiveSpoolButton(
                hass, ent_reg, entry, coordinator, device, spool_id, lane=lane
            )
            for lane in lanes
        ]

    initial_entities: list[ButtonEntity] = [
        ClearActiveSpoolButton(hass, ent_reg, entry, coordinator)
    ]
    if lanes:
        initial_entities += [
            ClearActiveSpoolButton(hass, ent_reg, entry, coordinator, lane=lane)
            for lane in lanes
        ]
    for device in iter_devices(device_reg):
        initial_entities += _build_set_active_buttons(device)

    async_add_entities(initial_entities)
    _LOGGER.info(
        "Spoolman Active Spool (%s): added %d spool button(s) + %d clear button(s)%s",
        entry.title,
        len(initial_entities) - 1 - len(lanes),
        1 + len(lanes),
        f" across {len(lanes)} AFC lane(s)" if lanes else "",
    )

    @callback
    def _handle_device_registry_update(event: Event) -> None:
        if event.data.get("action") != "create":
            return
        device = device_reg.async_get(event.data["device_id"])
        if device is None:
            return
        buttons = _build_set_active_buttons(device)
        if buttons:
            _LOGGER.info(
                "Spoolman Active Spool (%s): new spool device detected, adding %d button(s)",
                entry.title,
                len(buttons),
            )
            async_add_entities(buttons)

    entry.async_on_unload(
        hass.bus.async_listen(
            dr.EVENT_DEVICE_REGISTRY_UPDATED, _handle_device_registry_update
        )
    )


class SetActiveSpoolButton(ButtonEntity):
    """Button that sets one spool as the active spool on one printer."""

    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        ent_reg: er.EntityRegistry,
        entry: ConfigEntry,
        coordinator: ActiveSpoolCoordinator,
        device: DeviceEntry,
        spool_id: int,
        lane: str | None = None,
    ) -> None:
        """Attach to the existing Spoolman device instead of creating a new one.

        lane=None is the original, single-extruder-printer behaviour
        (unique_id/entity_id/name unchanged from before AFC lane support
        existed). A given lane instead targets one AFC lane (e.g. a
        4-extruder Snapmaker U1's E0-E3) via SET_SPOOL_ID, since there's no
        per-tool equivalent of the plain "set active spool" Moonraker call.
        """
        self._spool_id = spool_id
        self._lane = lane
        self._coordinator = coordinator
        self._moonraker_url = coordinator.moonraker_url
        self._verify_ssl = coordinator.verify_ssl
        self._api_key = coordinator.api_key

        if lane is None:
            self._attr_unique_id = f"{entry.entry_id}_spool_{spool_id}_set_active"
            self._attr_translation_key = "set_active"
            self._attr_translation_placeholders = {"printer": entry.title}
            object_id = f"spoolman_spool_{spool_id}_set_active_{{printer}}"
        else:
            self._attr_unique_id = (
                f"{entry.entry_id}_spool_{spool_id}_set_active_{lane}"
            )
            self._attr_translation_key = "set_active_lane"
            self._attr_translation_placeholders = {"printer": entry.title, "lane": lane}
            object_id = (
                f"spoolman_spool_{spool_id}_set_active_{{printer}}_{lane.lower()}"
            )

        # Show up on the Spoolman integration's own spool device without
        # owning/creating a device ourselves: since HA 2026.8 a device
        # belongs to exactly one config entry, and linking an entity to
        # another integration's device is done by setting device_entry.
        self.device_entry = device
        self.entity_id = _resolve_entity_id(
            hass, ent_reg, self._attr_unique_id, coordinator, object_id
        )

    async def async_press(self) -> None:
        """Tell this printer's Moonraker to use this spool as the active one."""
        try:
            if self._lane is None:
                await async_set_active_spool(
                    self.hass,
                    self._moonraker_url,
                    self._verify_ssl,
                    self._spool_id,
                    self._api_key,
                )
            else:
                await async_set_lane_spool(
                    self.hass,
                    self._moonraker_url,
                    self._verify_ssl,
                    self._lane,
                    self._spool_id,
                    self._api_key,
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.error(
                "Failed to set spool %s as active on %s%s: %s",
                self._spool_id,
                self._moonraker_url,
                f" lane {self._lane}" if self._lane else "",
                err,
            )
            raise _moonraker_error(err) from err
        # Moonraker needs a moment to actually apply the change before a
        # refresh would just read back the old value.
        await asyncio.sleep(2)
        await self._coordinator.async_request_refresh()


class ClearActiveSpoolButton(CoordinatorEntity[ActiveSpoolCoordinator], ButtonEntity):
    """Button that unsets the active spool on one printer (disables tracking)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        ent_reg: er.EntityRegistry,
        entry: ConfigEntry,
        coordinator: ActiveSpoolCoordinator,
        lane: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._moonraker_url = coordinator.moonraker_url
        self._verify_ssl = coordinator.verify_ssl
        self._api_key = coordinator.api_key
        self._lane = lane

        if lane is None:
            self._attr_unique_id = f"{entry.entry_id}_active_spool_clear"
            self._attr_translation_key = "clear_active"
            object_id = "spoolman_active_{printer}_spool_clear"
        else:
            self._attr_unique_id = f"{entry.entry_id}_active_spool_clear_{lane}"
            self._attr_translation_key = "clear_active_lane"
            self._attr_translation_placeholders = {"lane": lane}
            object_id = f"spoolman_active_{{printer}}_{lane.lower()}_spool_clear"

        self._attr_device_info = DeviceInfo(
            identifiers={printer_device_identifier(entry.entry_id)},
            name=entry.title,
            manufacturer="Spoolman Active Spool (Moonraker)",
            model=text(hass, "printer_model"),
        )
        self.entity_id = _resolve_entity_id(
            hass, ent_reg, self._attr_unique_id, coordinator, object_id
        )

    async def async_press(self) -> None:
        """Unset the active spool on this printer (or, with a lane, just that lane)."""
        try:
            if self._lane is None:
                await async_set_active_spool(
                    self.hass,
                    self._moonraker_url,
                    self._verify_ssl,
                    None,
                    self._api_key,
                )
            else:
                await async_set_lane_spool(
                    self.hass,
                    self._moonraker_url,
                    self._verify_ssl,
                    self._lane,
                    None,
                    self._api_key,
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.error(
                "Failed to clear active spool on %s%s: %s",
                self._moonraker_url,
                f" lane {self._lane}" if self._lane else "",
                err,
            )
            raise _moonraker_error(err) from err
        await asyncio.sleep(2)
        await self.coordinator.async_request_refresh()
