"""Shared fixtures for the Spoolman Active Spool (Moonraker) tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import aiohttp
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.spoolman_active_spool.const import (
    CONF_API_KEY,
    CONF_ENTRY_TYPE,
    CONF_MOONRAKER_URL,
    CONF_POLL_INTERVAL,
    CONF_VERIFY_SSL,
    DOMAIN,
    ENTRY_TYPE_PRINTER,
)

PRINTER_URL = "http://printer.local:7125"

# Real shape of a Snapmaker U1 (4 toolheads); tool 3 has no Spoolman spool.
U1_OBJECTS = {
    "objects": [
        "extruder",
        "extruder1",
        "extruder2",
        "extruder3",
        "print_task_config",
        "filament_feed left",
        "filament_feed right",
    ]
}


def _feed(*tools: int) -> dict[str, Any]:
    return {
        f"extruder{tool}": {
            "module_exist": True,
            "filament_detected": True,
            "channel_state": "load_finish",
        }
        for tool in tools
    }


U1_QUERY = {
    "status": {
        "filament_feed left": _feed(0, 1),
        "filament_feed right": _feed(2, 3),
        "print_task_config": {"filament_spool_id": [30, 31, 21, 0] + [0] * 28},
    }
}

U1_FEED_ONLY = {
    "status": {
        "filament_feed left": _feed(0, 1),
        "filament_feed right": _feed(2, 3),
    }
}


def client_response_error(status: int) -> aiohttp.ClientResponseError:
    """An HTTP error like the one response.raise_for_status() raises."""
    return aiohttp.ClientResponseError(
        request_info=MagicMock(), history=(), status=status
    )


class FakeResponse:
    """Minimal stand-in for an aiohttp response used as a context manager."""

    def __init__(self, payload: Any) -> None:
        self._payload = payload

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    def raise_for_status(self) -> None:
        return None

    async def json(self) -> Any:
        return {"result": self._payload}


class FakeSession:
    """aiohttp session answering GETs from (url-substring, payload) routes.

    The first route whose substring is in the URL wins. A route value that is
    an Exception is raised instead of returned.
    """

    def __init__(self, routes: list[tuple[str, Any]]) -> None:
        self._routes = routes
        self.urls: list[str] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.urls.append(url)
        for needle, value in self._routes:
            if needle in url:
                if isinstance(value, Exception):
                    raise value
                return FakeResponse(value)
        raise AssertionError(f"Unexpected request: {url}")


@pytest.fixture
def printer_entry() -> MockConfigEntry:
    """A configured printer entry (not yet added to hass)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Snapmaker U1",
        unique_id=PRINTER_URL,
        data={
            CONF_ENTRY_TYPE: ENTRY_TYPE_PRINTER,
            CONF_MOONRAKER_URL: PRINTER_URL,
            CONF_VERIFY_SSL: True,
            CONF_POLL_INTERVAL: 30,
            CONF_API_KEY: "secret-key",
        },
    )
