"""Small in-memory LRU cache for engine output.

The cache stores only the raw engine result for a protected segment.  It never
stores user data on disk and never bypasses placeholder validation, Persian
normalization, rewriting or quality checks.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    entries: int = 0
    max_entries: int = 256
    evictions: int = 0

    @property
    def lookups(self) -> int:
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        return round(self.hits / self.lookups, 4) if self.lookups else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "entries": self.entries,
            "max_entries": self.max_entries,
            "evictions": self.evictions,
            "hit_rate": self.hit_rate,
            "lookups": self.lookups,
        }


class TranslationCache:
    def __init__(self, max_entries: int = 256) -> None:
        self.max_entries = max(0, int(max_entries))
        self._data: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.RLock()
        self.stats = CacheStats(max_entries=self.max_entries)
        self.stats.entries = 0

    @staticmethod
    def make_key(text: str, *, engine: str = "", threads: int = 2, salt: str = "") -> str:
        h = hashlib.sha256()
        h.update(str(engine).encode("utf-8", "replace"))
        h.update(b"\x1f")
        h.update(str(threads).encode("ascii", "replace"))
        h.update(b"\x1f")
        h.update(str(salt).encode("utf-8", "replace"))
        h.update(b"\x1f")
        h.update(str(text).encode("utf-8", "replace"))
        return h.hexdigest()

    def get(self, key: str) -> str | None:
        if self.max_entries <= 0:
            self.stats.misses += 1
            return None
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.stats.hits += 1
                return self._data[key]
            self.stats.misses += 1
            return None

    def put(self, key: str, value: str) -> None:
        if self.max_entries <= 0:
            return
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = value
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
                self.stats.evictions += 1
            self.stats.entries = len(self._data)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.stats.entries = 0

    def stats_dict(self) -> dict[str, Any]:
        with self._lock:
            self.stats.entries = len(self._data)
            return self.stats.to_dict()


@dataclass
class ResourceSnapshot:
    available_bytes: int = 0
    total_bytes: int = 0
    rss_bytes: int = 0
    cpu_percent: float = 0.0
    low_memory: bool = False
    detail: str = ""


def current_resource_snapshot() -> ResourceSnapshot:
    """psutil-backed snapshot used by the pipeline and dashboard."""
    try:
        import psutil  # local import keeps import time low

        vm = psutil.virtual_memory()
        proc = psutil.Process()
        rss = proc.memory_info().rss
        return ResourceSnapshot(
            available_bytes=int(vm.available),
            total_bytes=int(vm.total),
            rss_bytes=int(rss),
            cpu_percent=float(psutil.cpu_percent(interval=None)),
        )
    except Exception:
        return ResourceSnapshot()


def effective_batch_size(desired: int, *, ram_warning_mb: int = 600, low_memory_batch_size: int = 1) -> tuple[int, bool]:
    """Reduce batch size automatically when free RAM is low."""
    desired = max(1, int(desired or 1))
    snap = current_resource_snapshot()
    if not snap.available_bytes:
        return desired, False
    threshold = max(800 * 1024 * 1024, int(ram_warning_mb) * 1024 * 1024)
    if snap.available_bytes < threshold:
        return max(1, min(desired, int(low_memory_batch_size or 1))), True
    return desired, False
