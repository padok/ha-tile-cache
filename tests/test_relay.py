"""The relay: access control, caching, keys, limits."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from homeassistant.core_config import async_process_ha_core_config
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.tile_cache.const import (
    AUTH_OAUTH,
    CONF_AUTH,
    CONF_CLIENT_ID,
    CONF_CLIENT_PER_MIN,
    CONF_CLIENT_SECRET,
    CONF_DISK_CACHE,
    CONF_LEGACY,
    CONF_PROVIDER_PER_MIN,
    CONF_TOKEN_URL,
    DOMAIN,
)

from .conftest import API_KEY, SECRET, provider_data, sub

DWD = "https://maps.dwd.de/geoserver/dwd/Radar/ows"
EUM = "https://view.eumetsat.int/geoserver/msg_fes/rgb/ows"
PNG = b"\x89PNG fake image"


def frame(minutes_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def getmap(minutes_ago: float = 60) -> str:
    return f"SERVICE=WMS&REQUEST=GetMap&LAYERS=x&WIDTH=256&HEIGHT=256&TIME={frame(minutes_ago)}"


def files(root) -> list[str]:
    return [f for _d, _s, names in os.walk(root) for f in names if not f.endswith(".type")]


async def test_wrong_or_missing_secret_is_404(setup, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    for path in (
        f"/api/tile_cache/wrong/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap()}",
        f"/api/tile_cache/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap()}",  # legacy form, legacy off
        f"/api/tile_cache/{SECRET[:-1]}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap()}",
    ):
        resp = await client.get(path)
        assert resp.status == 404, path
    assert aioclient_mock.call_count == 0


async def test_past_frame_cached_on_disk(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    url = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}"
    for _ in range(2):
        resp = await client.get(url)
        assert resp.status == 200
        assert await resp.read() == PNG
        assert resp.headers["Cache-Control"] == "public, max-age=604800"
        assert resp.headers["Access-Control-Allow-Origin"] == "*"
        assert resp.content_type == "image/png"
    assert aioclient_mock.call_count == 1
    stored = files(tmp_path / "cache" / "maps.dwd.de")
    assert len(stored) == 1


async def test_recent_frame_not_stored(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    url = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(5)}"
    for _ in range(2):
        resp = await client.get(url)
        assert resp.status == 200
        assert resp.headers["Cache-Control"] == "public, max-age=60"
    assert aioclient_mock.call_count == 2
    assert files(tmp_path / "cache") == []


async def test_wms_error_with_200_is_not_cached(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(DWD, text="<ServiceExceptionReport/>", headers={"Content-Type": "application/vnd.ogc.se_xml"})
    _entry, client = await setup()
    resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 200
    assert resp.headers["Cache-Control"] == "no-store"
    assert files(tmp_path / "cache") == []


async def test_disk_cache_off_for_provider(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup(
        providers=[sub("DWD", provider_data("maps.dwd.de", "https://maps.dwd.de", **{CONF_DISK_CACHE: False}))]
    )
    url = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}"
    for _ in range(2):
        assert (await client.get(url)).status == 200
    assert aioclient_mock.call_count == 2
    assert files(tmp_path / "cache") == []


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("maps.dwd.de/other/ows?REQUEST=GetMap", 404),  # outside the path prefix
        ("maps.dwd.de/geoserver/../admin?REQUEST=GetMap", 404),
        ("maps.dwd.de/geoserver/%2e%2e/admin?REQUEST=GetMap", 404),
        ("maps.dwd.de/geoserver/x%3Fa=b?REQUEST=GetMap", 404),
        ("unknown.example/geoserver/ows?REQUEST=GetMap", 404),
        ("maps.dwd.de/geoserver/dwd/ows?REQUEST=GetFeatureInfo", 400),
        ("maps.dwd.de/geoserver/dwd/ows", 400),
    ],
)
async def test_rejected_paths(setup, aioclient_mock, path, status) -> None:
    _entry, client = await setup()
    resp = await client.get(f"/api/tile_cache/{SECRET}/{path}")
    assert resp.status == status
    assert aioclient_mock.call_count == 0


async def test_key_added_upstream_and_scrubbed(setup, aioclient_mock) -> None:
    echo = f'<OnlineResource href="https://view.eumetsat.int/ows?access_token={quote(API_KEY, safe="")}"/>{API_KEY}'
    aioclient_mock.get(EUM, text=echo, headers={"Content-Type": "application/xml"})
    _entry, client = await setup()
    resp = await client.get(
        f"/api/tile_cache/{SECRET}/view.eumetsat.int/geoserver/msg_fes/rgb/ows"
        "?SERVICE=WMS&REQUEST=GetCapabilities&access_token=from-browser"
    )
    assert resp.status == 200
    body = await resp.text()
    assert API_KEY not in body
    assert quote(API_KEY, safe="") not in body
    upstream = aioclient_mock.mock_calls[0][1]
    assert upstream.query["access_token"] == API_KEY  # the browser's value is replaced
    # capabilities: kept 60 s in memory
    await client.get(
        f"/api/tile_cache/{SECRET}/view.eumetsat.int/geoserver/msg_fes/rgb/ows"
        "?SERVICE=WMS&REQUEST=GetCapabilities&access_token=from-browser"
    )
    assert aioclient_mock.call_count == 1


async def test_key_not_in_cache_file_names(setup, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(EUM, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup()
    resp = await client.get(f"/api/tile_cache/{SECRET}/view.eumetsat.int/geoserver/msg_fes/rgb/ows?{getmap(60)}")
    assert resp.status == 200
    for dirpath, _dirs, names in os.walk(tmp_path / "cache"):
        for name in names:
            assert API_KEY not in os.path.join(dirpath, name)
            with open(os.path.join(dirpath, name), "rb") as f:  # noqa: ASYNC230
                assert API_KEY.encode() not in f.read()


async def test_upstream_status_passed_through(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, status=503, text="busy")
    _entry, client = await setup()
    resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 503


async def test_upstream_failure_is_502(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, exc=TimeoutError())
    _entry, client = await setup()
    resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 502


async def test_client_limit(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup(options={CONF_CLIENT_PER_MIN: 2})
    statuses = [
        (await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(5)}&n={i}")).status
        for i in range(3)
    ]
    assert statuses == [200, 200, 429]
    # a cache hit costs nothing: past frames already on disk still come back
    assert aioclient_mock.call_count == 2


async def test_provider_limit(setup, aioclient_mock) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    aioclient_mock.get(EUM, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup(
        providers=[
            sub("DWD", provider_data("maps.dwd.de", "https://maps.dwd.de", **{CONF_PROVIDER_PER_MIN: 1})),
            sub("EUM", provider_data("view.eumetsat.int", "https://view.eumetsat.int")),
        ]
    )
    dwd = f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(5)}"
    eum = f"/api/tile_cache/{SECRET}/view.eumetsat.int/geoserver/msg_fes/rgb/ows?{getmap(5)}"
    assert (await client.get(dwd)).status == 200
    assert (await client.get(dwd)).status == 429
    assert (await client.get(eum)).status == 200


def test_window_slides() -> None:
    from custom_components.tile_cache.cache import Window

    now = [1000.0]
    window = Window(2, clock=lambda: now[0])
    window.add()
    window.add()
    assert window.full()
    now[0] += 59.9
    assert window.full()
    now[0] += 0.2
    assert not window.full()


async def test_legacy_urls_need_page_origin(hass, setup, aioclient_mock) -> None:
    await async_process_ha_core_config(hass, {"external_url": "https://ha.example.org"})
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    _entry, client = await setup(options={CONF_LEGACY: True})
    url = f"/api/tile_cache/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}"
    assert (await client.get(url)).status == 403
    assert (await client.get(url, headers={"Origin": "https://evil.example"})).status == 403
    assert (await client.get(url, headers={"Origin": "https://ha.example.org"})).status == 200
    assert (await client.get(url, headers={"Referer": "https://cast.home-assistant.io/x"})).status == 200
    # the secret URL works at the same time
    assert (await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")).status == 200


async def test_oauth_token_fetched_once_and_scrubbed(setup, aioclient_mock) -> None:
    aioclient_mock.post("https://api.example.org/token", json={"access_token": "TOKEN123", "expires_in": 3600})
    aioclient_mock.get(EUM, text="<x>TOKEN123 CLIENTSECRET</x>", headers={"Content-Type": "text/xml"})
    oauth = provider_data(
        "view.eumetsat.int",
        "https://view.eumetsat.int",
        **{
            CONF_AUTH: AUTH_OAUTH,
            CONF_TOKEN_URL: "https://api.example.org/token",
            CONF_CLIENT_ID: "client",
            CONF_CLIENT_SECRET: "CLIENTSECRET",
        },
    )
    _entry, client = await setup(providers=[sub("EUM", oauth)])
    for i in range(2):
        resp = await client.get(
            f"/api/tile_cache/{SECRET}/view.eumetsat.int/geoserver/msg_fes/rgb/ows?REQUEST=GetLegendGraphic&n={i}"
        )
        assert resp.status == 200
        body = await resp.text()
        assert "TOKEN123" not in body
        assert "CLIENTSECRET" not in body
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    gets = [c for c in aioclient_mock.mock_calls if c[0] == "GET"]
    assert len(posts) == 1
    assert all(c[1].query["access_token"] == "TOKEN123" for c in gets)


async def test_unloaded_entry_answers_404(hass, setup, aioclient_mock) -> None:
    entry, client = await setup()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert DOMAIN not in hass.data
    resp = await client.get(f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?{getmap(60)}")
    assert resp.status == 404


def test_cache_cap_prunes_oldest(tmp_path) -> None:
    from custom_components.tile_cache.cache import prune

    root = tmp_path / "c"
    root.mkdir()
    for i in range(10):
        p = root / f"f{i}"
        p.write_bytes(b"x" * 100)
        t = time.time() - 100 + i
        os.utime(p, (t, t))
    old = root / "old"
    old.write_bytes(b"x")
    os.utime(old, (1, 1))
    removed, size, _low = prune(str(root), keep_s=3600, cap=500)
    assert not old.exists()
    assert size <= 400
    assert removed == 1 + 6
    left = sorted(p.name for p in root.iterdir())
    assert left == ["f6", "f7", "f8", "f9"]
