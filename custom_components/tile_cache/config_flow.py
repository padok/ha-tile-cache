"""UI setup: the entry (cache settings in its options) and one subentry per provider."""

from __future__ import annotations

import os
import re
import secrets
from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import build_provider, default_cache_dir, relay_base
from .const import (
    AUTH_KEY,
    AUTH_MODES,
    AUTH_NONE,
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
    CONF_MIN_FREE_PCT,
    CONF_NEW_SECRET,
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
    DEFAULT_PROVIDER_PER_MIN,
    DEFAULT_SHORT_S,
    DEFAULT_TOTAL_PER_MIN,
    DOMAIN,
    REQUEST_TYPES,
    SUBENTRY_PROVIDER,
    TILE_REQUEST,
    WMS_REQUESTS,
)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
SECRET_FIELDS = (CONF_API_KEY, CONF_CLIENT_SECRET)
# example URLs for the field descriptions (hassfest keeps URLs out of translation strings)
EXAMPLES = {"example_base_url": "https://maps.dwd.de", "example_token_url": "https://api.eumetsat.int/token"}

PRESETS: dict[str, dict[str, Any]] = {
    "dwd": {
        "title": "DWD",
        CONF_SLUG: "maps.dwd.de",
        CONF_BASE_URL: "https://maps.dwd.de",
        CONF_PATH_PREFIX: "geoserver/",
        CONF_AUTH: AUTH_NONE,
    },
    "eumetsat": {
        "title": "EUMETSAT",
        CONF_SLUG: "view.eumetsat.int",
        CONF_BASE_URL: "https://view.eumetsat.int",
        CONF_PATH_PREFIX: "geoserver/",
        CONF_AUTH: AUTH_OAUTH,
        CONF_TOKEN_URL: "https://api.eumetsat.int/token",
        CONF_KEY_PARAM: "access_token",
    },
    # XYZ tile services with an API key. Mapbox: its terms do not allow storing tiles, so the disk cache is off.
    "mapbox": {
        "title": "Mapbox",
        CONF_SLUG: "api.mapbox.com",
        CONF_BASE_URL: "https://api.mapbox.com",
        CONF_PATH_PREFIX: "",
        CONF_REQUESTS: [TILE_REQUEST],
        CONF_AUTH: AUTH_KEY,
        CONF_KEY_PARAM: "access_token",
        CONF_DISK_CACHE: False,
    },
    "maptiler": {
        "title": "MapTiler",
        CONF_SLUG: "api.maptiler.com",
        CONF_BASE_URL: "https://api.maptiler.com",
        CONF_PATH_PREFIX: "maps/",
        CONF_REQUESTS: [TILE_REQUEST],
        CONF_AUTH: AUTH_KEY,
        CONF_KEY_PARAM: "key",
    },
    "thunderforest": {
        "title": "Thunderforest",
        CONF_SLUG: "tile.thunderforest.com",
        CONF_BASE_URL: "https://tile.thunderforest.com",
        CONF_PATH_PREFIX: "",
        CONF_REQUESTS: [TILE_REQUEST],
        CONF_AUTH: AUTH_KEY,
        CONF_KEY_PARAM: "apikey",
    },
    "stadia": {
        "title": "Stadia Maps",
        CONF_SLUG: "tiles.stadiamaps.com",
        CONF_BASE_URL: "https://tiles.stadiamaps.com",
        CONF_PATH_PREFIX: "tiles/",
        CONF_REQUESTS: [TILE_REQUEST],
        CONF_AUTH: AUTH_KEY,
        CONF_KEY_PARAM: "api_key",
    },
    "custom": {"title": "", CONF_SLUG: "", CONF_BASE_URL: "https://", CONF_PATH_PREFIX: "", CONF_AUTH: AUTH_NONE},
    "custom_tiles": {
        "title": "",
        CONF_SLUG: "",
        CONF_BASE_URL: "https://",
        CONF_PATH_PREFIX: "",
        CONF_REQUESTS: [TILE_REQUEST],
        CONF_AUTH: AUTH_NONE,
    },
}
# folders that hold other data: never a cache folder (the cache deletes old files in its folder)
RESERVED_DIRS = {"/", "/config", "/homeassistant", "/media", "/share", "/ssl", "/backup", "/addons", "/addon_configs"}


def new_secret() -> str:
    return secrets.token_urlsafe(24)


def _num(minimum: float, maximum: float, step: float = 1, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=minimum, max=maximum, step=step, mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))


