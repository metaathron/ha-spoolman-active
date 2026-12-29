"""Coordinator that polls one printer's Moonraker for its active spool_id.

This is the *only* thing polled by this integration. Everything else
(spool name, material, weight, ...) is read straight from entities that
Disane87/spoolman-homeassistant already maintains in Home Assistant - see
spoolman_registry.py.
"""

from __future__ import annotations

from datetime import timedelta
import logging

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_API_KEY,
    CONF_MOONRAKER_URL,
    CONF_POLL_INTERVAL,
    CONF_VERIFY_SSL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)
from .moonraker import (
    async_detect_tool_count,
    async_get_afc_lane_spool_ids,
    async_get_spoolman_status,
    async_get_tool_status,
    async_list_afc_lanes,
)

_LOGGER = logging.getLogger(__name__)


class ActiveSpoolCoordinator(DataUpdateCoordinator[dict]):
    """Polls GET /server/spoolman/status for one printer."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        poll_interval = entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} ({entry.title})",
            update_interval=timedelta(seconds=poll_interval),
        )
        self.entry = entry
        self.moonraker_url = entry.data[CONF_MOONRAKER_URL].rstrip("/")
        self.verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        self.api_key = entry.data.get(CONF_API_KEY) or None
        # Device registry id of this printer's own device - set by
        # __init__.async_setup_entry right after creating that device, before
        # any platform is forwarded (so platforms can rely on it).
        self.printer_device_id: str | None = None
        # The name the printer had before this setup, set there too.
        self.previous_name: str | None = None
        # Detected once (first successful poll) and then cached - AFC lanes
        # don't come and go at runtime, and re-listing every printer object
        # on every poll would be wasted work for the overwhelming majority
        # of printers, which have none. Empty list = "no lanes", exactly
        # like a plain single-extruder printer; nothing else in this
        # integration behaves differently until this is non-empty.
        self.lanes: list[str] = []
        self._lanes_detected = False
        # Same one-time-detection idea as lanes above, but for Snapmaker's
        # own per-toolhead spool data (print_task_config) - most printers
        # have exactly one toolhead, so tool_count stays 1 and nothing
        # about this runs for them.
        self.tool_count: int = 1
        self._tool_count_detected = False
        _LOGGER.debug(
            "Spoolman Active Spool (%s): polling every %s s",
            entry.title,
            poll_interval,
        )

    async def _async_update_data(self) -> dict:
        # First, because only this request tells a rejected API key apart.
        try:
            status = await async_get_spoolman_status(
                self.hass, self.moonraker_url, self.verify_ssl, self.api_key
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            # Moonraker rejecting our credentials is not a transient hiccup:
            # start Home Assistant's reauth flow so the user can enter a
            # valid API key.
            if isinstance(err, aiohttp.ClientResponseError) and err.status in (
                401,
                403,
            ):
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN, translation_key="auth_failed"
                ) from err
            # Keep the last known spool_id instead of flipping every entity
            # to unavailable on a transient Moonraker hiccup.
            if self.data is not None:
                _LOGGER.debug(
                    "Spoolman Active Spool (%s): status request failed (%s), "
                    "keeping last known data",
                    self.entry.title,
                    err,
                )
                return self.data
            raise UpdateFailed(str(err)) from err

        if not self._lanes_detected:
            lanes = await async_list_afc_lanes(
                self.hass, self.moonraker_url, self.verify_ssl, self.api_key
            )
            if lanes is None:
                raise UpdateFailed("Could not detect AFC lanes (Moonraker unreachable)")
            self.lanes = lanes
            self._lanes_detected = True
            if self.lanes:
                _LOGGER.info(
                    "Spoolman Active Spool (%s): detected AFC lanes: %s",
                    self.entry.title,
                    ", ".join(self.lanes),
                )

        if not self._tool_count_detected:
            detected = await async_detect_tool_count(
                self.hass, self.moonraker_url, self.verify_ssl, self.api_key
            )
            if detected is None:
                # Moonraker unreachable: fail this refresh so setup is
                # retried instead of creating entities for a wrong (1) count.
                raise UpdateFailed("Could not detect toolheads (Moonraker unreachable)")
            self.tool_count = detected
            self._tool_count_detected = True
            if self.tool_count > 1:
                _LOGGER.info(
                    "Spoolman Active Spool (%s): detected %d toolheads with "
                    "per-tool spool data (print_task_config)",
                    self.entry.title,
                    self.tool_count,
                )

        lane_spool_ids: dict[str, int | None] = {}
        if self.lanes:
            try:
                lane_spool_ids = await async_get_afc_lane_spool_ids(
                    self.hass,
                    self.moonraker_url,
                    self.verify_ssl,
                    self.lanes,
                    self.api_key,
                )
            except (aiohttp.ClientError, TimeoutError) as err:
                _LOGGER.debug(
                    "Spoolman Active Spool (%s): lane status request failed (%s), "
                    "keeping last known lane data",
                    self.entry.title,
                    err,
                )
                lane_spool_ids = (
                    self.data.get("lane_spool_ids", {}) if self.data else {}
                )

        tool_status: dict[int, dict] = {}
        if self.tool_count > 1:
            try:
                tool_status = await async_get_tool_status(
                    self.hass,
                    self.moonraker_url,
                    self.verify_ssl,
                    self.tool_count,
                    self.api_key,
                )
            except (aiohttp.ClientError, TimeoutError) as err:
                _LOGGER.debug(
                    "Spoolman Active Spool (%s): tool status request failed (%s), "
                    "keeping last known tool data",
                    self.entry.title,
                    err,
                )
                tool_status = self.data.get("tool_status", {}) if self.data else {}

        _LOGGER.debug(
            "Spoolman Active Spool (%s): polled status, spool_id=%s, lanes=%s, tools=%s",
            self.entry.title,
            status.get("spool_id"),
            lane_spool_ids,
            tool_status,
        )
        return {
            "spool_id": status.get("spool_id"),
            "spoolman_connected": status.get("spoolman_connected"),
            "lane_spool_ids": lane_spool_ids,
            "tool_status": tool_status,
        }


# Typed config entry: entry.runtime_data is the printer's coordinator.
ActiveSpoolConfigEntry = ConfigEntry[ActiveSpoolCoordinator]
