"""Disk cache helpers (run in the executor) and small pure helpers."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime

# Only files with this layout are ever deleted: <root>/<provider>/<2 hex>/<40 hex>[.type], plus our temp files.
# A cache folder set to a folder that holds other files (/media, /share) never loses those.
_BUCKET = re.compile(r"^[0-9a-f]{2}$")
_FILE = re.compile(r"^[0-9a-f]{40}(\.type)?$|^\.[0-9a-f]{40}\.[A-Za-z0-9_]+\.tmp$")


def free_percent(root: str, usage: Callable = shutil.disk_usage) -> float:
    """Free space of the disk holding root (or its nearest existing parent), in percent."""
    path = os.path.abspath(root)
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    du = usage(path)
    return 100.0 * du.free / du.total if du.total else 100.0


def cache_files(root: str) -> Iterator[str]:
    """Paths of the files the cache owns under root."""
    try:
        providers = list(os.scandir(root))
    except OSError:
        return
    for provider in providers:
        if not provider.is_dir(follow_symlinks=False):
            continue
        try:
            buckets = [b for b in os.scandir(provider.path) if _BUCKET.match(b.name) and b.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for bucket in buckets:
            try:
                names = os.listdir(bucket.path)
            except OSError:
                continue
            for name in names:
                if _FILE.match(name):
                    yield os.path.join(bucket.path, name)


def prune(
    root: str, keep_s: float, cap: int, min_free: float = 0.0, usage: Callable = shutil.disk_usage
) -> tuple[int, int, bool]:
    """Remove files older than keep_s, then the oldest until the cache is at 80 % of cap, then the oldest until
    at least min_free percent of the disk is free (0 = no disk rule).

    Returns (files removed, bytes left, disk still below min_free).
    """
    if not os.path.isdir(root):
        return 0, 0, bool(min_free) and free_percent(root, usage) < min_free
    cutoff = time.time() - keep_s
    removed = 0
    kept: list[tuple[float, int, str]] = []
    for path in cache_files(root):
        try:
            st = os.stat(path)
            if st.st_mtime < cutoff:
                os.remove(path)
                removed += 1
            else:
                kept.append((st.st_mtime, st.st_size, path))
        except OSError:
            pass
    kept.sort()
    size = sum(k[1] for k in kept)

    def drop_oldest() -> int | None:
        """Delete the oldest kept file; its size, or None when nothing is left."""
        nonlocal size, removed
        while kept:
            _mtime, length, path = kept.pop(0)
            try:
                os.remove(path)
            except OSError:
                continue
            size -= length
            removed += 1
            return length
        return None

    if size > cap:
        while size > cap * 0.8 and drop_oldest() is not None:
            pass
    low = False
    if min_free:
        du = usage(root)
        need = min_free / 100 * du.total - du.free
        freed = 0
        while freed < need:
            length = drop_oldest()
            if length is None:
                break
            freed += length
        low = freed < need
    return removed, size, low


def read(path: str) -> tuple[bytes, str] | None:
    """Return (body, content type) of a cached file, or None."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        with open(path + ".type", encoding="utf-8") as f:
            ctype = f.read().strip()
    except OSError:
        return None
    return data, ctype


def _write_atomic(path: str, data: bytes) -> None:
    """Write via a temp file of our own: concurrent writers of the same frame never share one."""
    folder, name = os.path.split(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{name.split('.')[0]}.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write(path: str, data: bytes, ctype: str) -> None:
    """Store a body and its content type. The type goes first, so a body is never there without it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write_atomic(path + ".type", ctype.encode())
    _write_atomic(path, data)


def frame_time(query: Mapping[str, str]) -> float | None:
    """The WMS TIME parameter as a POSIX timestamp (None when missing, a range or unparsable)."""
    value = next((v for k, v in query.items() if k.lower() == "time"), None)
    if not value:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    # WMS times are UTC; one without a zone must not be read as the server's local time
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()


class Window:
    """Counts events in a sliding one-minute window."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.clock = clock
        self.events: deque[float] = deque()

    def _trim(self, now: float) -> None:
        while self.events and self.events[0] <= now - 60:
            self.events.popleft()

    def recent(self) -> deque[float]:
        """The events of the last minute."""
        self._trim(self.clock())
        return self.events

    def full(self) -> bool:
        self._trim(self.clock())
        return len(self.events) >= self.limit

    def add(self) -> None:
        self.events.append(self.clock())
