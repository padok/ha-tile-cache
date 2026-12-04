"""Diagnostics with every key, token and the path secret removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import TileCacheConfigEntry
from .const import CONF_API_KEY, CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_SECRET

REDACT = {CONF_SECRET, CONF_API_KEY, CONF_CLIENT_SECRET, CONF_CLIENT_ID}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: TileCacheConfigEntry) -> dict[str, Any]:
    relay = entry.runtime_data
    return {
        "entry": async_redact_data({"data": dict(entry.data), "options": dict(entry.options)}, REDACT),
        "providers": [
            {"title": sub.title, **async_redact_data(dict(sub.data), REDACT)} for sub in entry.subentries.values()
        ],
        "cache_bytes": relay.cache_bytes,
        "clients_tracked": len(relay.clients),
        "fetches_last_minute": sum(1 for _ in relay.total.recent()),
        "disk_low": relay.disk_low,
        "capabilities_in_memory": len(relay.memory),
        "stats": dict(relay.stats),
    }
