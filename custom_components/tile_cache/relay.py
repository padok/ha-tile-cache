"""The relay: answers /api/tile_cache/<secret>/<provider>/<path>?<WMS query>.

The HTTP view is registered once per Home Assistant run (views cannot be removed). It forwards to the
`Relay` of the loaded config entry, rebuilt on every reload; without one it answers 404.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote, quote_plus, urlsplit

from aiohttp import BasicAuth, ClientSession, ClientTimeout, web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import cache
from .const import DOMAIN, URL_BASE

_LOGGER = logging.getLogger(__name__)
UPSTREAM_TIMEOUT = ClientTimeout(total=60)
MAX_CLIENTS = 1000
DISK_CHECK_S = 5


@dataclass
class Provider:
    """One upstream map server."""

    slug: str
    base_url: str
    path_prefix: str
    requests: frozenset[str]
    api_key: str | None = None
    key_param: str = "access_token"
    parallel: int = 6
    fetches_per_minute: int = 1500
    disk_cache: bool = True
    # OAuth2 client credentials (e.g. EUMETSAT): the relay fetches and renews the access token itself
    token_url: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    semaphore: asyncio.Semaphore = field(init=False)
    window: cache.Window = field(init=False)

    def __post_init__(self) -> None:
        self.semaphore = asyncio.Semaphore(self.parallel)
        self.window = cache.Window(self.fetches_per_minute)
        self._token: tuple[float, str] | None = None
        self._token_lock = asyncio.Lock()

    @property
    def secrets(self) -> list[str]:
        """Values that must never reach a browser."""
        values = [self.api_key, self.client_secret, self._token[1] if self._token else None]
        return [v for v in values if v]

    async def async_credential(self, session: ClientSession) -> str | None:
        """The value for key_param: the static key, or a current OAuth token (None if none can be had)."""
        if not self.token_url:
            return self.api_key
        async with self._token_lock:
            if self._token and self._token[0] > time.time():
                return self._token[1]
            try:
                async with session.post(
                    self.token_url,
                    data={"grant_type": "client_credentials"},
                    auth=BasicAuth(self.client_id or "", self.client_secret or ""),
                    timeout=UPSTREAM_TIMEOUT,
                ) as resp:
                    resp.raise_for_status()
                    body = await resp.json(content_type=None)
                token = str(body["access_token"])
                lifetime = float(body.get("expires_in", 3600))
            except Exception as err:  # noqa: BLE001 - logged, the request goes out without a token
                _LOGGER.warning("%s: no access token from %s: %s", self.slug, self.token_url, type(err).__name__)
                return None
            # renew a little early so a token never expires between check and upstream request
            self._token = (time.time() + max(lifetime - 120, lifetime / 2), token)
            return token


@dataclass
class Settings:
    """Cache and limit settings of the installation."""

    cache_dir: str
    keep_s: float
    cap_bytes: int
    fresh_s: float
    short_s: int
    client_per_min: int
    total_per_min: int
    legacy: bool = False
    min_free_pct: float = 0.0
    pages: frozenset[str] = frozenset()


class Relay:
    """State of one loaded config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        secret: str,
        settings: Settings,
        providers: dict[str, Provider],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.hass = hass
        self.secret = secret
        self.settings = settings
        self.providers = providers
        self.clock = clock
        self.clients: dict[str, cache.Window] = {}
        self.total = cache.Window(settings.total_per_min, clock)
        for provider in providers.values():
            provider.window.clock = clock
        self.memory: dict[str, tuple[float, bytes, str]] = {}
        self.cache_bytes = 0
        # since the entry was loaded; the sensors report them as total_increasing (a reload starts again at 0)
        self.stats = {"hits": 0, "fetches": 0, "limited": 0, "errors": 0}
        self._pruning = False
        self.disk_usage = shutil.disk_usage  # replaced in tests
        self.disk_low = False  # below min_free_pct: frames are relayed but not stored
        self._disk_checked = float("-inf")

    # --- cache upkeep -------------------------------------------------------------------------------------
    async def async_prune(self, _now=None) -> None:
        """Drop expired files, keep the cache under its cap and the disk above its free-space floor."""
        if self._pruning:
            return
        self._pruning = True
        try:
            s = self.settings
            removed, size, low = await self.hass.async_add_executor_job(
                cache.prune, s.cache_dir, s.keep_s, s.cap_bytes, s.min_free_pct, self.disk_usage
            )
        finally:
            self._pruning = False
        self.cache_bytes = size
        if low and not self.disk_low:
            _LOGGER.warning(
                "less than %s %% of the disk is free even without cached frames: relaying without storing",
                self.settings.min_free_pct,
            )
        self.disk_low = low
        self._disk_checked = self.clock()
        if removed:
            _LOGGER.debug("pruned %s files, %s bytes left", removed, size)

    async def _may_store(self) -> bool:
        """False while the disk is below its free-space floor (checked at most every DISK_CHECK_S)."""
        s = self.settings
        if not s.min_free_pct:
            return True
        if self.clock() - self._disk_checked >= DISK_CHECK_S:
            self._disk_checked = self.clock()
            free = await self.hass.async_add_executor_job(cache.free_percent, s.cache_dir, self.disk_usage)
            if free < s.min_free_pct:
                await self.async_prune()
            else:
                self.disk_low = False
        return not self.disk_low

    async def _stored(self, size: int) -> None:
        self.cache_bytes += size
        if self.cache_bytes > self.settings.cap_bytes:
            await self.async_prune()

    # --- request handling ---------------------------------------------------------------------------------
    def _route(self, request: web.Request, rest: str) -> tuple[Provider, str] | web.Response:
        parts = rest.split("/", 2)
        if len(parts) == 3 and hmac.compare_digest(parts[0].encode(), self.secret.encode()):
            slug, path = parts[1], parts[2]
        elif self.settings.legacy and len(parts) >= 2 and parts[0] in self.providers:
            # URLs of the YAML-era integration: no secret, only the page check (a script can fake it)
            slug, path = parts[0], rest.split("/", 1)[1]
            if not self._from_our_page(request):
                return web.Response(status=403, text="only for this Home Assistant's own pages")
        else:
            return web.Response(status=404)
        provider = self.providers.get(slug)
        if provider is None or not _safe_path(path) or not path.startswith(provider.path_prefix):
            return web.Response(status=404)
        return provider, path

    def _from_our_page(self, request: web.Request) -> bool:
        for header in ("Origin", "Referer"):
            value = request.headers.get(header)
            if value and urlsplit(value).hostname in self.settings.pages:
                return True
        return False

    def _may_fetch(self, client: str, provider: Provider) -> bool:
        """Count one upstream fetch; False when the client, the provider or everyone is over the limit."""
        mine = self.clients.get(client)
        if mine is None:
            if len(self.clients) >= MAX_CLIENTS:
                self.clients = {k: w for k, w in self.clients.items() if not _idle(w)}
            mine = self.clients[client] = cache.Window(self.settings.client_per_min, self.clock)
        windows = (mine, provider.window, self.total)
        if any(w.full() for w in windows):
            return False
        for w in windows:
            w.add()
        return True

    async def async_handle(self, request: web.Request, rest: str) -> web.Response:
        routed = self._route(request, rest)
        if isinstance(routed, web.Response):
            return routed
        provider, path = routed
        query = request.query
        kind = next((v for k, v in query.items() if k.lower() == "request"), "").lower()
        if kind not in provider.requests:
            return web.Response(status=400, text="unsupported request")
        s = self.settings
        url = f"{provider.base_url.rstrip('/')}/{path}"
        key = hashlib.sha1(f"{url}?{request.query_string}".encode()).hexdigest()
        file = os.path.join(s.cache_dir, provider.slug, key[:2], key)
        at = cache.frame_time(query) if kind == "getmap" else None
        lasting = at is not None and at < time.time() - s.fresh_s

        if lasting and provider.disk_cache:
            hit = await self.hass.async_add_executor_job(cache.read, file)
            if hit:
                self.stats["hits"] += 1
                return _answer(hit[0], hit[1], int(s.keep_s))
        elif kind == "getcapabilities":
            mem = self.memory.get(key)
            if mem and mem[0] > time.time():
                self.stats["hits"] += 1
                return _answer(mem[1], mem[2], s.short_s)

        if not self._may_fetch(request.remote or "?", provider):
            self.stats["limited"] += 1
            return web.Response(status=429, headers={"Retry-After": "60"})
        params = {k: v for k, v in query.items() if k.lower() != provider.key_param.lower()}
        session = async_get_clientsession(self.hass)
        credential = await provider.async_credential(session)
        if credential:
            params[provider.key_param] = credential
        try:
            async with provider.semaphore, session.get(url, params=params, timeout=UPSTREAM_TIMEOUT) as resp:
                data = await resp.read()
                ctype = resp.headers.get("Content-Type", "application/octet-stream")
                status = resp.status
        except Exception as err:  # noqa: BLE001 - any upstream failure is a 502
            _LOGGER.debug("%s failed: %s", url, type(err).__name__)
            self.stats["errors"] += 1
            return web.Response(status=502)
        self.stats["fetches"] += 1
        image = ctype.startswith("image/")
        if not image:
            # capabilities and error documents may echo the key in URLs: it must not reach the browser
            for secret in provider.secrets:
                data = scrub(data, secret)
        if status != 200:
            self.stats["errors"] += 1
            return web.Response(status=status, body=data, content_type=_mime(ctype))
        # a WMS error comes back as 200 with an XML body: never keep it as a map image
        if lasting and image:
            if provider.disk_cache and await self._may_store():
                await self.hass.async_add_executor_job(cache.write, file, data, ctype)
                await self._stored(len(data))
            return _answer(data, ctype, int(s.keep_s))
        if kind == "getcapabilities":
            now = time.time()
            self.memory = {k: v for k, v in self.memory.items() if v[0] > now}
            self.memory[key] = (now + s.short_s, data, ctype)
        return _answer(data, ctype, s.short_s if (image or kind == "getcapabilities") else 0)