def default_options() -> dict[str, Any]:
    return {
        CONF_CACHE_DIR: "",
        CONF_KEEP_DAYS: DEFAULT_KEEP_DAYS,
        CONF_CAP_GB: DEFAULT_CAP_GB,
        CONF_MIN_FREE_PCT: DEFAULT_MIN_FREE_PCT,
        CONF_FRESH_MIN: DEFAULT_FRESH_MIN,
        CONF_SHORT_S: DEFAULT_SHORT_S,
        CONF_CLIENT_PER_MIN: DEFAULT_CLIENT_PER_MIN,
        CONF_TOTAL_PER_MIN: DEFAULT_TOTAL_PER_MIN,
    }



class TileCacheConfigFlow(ConfigFlow, domain=DOMAIN):
    """Creates the single entry; providers are added as subentries afterwards."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Tile cache", data={CONF_SECRET: new_secret()}, options=default_options())

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TileCacheOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_PROVIDER: ProviderSubentryFlow}


def _reserved_dir(hass, folder: str) -> bool:
    """True for a folder that is not the cache's own (a root of other data) or not absolute."""
    if not os.path.isabs(folder):
        return True
    norm = os.path.normpath(folder).rstrip("/") or "/"
    reserved = RESERVED_DIRS | {os.path.normpath(hass.config.config_dir)}
    reserved |= {os.path.normpath(d) for d in hass.config.media_dirs.values()}
    return norm in reserved


