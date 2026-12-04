"""Sensors: cache size and request counters."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.tile_cache.const import CONF_CLIENT_PER_MIN

from .conftest import SECRET
from .test_relay import DWD, PNG, getmap


def _value(hass, key: str) -> str:
    registry = er.async_get(hass)
    entity_id = next(e.entity_id for e in registry.entities.values() if e.unique_id.endswith(f"_{key}"))
    return hass.states.get(entity_id).state


async def _tick(hass) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
    await hass.async_block_till_done()


async def test_counters_and_cache_size(hass, setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    assert _value(hass, "hits") == "0"
    url = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}"
    for _ in range(3):
        assert (await client.get(url)).status == 200
    await _tick(hass)
    assert _value(hass, "fetches") == "1"
    assert _value(hass, "hits") == "2"
    assert _value(hass, "errors") == "0"
    assert float(_value(hass, "cache_size")) > 0


async def test_errors_and_limit_counted(hass, setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, status=503)
    _entry, client = await setup(options={CONF_CLIENT_PER_MIN: 1})
    url = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}"
    assert (await client.get(url)).status == 503
    assert (await client.get(url)).status == 429
    await _tick(hass)
    assert _value(hass, "errors") == "1"
    assert _value(hass, "limited") == "1"


async def test_sensors_unavailable_after_unload(hass, setup) -> None:
    entry, _client = await setup()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(
        next(e.entity_id for e in er.async_get(hass).entities.values() if e.unique_id.endswith("_hits"))
    ).state == "unavailable"
