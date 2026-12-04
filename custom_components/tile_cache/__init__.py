"""Tile cache: a relay and disk cache for WMS map images shown on Home Assistant dashboards.

Map cards (for example map-timeline-card) load radar and satellite frames from the browser. Pointed at
`/api/tile_cache/<secret>/<provider>/<path>` instead of the provider, the browser gets the same images, but:
- past frames come from a disk cache and carry a long browser max-age, so the provider sees each frame once;
- API keys and OAuth tokens are added on the server and never reach the browser or the dashboard config;
- upstream fetches are limited per client, per provider and overall.
Everything is configured in the UI: the entry's options hold the cache settings, each provider is a subentry.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from .const import (
    AUTH_KEY,
    AUTH_OAUTH,
    CONF_API_KEY,
    CONF_AUTH,
    CONF_BASE_URL,
    CONF_CACHE_DIR,
    CONF_CAP_GB,
    CONF_CLIENT_ID,
    CONF_CLIENT_PER_MIN,
    CONF_CLIENT_SECRET,
    CONF_DISK_CACHE,
    CONF_FRESH_MIN,
    CONF_KEEP_DAYS,
    CONF_KEY_PARAM,
    CONF_LEGACY,
    CONF_MIN_FREE_PCT,
    CONF_PARALLEL,
    CONF_PATH_PREFIX,
    CONF_PROVIDER_PER_MIN,
    CONF_REQUESTS,
    CONF_SECRET,
    CONF_SHORT_S,
    CONF_SLUG,
    CONF_TOKEN_URL,
    CONF_TOTAL_PER_MIN,
    DEFAULT_CAP_GB,
    DEFAULT_CLIENT_PER_MIN,
    DEFAULT_FRESH_MIN,
    DEFAULT_KEEP_DAYS,
    DEFAULT_KEY_PARAM,
    DEFAULT_MIN_FREE_PCT,
    DEFAULT_PARALLEL,
    DEFAULT_PATH_PREFIX,
    DEFAULT_PROVIDER_PER_MIN,
    DEFAULT_SHORT_S,
    DEFAULT_TOTAL_PER_MIN,
    DOMAIN,
    LEGACY_PAGE_HOSTS,
    REQUEST_TYPES,
    SUBENTRY_PROVIDER,
)
from .relay import Provider, Relay, Settings, TileCacheView

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = vol.Schema({vol.Optional(DOMAIN): vol.Any(None, dict)}, extra=vol.ALLOW_EXTRA)
VIEW_KEY = f"{DOMAIN}_view"
PRUNE_EVERY = timedelta(hours=1)
PLATFORMS = ["sensor"]

type TileCacheConfigEntry = ConfigEntry[Relay]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the view once; turn a YAML `tile_cache:` into a config entry."""
    if not hass.data.get(VIEW_KEY):
        hass.http.register_view(TileCacheView(hass))
        hass.data[VIEW_KEY] = True
    if DOMAIN in config:
        ir.async_create_issue(
            hass,
            DOMAIN,
            "yaml_deprecated",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="yaml_deprecated",
        )
        if not hass.config_entries.async_entries(DOMAIN):
            hass.async_create_task(
                hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_IMPORT}, data={})
            )
    return True


def default_cache_dir(hass: HomeAssistant) -> str:
    """/media/tile_cache on Home Assistant OS (outside backups), else <config>/tile_cache."""
    media = hass.config.media_dirs.get("local")
    return os.path.join(media, "tile_cache") if media else hass.config.path("tile_cache")


def build_settings(hass: HomeAssistant, options: dict) -> Settings:
    pages = set(LEGACY_PAGE_HOSTS)
    for url in (hass.config.external_url, hass.config.internal_url):
        if url and urlsplit(url).hostname:
            pages.add(urlsplit(url).hostname)
    return Settings(
        cache_dir=options.get(CONF_CACHE_DIR) or default_cache_dir(hass),
        keep_s=float(options.get(CONF_KEEP_DAYS, DEFAULT_KEEP_DAYS)) * 86400,
        cap_bytes=int(float(options.get(CONF_CAP_GB, DEFAULT_CAP_GB)) * 1024**3),
        fresh_s=float(options.get(CONF_FRESH_MIN, DEFAULT_FRESH_MIN)) * 60,
        short_s=int(options.get(CONF_SHORT_S, DEFAULT_SHORT_S)),
        client_per_min=int(options.get(CONF_CLIENT_PER_MIN, DEFAULT_CLIENT_PER_MIN)),
        total_per_min=int(options.get(CONF_TOTAL_PER_MIN, DEFAULT_TOTAL_PER_MIN)),
        legacy=bool(options.get(CONF_LEGACY, False)),
        min_free_pct=float(options.get(CONF_MIN_FREE_PCT, DEFAULT_MIN_FREE_PCT)),
        pages=frozenset(pages),
    )


def build_provider(data: dict) -> Provider:
    auth = data.get(CONF_AUTH)
    oauth = auth == AUTH_OAUTH
    return Provider(
        slug=data[CONF_SLUG],
        base_url=data[CONF_BASE_URL],
        path_prefix=data.get(CONF_PATH_PREFIX, DEFAULT_PATH_PREFIX),
        requests=frozenset(data.get(CONF_REQUESTS, REQUEST_TYPES)),
        api_key=data.get(CONF_API_KEY) if auth == AUTH_KEY else None,
        key_param=data.get(CONF_KEY_PARAM) or DEFAULT_KEY_PARAM,
        parallel=int(data.get(CONF_PARALLEL, DEFAULT_PARALLEL)),
        fetches_per_minute=int(data.get(CONF_PROVIDER_PER_MIN, DEFAULT_PROVIDER_PER_MIN)),
        disk_cache=bool(data.get(CONF_DISK_CACHE, True)),
        token_url=data.get(CONF_TOKEN_URL) if oauth else None,
        client_id=data.get(CONF_CLIENT_ID) if oauth else None,
        client_secret=data.get(CONF_CLIENT_SECRET) if oauth else None,
    )


async def async_setup_entry(hass: HomeAssistant, entry: TileCacheConfigEntry) -> bool:
    providers = {
        sub.data[CONF_SLUG]: build_provider(dict(sub.data))
        for sub in entry.subentries.values()
        if sub.subentry_type == SUBENTRY_PROVIDER
    }
    relay = Relay(hass, entry.data[CONF_SECRET], build_settings(hass, dict(entry.options)), providers)
    entry.runtime_data = relay
    hass.data[DOMAIN] = relay
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    entry.async_on_unload(async_track_time_interval(hass, relay.async_prune, PRUNE_EVERY))
    entry.async_create_background_task(hass, relay.async_prune(), "tile_cache prune")
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TileCacheConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    if hass.data.get(DOMAIN) is entry.runtime_data:
        hass.data.pop(DOMAIN)
    return True


async def _async_reload(hass: HomeAssistant, entry: TileCacheConfigEntry) -> None:
    """Options or providers changed: rebuild the relay (the view keeps serving the new one)."""
    await hass.config_entries.async_reload(entry.entry_id)


def relay_base(hass: HomeAssistant, secret: str) -> str:
    """The URL prefix to put in front of provider paths in dashboards."""
    base = hass.config.external_url or hass.config.internal_url or ""
    return f"{base.rstrip('/')}/api/tile_cache/{secret}"
