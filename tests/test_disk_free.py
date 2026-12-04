"""The free-disk rule: keep at least N % of the disk free, relay without storing while below."""

from __future__ import annotations

import os
import time
from collections import namedtuple
from datetime import UTC, datetime, timedelta

from homeassistant.core import HomeAssistant

from custom_components.tile_cache.cache import prune
from custom_components.tile_cache.const import DOMAIN

from .conftest import SECRET

DWD = "https://maps.dwd.de/geoserver/dwd/Radar/ows"
PNG = b"\x89PNG" + b"x" * 496  # 500 bytes
Usage = namedtuple("Usage", "total used free")


class FakeDisk:
    """A 10 000-byte disk: `other` bytes used by everything else, plus the files under root."""

    def __init__(self, root, other: int) -> None:
        self.root = str(root)
        self.other = other
        self.calls = 0

    def __call__(self, _path) -> Usage:
        self.calls += 1
        used = self.other + sum(
            os.path.getsize(os.path.join(d, f)) for d, _s, names in os.walk(self.root) for f in names
        )
        return Usage(10_000, used, 10_000 - used)


def _files(root) -> list[str]:
    return sorted(f for _d, _s, names in os.walk(root) for f in names)


def name(i: int) -> str:
    """A cache file name (40 hex digits): prune only ever touches those."""
    return f"{i:040x}"


def _fill(root, n: int) -> None:
    os.makedirs(root, exist_ok=True)
    for i in range(n):
        p = os.path.join(root, name(i))
        with open(p, "wb") as f:
            f.write(b"x" * 500)
        t = time.time() - 1000 + i
        os.utime(p, (t, t))


def test_prune_down_to_free_limit(tmp_path) -> None:
    root = tmp_path / "c"
    _fill(root / "p" / "00", 10)  # 5000 bytes of cache
    disk = FakeDisk(root, other=4000)  # 1000 free = 10 %
    removed, size, low = prune(str(root), keep_s=3600, cap=10**9, min_free=15, usage=disk)
    assert (removed, size, low) == (1, 4500, False)  # 500 more free -> 15 %
    assert _files(root) == [name(i) for i in range(1, 10)]  # the oldest went


def test_prune_empties_cache_and_reports_low(tmp_path) -> None:
    root = tmp_path / "c"
    _fill(root / "p" / "00", 4)
    disk = FakeDisk(root, other=9000)  # even an empty cache leaves only 10 %
    removed, size, low = prune(str(root), keep_s=3600, cap=10**9, min_free=15, usage=disk)
    assert (removed, size, low) == (4, 0, True)
    assert _files(root) == []


def test_prune_free_rule_off(tmp_path) -> None:
    root = tmp_path / "c"
    _fill(root / "p" / "00", 4)
    disk = FakeDisk(root, other=9000)
    assert prune(str(root), keep_s=3600, cap=10**9, min_free=0, usage=disk) == (0, 2000, False)
    assert disk.calls == 0


def _getmap() -> str:
    t = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return f"/api/tile_cache/{SECRET}/maps.dwd.de/geoserver/dwd/Radar/ows?REQUEST=GetMap&LAYERS=x&TIME={t}"


async def _relay(hass: HomeAssistant, make_entry, hass_client_no_auth, tmp_path, min_free: float, other: int):
    entry = make_entry(options={"min_free_percent": min_free})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)  # the start-up prune runs on the real disk
    relay = hass.data[DOMAIN]
    disk = FakeDisk(tmp_path / "cache", other)
    relay.disk_usage = disk
    now = [1000.0]
    relay.clock = lambda: now[0]
    relay._disk_checked = float("-inf")
    return relay, disk, now, await hass_client_no_auth()


async def test_below_limit_serves_without_storing(
    hass, make_entry, hass_client_no_auth, aioclient_mock, tmp_path
) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    relay, disk, now, client = await _relay(hass, make_entry, hass_client_no_auth, tmp_path, 15, other=9000)
    for _ in range(2):
        resp = await client.get(_getmap())
        assert resp.status == 200  # the map keeps working
        assert await resp.read() == PNG
    assert relay.disk_low
    assert _files(tmp_path / "cache") == []  # nothing written while below
    assert aioclient_mock.call_count == 2  # relayed each time, uncached
    checks = disk.calls
    # the disk is checked at most every few seconds
    await client.get(_getmap())
    assert disk.calls == checks
    # space comes back: after the check interval, frames are stored again
    disk.other = 0
    now[0] += 10
    assert (await client.get(_getmap())).status == 200
    assert not relay.disk_low
    assert len([f for f in _files(tmp_path / "cache") if not f.endswith(".type")]) == 1


async def test_low_disk_deletes_oldest_then_stores(
    hass, make_entry, hass_client_no_auth, aioclient_mock, tmp_path
) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    old = tmp_path / "cache" / "maps.dwd.de" / "aa"
    _fill(old, 6)  # 3000 bytes of older frames (the new frame may land in the same folder)
    relay, _disk, _now, client = await _relay(hass, make_entry, hass_client_no_auth, tmp_path, 15, other=6000)
    # 10 % free: the oldest frames go until 15 % are free, then the new frame is stored
    assert (await client.get(_getmap())).status == 200
    assert not relay.disk_low
    left = [f for f in _files(old) if f in {name(i) for i in range(6)}]
    assert left == [name(i) for i in range(1, 6)]


async def test_option_zero_is_off(hass, make_entry, hass_client_no_auth, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(DWD, content=PNG, headers={"Content-Type": "image/png"})
    relay, disk, _now, client = await _relay(hass, make_entry, hass_client_no_auth, tmp_path, 0, other=9900)
    assert (await client.get(_getmap())).status == 200
    assert not relay.disk_low
    assert disk.calls == 0
    assert len([f for f in _files(tmp_path / "cache") if not f.endswith(".type")]) == 1


async def test_default_is_15_percent(hass, make_entry) -> None:
    from custom_components.tile_cache.config_flow import default_options

    assert default_options()["min_free_percent"] == 15
    entry = make_entry(options={"min_free_percent": 15})
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert hass.data[DOMAIN].settings.min_free_pct == 15