def scrub(data: bytes, secret: str) -> bytes:
    """Remove a key from a body, also in its URL-encoded forms."""
    for form in {secret, quote(secret, safe=""), quote_plus(secret)}:
        data = data.replace(form.encode(), b"")
    return data


def _safe_path(path: str) -> bool:
    if not path or path.startswith("/") or any(c in path for c in "?#\\\r\n\t "):
        return False
    return ".." not in path.split("/") and "//" not in path


def _idle(window: cache.Window) -> bool:
    return not window.events or window.events[-1] <= window.clock() - 60


def _mime(ctype: str) -> str:
    return ctype.split(";")[0].strip() or "application/octet-stream"


def _answer(data: bytes, ctype: str, max_age: int) -> web.Response:
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": f"public, max-age={max_age}" if max_age else "no-store",
        "Referrer-Policy": "no-referrer",
    }
    resp = web.Response(body=data, headers=headers)
    resp.content_type = _mime(ctype)
    return resp


class TileCacheView(HomeAssistantView):
    """No HA login: map libraries load images without the HA token. The secret path segment protects it."""

    url = URL_BASE + "/{rest:.+}"
    name = "api:tile_cache"
    requires_auth = False
    # HA's aiohttp_cors must not handle this route: it asserts no Access-Control-Allow-Origin is set and would
    # turn cross-origin requests (Google Cast, LAN address) into a 500. The answer sets that header itself.
    cors_allowed = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, rest: str) -> web.Response:
        relay: Relay | None = self.hass.data.get(DOMAIN)
        if relay is None:
            return web.Response(status=404)
        return await relay.async_handle(request, rest)