class TileCacheOptionsFlow(OptionsFlow):
    """Cache settings, limits and the secret."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_CACHE_DIR] = (user_input.get(CONF_CACHE_DIR) or "").strip()
            if user_input[CONF_CACHE_DIR] and _reserved_dir(self.hass, user_input[CONF_CACHE_DIR]):
                errors[CONF_CACHE_DIR] = "cache_dir_reserved"
            else:
                if user_input.pop(CONF_NEW_SECRET, False):
                    self.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_SECRET: new_secret()})
                return self.async_create_entry(data=user_input)
        current = default_options() | dict(entry.options) | (user_input or {})
        schema = vol.Schema(
            {
                vol.Optional(CONF_CACHE_DIR): TextSelector(),
                vol.Required(CONF_KEEP_DAYS): _num(0, 365, 1, "d"),
                vol.Required(CONF_CAP_GB): _num(0.1, 1000, 0.1, "GB"),
                vol.Required(CONF_MIN_FREE_PCT): _num(0, 90, 1, "%"),
                vol.Required(CONF_FRESH_MIN): _num(0, 1440, 1, "min"),
                vol.Required(CONF_SHORT_S): _num(0, 3600, 1, "s"),
                vol.Required(CONF_CLIENT_PER_MIN): _num(1, 100000),
                vol.Required(CONF_TOTAL_PER_MIN): _num(1, 100000),
                vol.Required(CONF_NEW_SECRET, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            errors=errors,
            description_placeholders={
                "base_url": relay_base(self.hass, entry.data[CONF_SECRET]),
                "default_dir": default_cache_dir(self.hass),
            },
        )


class ProviderSubentryFlow(ConfigSubentryFlow):
    """Add or edit one upstream map server."""

    def __init__(self) -> None:
        self._defaults: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Pick a preset, then fill in the details."""
        if user_input is not None:
            preset = PRESETS[user_input["preset"]]
            self._defaults = {
                CONF_REQUESTS: list(WMS_REQUESTS),
                CONF_KEY_PARAM: DEFAULT_KEY_PARAM,
                CONF_PARALLEL: DEFAULT_PARALLEL,
                CONF_PROVIDER_PER_MIN: DEFAULT_PROVIDER_PER_MIN,
                CONF_DISK_CACHE: True,
            } | preset
            return await self.async_step_provider()
        schema = vol.Schema(
            {
                vol.Required("preset", default="dwd"): SelectSelector(
                    SelectSelectorConfig(options=list(PRESETS), translation_key="preset", mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_provider(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._validate(user_input, None)
            if not errors:
                title = data.pop("title")
                return self.async_create_entry(title=title, data=data, unique_id=data[CONF_SLUG])
            self._defaults = self._defaults | user_input
        return self.async_show_form(
            step_id="provider",
            data_schema=self.add_suggested_values_to_schema(_provider_schema(), self._defaults),
            errors=errors,
            description_placeholders=EXAMPLES,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._validate(user_input, subentry.data)
            if not errors:
                title = data.pop("title")
                return self.async_update_and_abort(
                    self._get_entry(), subentry, title=title, data=data, unique_id=data[CONF_SLUG]
                )
        current = {k: v for k, v in subentry.data.items() if k not in SECRET_FIELDS} | {"title": subentry.title}
        if user_input:
            current |= {k: v for k, v in user_input.items() if k not in SECRET_FIELDS}
        entry = self._get_entry()
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(_provider_schema(), current),
            errors=errors,
            description_placeholders={
                "url": f"{relay_base(self.hass, entry.data[CONF_SECRET])}/{subentry.data[CONF_SLUG]}/"
                f"{subentry.data.get(CONF_PATH_PREFIX, '')}…",
                "base": subentry.data[CONF_BASE_URL],
            }
            | EXAMPLES,
        )

    async def _validate(
        self, user_input: dict[str, Any], old: Any
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Clean the form; secret fields left empty keep their stored value."""
        errors: dict[str, str] = {}
        data = dict(user_input)
        data["title"] = (data.get("title") or "").strip()
        data[CONF_SLUG] = (data.get(CONF_SLUG) or "").strip().lower()
        data[CONF_BASE_URL] = (data.get(CONF_BASE_URL) or "").strip().rstrip("/")
        data[CONF_PATH_PREFIX] = (data.get(CONF_PATH_PREFIX) or "").strip().lstrip("/")
        data[CONF_KEY_PARAM] = (data.get(CONF_KEY_PARAM) or DEFAULT_KEY_PARAM).strip()
        for key in (CONF_PARALLEL, CONF_PROVIDER_PER_MIN):
            data[key] = int(data[key])
        for key in SECRET_FIELDS:
            if not data.get(key) and old and old.get(key):
                data[key] = old[key]
        if not data["title"]:
            data["title"] = data[CONF_SLUG]
        if not SLUG_RE.match(data[CONF_SLUG]):
            errors[CONF_SLUG] = "invalid_slug"
        else:
            taken = {
                s.data[CONF_SLUG]
                for s in self._get_entry().subentries.values()
                if s.subentry_type == SUBENTRY_PROVIDER and (old is None or s.data[CONF_SLUG] != old[CONF_SLUG])
            }
            if data[CONF_SLUG] in taken:
                errors[CONF_SLUG] = "slug_taken"
        parts = urlsplit(data[CONF_BASE_URL])
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
            errors[CONF_BASE_URL] = "invalid_url"
        if ".." in data[CONF_PATH_PREFIX].split("/"):
            errors[CONF_PATH_PREFIX] = "invalid_prefix"
        if not data.get(CONF_REQUESTS):
            errors[CONF_REQUESTS] = "no_requests"
        auth = data.get(CONF_AUTH, AUTH_NONE)
        if auth == AUTH_KEY and not data.get(CONF_API_KEY):
            errors[CONF_API_KEY] = "key_missing"
        if auth == AUTH_OAUTH:
            if not data.get(CONF_TOKEN_URL) or urlsplit(data[CONF_TOKEN_URL]).scheme != "https":
                errors[CONF_TOKEN_URL] = "invalid_url"
            elif not data.get(CONF_CLIENT_ID) or not data.get(CONF_CLIENT_SECRET):
                errors["base"] = "oauth_missing"
            elif not errors:
                token = await build_provider(data).async_credential(async_get_clientsession(self.hass))
                if not token:
                    errors["base"] = "token_failed"
        # keep only what the chosen auth mode uses: no stale key lingers in storage
        if auth != AUTH_KEY:
            data.pop(CONF_API_KEY, None)
        if auth != AUTH_OAUTH:
            for key in (CONF_TOKEN_URL, CONF_CLIENT_ID, CONF_CLIENT_SECRET):
                data.pop(key, None)
        return data, errors


def _provider_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional("title"): TextSelector(),
            vol.Required(CONF_SLUG): TextSelector(),
            vol.Required(CONF_BASE_URL): URL,
            vol.Optional(CONF_PATH_PREFIX): TextSelector(),
            vol.Required(CONF_REQUESTS): SelectSelector(
                SelectSelectorConfig(options=REQUEST_TYPES, multiple=True, translation_key="request_type")
            ),
            vol.Required(CONF_AUTH): SelectSelector(
                SelectSelectorConfig(options=AUTH_MODES, translation_key="auth", mode=SelectSelectorMode.DROPDOWN)
            ),
            vol.Optional(CONF_API_KEY): PASSWORD,
            vol.Optional(CONF_KEY_PARAM): TextSelector(),
            vol.Optional(CONF_TOKEN_URL): URL,
            vol.Optional(CONF_CLIENT_ID): TextSelector(),
            vol.Optional(CONF_CLIENT_SECRET): PASSWORD,
            vol.Required(CONF_PARALLEL): _num(1, 32),
            vol.Required(CONF_PROVIDER_PER_MIN): _num(1, 100000),
            vol.Required(CONF_DISK_CACHE): BooleanSelector(),
        }
    )

