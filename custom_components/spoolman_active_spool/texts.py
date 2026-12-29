"""Texts that Home Assistant has no translation keys for.

Like the QR pages, they are in Czech if Home Assistant is, otherwise in English.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

_TEXTS = {
    "en": {
        "no_spool": "None",
        "spool": "Spool {id}",
        "printer_model": "Printer",
        "hub_model": "QR links",
        "hub_title": "QR links (webhook)",
    },
    "cs": {
        "no_spool": "Žádná",
        "spool": "Cívka {id}",
        "printer_model": "Tiskárna",
        "hub_model": "QR odkazy",
        "hub_title": "QR odkazy (webhook)",
    },
}


def language(hass: HomeAssistant) -> str:
    """Return "cs" if Home Assistant is set to Czech, otherwise "en"."""
    return "cs" if str(hass.config.language or "").lower().startswith("cs") else "en"


def text(hass: HomeAssistant, key: str, **values: object) -> str:
    """Return a text in the language of Home Assistant."""
    return _TEXTS[language(hass)][key].format(**values)
