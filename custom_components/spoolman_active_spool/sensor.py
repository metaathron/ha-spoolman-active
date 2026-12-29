"""Sensor platform for Spoolman Active Spool (Moonraker).

For the printer's currently active spool, mirrors every sensor entity
that Disane87/spoolman-homeassistant already created for that spool's
device - "spoolman_spool_<id>_<suffix>" becomes
"spoolman_active_<printer>_spool[_<suffix>]" on this printer's own
device.

Each mirror is its own CoordinatorEntity (the same proven pattern used by
select.py): on every coordinator poll it re-checks which spool is active,
re-points itself at that spool's matching source entity if needed, and
pulls its current value. Between polls, a direct state-change listener on
the source entity keeps the value live. The platform-level listener below
only has to create a mirror the first time a not-yet-seen suffix (e.g. a
custom extra field) shows up.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_ENTRY_TYPE, ENTRY_TYPE_HUB, ENTRY_TYPE_PRINTER
from .coordinator import ActiveSpoolCoordinator
from .spoolman_registry import (
    find_spool_device,
    printer_device_identifier,
    printer_object_id,
    printer_tool_device_identifier,
    spool_all_attrs,
    spool_entity_picture,
    spool_source_entities,
)
from .texts import text
from .webhook_hub import webhook_full_url

_LOGGER = logging.getLogger(__name__)

# Read-only entities fed by the coordinator / state-change events - no limit
# on parallel updates.
PARALLEL_UPDATES = 0


def _mirror_object_id(printer_name: str, suffix: str, tool: int | None = None) -> str:
    base = f"spoolman_active_{printer_object_id(printer_name)}"
    if tool is not None:
        base += f"_tool_{tool}"
    base += "_spool"
    return base if suffix == "id" else f"{base}_{suffix}"


def _friendly_name(suffix: str) -> str:
    """Name for a mirrored attribute without a translation of its own
    (the set of suffixes comes from the Spoolman integration, so it isn't
    known ahead of time)."""
    return suffix.replace("_", " ").capitalize()


def _coerce_mirrored_value(raw_state: str, device_class: str | None) -> Any:
    """A mirror copies the source entity's raw (always-a-string) state
    as-is, which is fine for plain values but breaks for timestamp/date
    device classes - SensorEntity requires an actual datetime/date object
    for those, not the ISO-format string HA's state machine always stores.
    Parsed the same way HA's own helpers do; on a parse failure this falls
    back to the raw string rather than raising, so a genuinely malformed
    value just shows up oddly instead of crashing the whole update.
    """
    if device_class == SensorDeviceClass.TIMESTAMP:
        parsed = dt_util.parse_datetime(raw_state)
        if parsed is None:
            return raw_state
        # Older Spoolman integration versions published timestamps without
        # a timezone; HA refuses naive datetimes for timestamp sensors.
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt_util.UTC)
        return parsed
    if device_class == SensorDeviceClass.DATE:
        return dt_util.parse_date(raw_state) or raw_state
    return raw_state


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    entry_type = entry.data.get(CONF_ENTRY_TYPE, ENTRY_TYPE_PRINTER)
    if entry_type == ENTRY_TYPE_HUB:
        async_add_entities([WebhookUrlSensor(hass, entry)])
        return

    coordinator: ActiveSpoolCoordinator = entry.runtime_data
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    # One known_suffixes set per mirrored context - the main printer
    # (tool=None) plus one per toolhead, each tracked separately since
    # they can have a different spool (and therefore reveal new suffixes)
    # loaded at different times.
    known_suffixes: dict[int | None, set[str]] = {None: set()}
    if coordinator.tool_count > 1:
        for tool in range(coordinator.tool_count):
            known_suffixes[tool] = set()

    def _current_spool_id(tool: int | None) -> int | None:
        if not coordinator.data:
            return None
        if tool is None:
            return coordinator.data.get("spool_id")
        return coordinator.data.get("tool_status", {}).get(tool, {}).get("spool_id")

    def _create_new_mirrors(tool: int | None) -> None:
        """Add a MirrorSensor for any suffix we haven't seen before, for
        this context (the main printer, or one specific toolhead)."""
        spool_id = _current_spool_id(tool)
        if spool_id is None:
            return
        device = find_spool_device(dev_reg, spool_id)
        if device is None:
            return

        new_entities = []
        for source in spool_source_entities(ent_reg, device.id, spool_id):
            if source.suffix in known_suffixes[tool]:
                continue
            known_suffixes[tool].add(source.suffix)
            new_entities.append(
                MirrorSensor(
                    hass, entry, coordinator, dev_reg, ent_reg, source.suffix, tool=tool
                )
            )
        if new_entities:
            _LOGGER.debug(
                "Spoolman Active Spool (%s)%s: adding %d new mirror sensor(s): %s",
                entry.title,
                f" tool {tool}" if tool is not None else "",
                len(new_entities),
                [e._suffix for e in new_entities],  # noqa: SLF001
            )
            async_add_entities(new_entities)

    # Re-create mirrors that already exist in the entity registry even when
    # no spool is currently loaded (e.g. an empty toolhead), so they show
    # "unknown" instead of being left behind as "unavailable".
    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if reg_entry.domain != "sensor":
            continue
        for tool in known_suffixes:
            prefix = (
                f"{entry.entry_id}_active_spool_"
                if tool is None
                else f"{entry.entry_id}_tool_{tool}_active_spool_"
            )
            if not reg_entry.unique_id.startswith(prefix):
                continue
            suffix = reg_entry.unique_id[len(prefix) :]
            if suffix.startswith("lane_"):
                # Not a mirror, but the LaneSpoolSensor created below. A mirror
                # with the same unique ID would take its place.
                continue
            if suffix and suffix not in known_suffixes[tool]:
                known_suffixes[tool].add(suffix)
                async_add_entities(
                    [
                        MirrorSensor(
                            hass,
                            entry,
                            coordinator,
                            dev_reg,
                            ent_reg,
                            suffix,
                            tool=tool,
                        )
                    ]
                )

    for tool in known_suffixes:
        _create_new_mirrors(tool)

    if coordinator.lanes:
        async_add_entities(
            LaneSpoolSensor(hass, entry, coordinator, dev_reg, lane)
            for lane in coordinator.lanes
        )

    @callback
    def _handle_coordinator_update() -> None:
        for tool in known_suffixes:
            _create_new_mirrors(tool)

    entry.async_on_unload(coordinator.async_add_listener(_handle_coordinator_update))


class MirrorSensor(CoordinatorEntity[ActiveSpoolCoordinator], SensorEntity):
    """One mirrored attribute of the printer's active spool."""

    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: ActiveSpoolCoordinator,
        dev_reg: dr.DeviceRegistry,
        ent_reg: er.EntityRegistry,
        suffix: str,
        tool: int | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._hass = hass
        self._dev_reg = dev_reg
        self._ent_reg = ent_reg
        self._suffix = suffix
        self._tool = tool
        self._source_entity_id: str | None = None
        self._unsub_state: Callable[[], None] | None = None

        if suffix == "id":
            self._attr_translation_key = "active_spool_id"
        else:
            self._attr_name = _friendly_name(suffix)

        if tool is None:
            self._attr_unique_id = f"{entry.entry_id}_active_spool_{suffix}"
            self._attr_device_info = DeviceInfo(
                identifiers={printer_device_identifier(entry.entry_id)},
                name=entry.title,
                manufacturer="Spoolman Active Spool (Moonraker)",
                model=text(hass, "printer_model"),
            )
        else:
            self._attr_unique_id = f"{entry.entry_id}_tool_{tool}_active_spool_{suffix}"
            self._attr_device_info = DeviceInfo(
                identifiers={printer_tool_device_identifier(entry.entry_id, tool)},
                name=f"{entry.title} - Tool {tool}",
                manufacturer="Spoolman Active Spool (Moonraker)",
                model="Tool",
                via_device_id=coordinator.printer_device_id,
            )
        self.entity_id = f"sensor.{_mirror_object_id(entry.title, suffix, tool)}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._resync()

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Called on every coordinator poll - re-check which spool is active."""
        self._resync()

    @callback
    def _handle_source_event(self, event: Event[EventStateChangedData]) -> None:
        """Called whenever the source entity's own value changes."""
        self._apply_source_state(
            event.data["new_state"],
            self._id_picture_override(),
            self._id_meta_attrs_override(),
        )

    def _current_spool_id(self) -> int | None:
        """The spool this mirror currently tracks - the printer's active
        spool (tool=None), or one specific toolhead's loaded spool."""
        if not self.coordinator.data:
            return None
        if self._tool is None:
            return self.coordinator.data.get("spool_id")
        return (
            self.coordinator.data.get("tool_status", {})
            .get(self._tool, {})
            .get("spool_id")
        )

    def _id_picture_override(self) -> str | None:
        """For the primary "Aktivní cívka"/"Cívka (Tool n)" mirror (suffix
        "id"), the colour swatch/photo Spoolman generated for this spool -
        scanned the same robust way spool_entity_picture() always has,
        rather than trusting whichever single source entity this mirror
        happens to be pointed at (material/vendor/colour aren't their own
        suffixed entities - see spool_meta_attrs() in spoolman_registry.py
        - and picture support is no different)."""
        if self._suffix != "id":
            return None
        spool_id = self._current_spool_id()
        if spool_id is None:
            return None
        device = find_spool_device(self._dev_reg, spool_id)
        if device is None:
            return None
        return spool_entity_picture(self._hass, device.id)

    def _id_meta_attrs_override(self) -> dict[str, Any]:
        """For the primary "Aktivní cívka"/"Cívka (Tool n)" mirror (suffix
        "id"), every attribute Spoolman's own integration exposes for this
        spool - material, vendor, colour, weight, price, lot number,
        comment, whatever it has (see spool_all_attrs() in
        spoolman_registry.py) - onto this sensor's own attributes, so it's
        usable standalone without having to look up the spool's own
        device."""
        if self._suffix != "id":
            return {}
        spool_id = self._current_spool_id()
        if spool_id is None:
            return {}
        device = find_spool_device(self._dev_reg, spool_id)
        if device is None:
            return {}
        return spool_all_attrs(self._hass, device.id)

    def _resync(self) -> None:
        """Point this mirror at the right source entity for this spool."""
        spool_id = self._current_spool_id()
        new_source_entity_id: str | None = None
        if spool_id is not None:
            device = find_spool_device(self._dev_reg, spool_id)
            if device is not None:
                for source in spool_source_entities(self._ent_reg, device.id, spool_id):
                    if source.suffix == self._suffix:
                        new_source_entity_id = source.entity_id
                        break

        if new_source_entity_id != self._source_entity_id:
            if self._unsub_state is not None:
                self._unsub_state()
                self._unsub_state = None
            self._source_entity_id = new_source_entity_id
            if new_source_entity_id and self.hass is not None:
                self._unsub_state = async_track_state_change_event(
                    self.hass, [new_source_entity_id], self._handle_source_event
                )

        state = (
            self._hass.states.get(new_source_entity_id)
            if new_source_entity_id
            else None
        )
        self._apply_source_state(
            state, self._id_picture_override(), self._id_meta_attrs_override()
        )

    def _apply_source_state(
        self,
        state: State | None,
        picture_override: str | None = None,
        meta_attrs_override: dict[str, Any] | None = None,
    ) -> None:
        if state is None or state.state in ("unknown", "unavailable"):
            self._attr_native_value = None
            self._attr_native_unit_of_measurement = None
            self._attr_device_class = None
            self._attr_icon = None
            self._attr_entity_picture = None
        else:
            self._attr_native_unit_of_measurement = state.attributes.get(
                "unit_of_measurement"
            )
            self._attr_device_class = state.attributes.get("device_class")
            self._attr_native_value = _coerce_mirrored_value(
                state.state, self._attr_device_class
            )
            self._attr_icon = state.attributes.get("icon")
            self._attr_entity_picture = state.attributes.get("entity_picture")
        # Same colour swatch/photo as the Spoolman integration's own entity
        # for the active spool, regardless of what the line above found.
        if picture_override:
            self._attr_entity_picture = picture_override
        # For the "id" mirror only: material/vendor/name/colour, copied from
        # the spool's own device straight onto this sensor's attributes.
        self._attr_extra_state_attributes = meta_attrs_override or {}
        if self.hass is not None:
            self.async_write_ha_state()


