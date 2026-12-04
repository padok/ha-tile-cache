"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tile_cache.config_flow import default_options
from custom_components.tile_cache.const import (
    AUTH_KEY,
    AUTH_NONE,
    CONF_API_KEY,
    CONF_AUTH,
    CONF_BASE_URL,
    CONF_CACHE_DIR,
    CONF_DISK_CACHE,
    CONF_KEY_PARAM,
    CONF_PARALLEL,
    CONF_PATH_PREFIX,
    CONF_PROVIDER_PER_MIN,
    CONF_REQUESTS,
    CONF_SECRET,
    CONF_SLUG,
    DOMAIN,
    REQUEST_TYPES,
    SUBENTRY_PROVIDER,
)

SECRET = "s3cr3t-path-segment-abcdefghijkl"
API_KEY = "KEY+with/odd=chars"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


def provider_data(slug: str, base: str, **extra: Any) -> dict[str, Any]:
    return {
        CONF_SLUG: slug,
        CONF_BASE_URL: base,
        CONF_PATH_PREFIX: "geoserver/",
        CONF_REQUESTS: list(REQUEST_TYPES),
        CONF_AUTH: AUTH_NONE,
        CONF_KEY_PARAM: "access_token",
        CONF_PARALLEL: 6,
        CONF_PROVIDER_PER_MIN: 1500,
        CONF_DISK_CACHE: True,
    } | extra


def sub(title: str, data: dict[str, Any]) -> ConfigSubentryData:
    return ConfigSubentryData(data=data, subentry_type=SUBENTRY_PROVIDER, title=title, unique_id=data[CONF_SLUG])


@pytest.fixture
def make_entry(hass: HomeAssistant, tmp_path) -> Callable[..., MockConfigEntry]:
    """An entry with DWD (no key) and EUMETSAT (fixed key); options and providers can be overridden."""

    def _make(options: dict[str, Any] | None = None, providers: list[ConfigSubentryData] | None = None):
        if providers is None:
            providers = [
                sub("DWD", provider_data("maps.dwd.de", "https://maps.dwd.de")),
                sub(
                    "EUMETSAT",
                    provider_data(
                        "view.eumetsat.int", "https://view.eumetsat.int", **{CONF_AUTH: AUTH_KEY, CONF_API_KEY: API_KEY}
                    ),
                ),
            ]
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Tile cache",
            data={CONF_SECRET: SECRET},
            options=default_options() | {CONF_CACHE_DIR: str(tmp_path / "cache"), "min_free_percent": 0} | (options or {}),
            subentries_data=providers,
        )
        entry.add_to_hass(hass)
        return entry

    return _make


async def _client(hass, entry, hass_client_no_auth):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return await hass_client_no_auth()


@pytest.fixture
def setup(hass: HomeAssistant, make_entry, hass_client_no_auth):
    async def _setup(**kwargs):
        entry = make_entry(**kwargs)
        return entry, await _client(hass, entry, hass_client_no_auth)

    return _setup
