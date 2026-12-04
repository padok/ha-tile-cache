"""Disk cache helpers (run in the executor) and small pure helpers."""

from __future__ import annotations

import os
import shutil
import time
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime


def free_percent(root: str, usage: Callable = shutil.disk_usage) -> float:
    """Free space of the disk holding root (or its nearest existing parent), in percent."""
    path = os.path.abspath(root)
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    du = usage(path)
    return 100.0 * du.free / du.total if du.total else 100.0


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
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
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


def write(path: str, data: bytes, ctype: str) -> None:
    """Store a body and its content type; the body appears atomically."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    with open(path + ".type", "w", encoding="utf-8") as f:
        f.write(ctype)
    os.replace(tmp, path)


def frame_time(query: Mapping[str, str]) -> float | None:
    """The WMS TIME parameter as a POSIX timestamp (None when missing, a range or unparsable)."""
    value = next((v for k, v in query.items() if k.lower() == "time"), None)
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


class Window:
    """Counts events in a sliding one-minute window."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.clock = clock
        self.events: deque[float] = deque()

    def _trim(self, now: float) -> None:
        while self.events and self.events[0] <= now - 60:
            self.events.popleft()

    def full(self) -> bool:
        self._trim(self.clock())
        return len(self.events) >= self.limit

    def add(self) -> None:
        self.events.append(self.clock())