class LaneSpoolSensor(CoordinatorEntity[ActiveSpoolCoordinator], SensorEntity):
    """One AFC lane's currently assigned spool.

    Deliberately simpler than MirrorSensor's one-entity-per-attribute mirror
    set (weight, price, ...): a 4-lane printer would otherwise multiply that
    whole set by 4. Instead this is a single sensor per lane - spool_id as
    the state, material/vendor/name/colour as attributes - which covers the
    common automation need (which spool is in lane E0 right now) without an
    entity explosion. Only created for printers with detected AFC lanes.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "lane_spool"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: ActiveSpoolCoordinator,
        dev_reg: dr.DeviceRegistry,
        lane: str,
    ) -> None:
        super().__init__(coordinator)
        self._hass = hass
        self._dev_reg = dev_reg
        self._lane = lane

        printer_slug = printer_object_id(entry.title)
        self._attr_unique_id = f"{entry.entry_id}_active_spool_lane_{lane}"
        self._attr_translation_placeholders = {"lane": lane}
        self.entity_id = f"sensor.spoolman_active_{printer_slug}_{lane.lower()}_spool"
        self._attr_device_info = DeviceInfo(
            identifiers={printer_device_identifier(entry.entry_id)},
            name=entry.title,
            manufacturer="Spoolman Active Spool (Moonraker)",
            model=text(hass, "printer_model"),
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._refresh()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._refresh()

    def _refresh(self) -> None:
        spool_id = (
            self.coordinator.data.get("lane_spool_ids", {}).get(self._lane)
            if self.coordinator.data
            else None
        )
        if spool_id is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            self._attr_entity_picture = None
        else:
            self._attr_native_value = spool_id
            device = find_spool_device(self._dev_reg, spool_id)
            if device is not None:
                self._attr_extra_state_attributes = spool_all_attrs(
                    self._hass, device.id
                )
                self._attr_entity_picture = spool_entity_picture(self._hass, device.id)
            else:
                self._attr_extra_state_attributes = {}
                self._attr_entity_picture = None
        if self.hass is not None:
            self.async_write_ha_state()


class WebhookUrlSensor(SensorEntity):
    """Diagnostic sensor showing the hub's QR webhook base URL."""

    _attr_has_entity_name = True
    _attr_translation_key = "webhook_url"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_webhook_url"
        self.entity_id = "sensor.spoolman_qr_webhook_url"
        self._attr_device_info = DeviceInfo(
            identifiers={printer_device_identifier(entry.entry_id)},
            name=entry.title,
            manufacturer="Spoolman Active Spool (Moonraker)",
            model=text(hass, "hub_model"),
        )

    @property
    def native_value(self) -> str | None:
        # None (unknown) until Home Assistant has an address, see the log.
        return webhook_full_url(self._hass, self._entry)
