"""Tiles, cache-folder safety, write failures, redirects, size limits, the clear button and the disk issue."""

from __future__ import annotations

import asyncio
import os
from unittest.mock import patch

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.tile_cache import cache, relay
from custom_components.tile_cache.const import (
    AUTH_KEY,
    CONF_API_KEY,
    CONF_AUTH,
    CONF_DISK_CACHE,
    CONF_KEY_PARAM,
    CONF_PATH_PREFIX,
    CONF_REQUESTS,
    DOMAIN,
)

from .conftest import SECRET, provider_data, sub
from .test_relay import DWD, PNG, files, getmap

TILES = "https://tiles.example.com/styles/dark/5/17/11.png"


def tile_provider(**extra):
    return sub(
        "Tiles",
        provider_data(
            "tiles.example.com",
            "https://tiles.example.com",
            **{
                CONF_PATH_PREFIX: "styles/",
                CONF_REQUESTS: ["tile"],
                CONF_AUTH: AUTH_KEY,
                CONF_API_KEY: "TILEKEY",
                CONF_KEY_PARAM: "key",
            }
            | extra,
        ),
    )


async def test_tile_cached_with_key(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(TILES, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup(providers=[tile_provider()])
    url = f"/api/tile_cache/{SECRET}/tiles.example.com/styles/dark/5/17/11.png"
    for query in ("", "?key=from-browser"):  # the browser's key is ignored, also for the cache key
        resp = await client.get(url + query)
        assert resp.status == 200
        assert await resp.read() == PNG
        assert "max-age=604800" in resp.headers["Cache-Control"]
    assert aioclient_mock.call_count == 1
    assert aioclient_mock.mock_calls[0][1].query["key"] == "TILEKEY"
    assert len(files(tmp_path / "cache")) == 1


async def test_tile_paths(setup, aioclient_mock) -> None:
    aioclient_mock.get("https://tiles.example.com/styles/v1/me/abc/tiles/256/3/4/2@2x", content=PNG,
                       headers={"Content-Type": "image/png"})
    _entry, client = await setup(providers=[tile_provider()])
    base = f"/api/tile_cache/{SECRET}/tiles.example.com/"
    assert (await client.get(base + "styles/v1/me/abc/tiles/256/3/4/2@2x")).status == 200  # Mapbox style
    assert (await client.get(base + "styles/dark/tiles.json")).status == 400  # not a tile
    assert (await client.get(base + "styles/dark/ows?REQUEST=GetMap")).status == 400  # WMS not allowed
    assert (await client.get(base + "account/5/17/11.png")).status == 404  # outside the prefix


async def test_tile_disk_cache_off(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(TILES, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup(providers=[tile_provider(**{CONF_DISK_CACHE: False})])
    for _ in range(2):
        assert (await client.get(f"/api/tile_cache/{SECRET}/tiles.example.com/styles/dark/5/17/11.png")).status == 200
    assert aioclient_mock.call_count == 2
    assert files(tmp_path / "cache") == []


def test_prune_leaves_other_files_alone(tmp_path) -> None:
    """A cache folder pointed at a folder with other files: only cache files are ever deleted."""
    (tmp_path / "photo.jpg").write_bytes(b"x" * 1000)
    (tmp_path / "album" / "ab").mkdir(parents=True)
    (tmp_path / "album" / "ab" / "holiday.jpg").write_bytes(b"x" * 1000)
    ours = tmp_path / "maps.dwd.de" / "ab" / ("a" * 40)
    ours.parent.mkdir(parents=True)
    ours.write_bytes(b"x" * 1000)
    for p in (tmp_path / "photo.jpg", tmp_path / "album" / "ab" / "holiday.jpg", ours):
        os.utime(p, (1, 1))  # all ancient
    removed, size, _low = cache.prune(str(tmp_path), keep_s=60, cap=10)
    assert (removed, size) == (1, 0)
    assert not ours.exists()
    assert (tmp_path / "photo.jpg").exists()
    assert (tmp_path / "album" / "ab" / "holiday.jpg").exists()


def test_concurrent_writes_of_one_frame(tmp_path) -> None:
    path = str(tmp_path / "p" / "ab" / ("b" * 40))
    for _ in range(3):
        cache.write(path, PNG, "image/png")
    assert cache.read(path) == (PNG, "image/png")
    assert sorted(os.listdir(os.path.dirname(path))) == ["b" * 40, "b" * 40 + ".type"]  # no temp files left


def test_percent_in_path_refused() -> None:
    assert not relay._safe_path("geoserver/%2e%2e/admin")
    assert relay._safe_path("geoserver/dwd/ows")


def test_naive_time_is_utc() -> None:
    assert cache.frame_time({"TIME": "2026-12-01T10:00:00"}) == cache.frame_time({"TIME": "2026-12-01T10:00:00Z"})


async def test_write_failure_still_serves(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    with patch.object(cache, "write", side_effect=OSError("disk full")):
        resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 200
    assert await resp.read() == PNG


async def test_redirect_not_followed(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, status=302, headers={"Location": "https://evil.example/x"})
    _entry, client = await setup()
    resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 502
    assert resp.headers["Access-Control-Allow-Origin"] == "*"
    assert aioclient_mock.call_count == 1


async def test_body_too_large(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, content=PNG * 10, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    with patch.object(relay, "MAX_BODY", 20):
        resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 502


async def test_capabilities_memory_bounded(hass, setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, text="<caps/>", headers={"Content-Type": "application/xml"})
    _entry, client = await setup()
    for i in range(relay.MEMORY_ENTRIES + 5):
        url = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?REQUEST=GetCapabilities&x={i}"
        assert (await client.get(url)).status == 200
    assert len(hass.data[DOMAIN].memory) == relay.MEMORY_ENTRIES


async def test_clear_cache_button(hass, setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert len(files(tmp_path / "cache")) == 1
    await hass.services.async_call("button", "press", {"entity_id": "button.tile_cache_clear_cache"}, blocking=True)
    assert files(tmp_path / "cache") == []
    assert hass.data[DOMAIN].cache_bytes == 0


async def test_disk_low_raises_issue(hass, setup) -> None:
    _entry, _client = await setup()
    r = hass.data[DOMAIN]
    r._set_disk_low(True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "disk_low") is not None
    r._set_disk_low(False)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "disk_low") is None


async def test_oauth_backoff_after_failure(hass, aioclient_mock) -> None:
    p = relay.Provider(
        slug="x", base_url="https://x", path_prefix="", requests=frozenset(), token_url="https://x/token",
        client_id="a", client_secret="b",
    )
    aioclient_mock.post("https://x/token", status=500)
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    session = async_get_clientsession(hass)
    assert await p.async_credential(session) is None
    assert await p.async_credential(session) is None
    assert aioclient_mock.call_count == 1  # the second call waits for the back-off
    await asyncio.sleep(0)


@pytest.mark.parametrize("ctype", ["text/html; subtype=openlayers", "Text/HTML", "application/xhtml+xml"])
@pytest.mark.parametrize(("upstream", "status"), [(200, 502), (404, 404)])
async def test_html_refused(hass, setup, aioclient_mock, tmp_path, ctype, upstream, status) -> None:
    """GeoServer's OpenLayers preview and HTML error pages never reach Home Assistant's origin."""
    aioclient_mock.get(DWD, status=upstream, text="<script src='ol.js'></script>", headers={"Content-Type": ctype})
    _entry, client = await setup()
    base = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows"
    for query in (f"{getmap(60)}&format=text/html;%20subtype=openlayers", "REQUEST=GetCapabilities"):
        resp = await client.get(f"{base}?{query}")
        assert resp.status == status
        assert resp.content_type == "text/plain"
        assert "script" not in await resp.text()
        assert resp.headers["Cache-Control"] == "no-store"
        assert resp.headers["Content-Security-Policy"] == "sandbox"
    assert files(tmp_path / "cache") == []
    assert hass.data[DOMAIN].memory == {}
    assert hass.data[DOMAIN].stats["errors"] == 2


async def test_answers_are_sandboxed(setup, aioclient_mock) -> None:
    """An SVG opened as a page gets no scripts and no access to the frontend, also from the cache."""
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>"
    aioclient_mock.get(DWD, content=svg, headers={"Content-Type": "image/svg+xml"})
    _entry, client = await setup()
    base = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows"
    url = f"{base}?{getmap(60)}"
    for _ in range(2):  # fetched, then from the disk cache
        resp = await client.get(url)
        assert resp.status == 200
        assert await resp.read() == svg
        assert resp.headers["Content-Security-Policy"] == "sandbox"
    assert aioclient_mock.call_count == 1
    resp = await client.get(f"{base}?REQUEST=GetFeatureInfo")  # the relay's own error texts too
    assert resp.status == 400
    assert resp.headers["Content-Security-Policy"] == "sandbox"
