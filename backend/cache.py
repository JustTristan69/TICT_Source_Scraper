"""
Thread-safe, TTL-based response cache for read endpoints.

Replaces the ad-hoc cache in main.py with a single, well-tested module.
Cache entries are keyed by (path, serialized params) and expire after
a configurable TTL. Invalidation supports prefix-based bulk clears so
that any write touching a collection can drop only the affected entries.
"""

import hashlib
import json
import threading
import time
from typing import Any, Dict, Optional

#: Default time-to-live in seconds for cached responses.
DEFAULT_TTL = 30


class ResponseCache:
    """In-memory cache with TTL expiry and prefix-aware invalidation."""

    def __init__(self, ttl: int = DEFAULT_TTL) -> None:
        self._ttl = ttl
        # key -> {"ts": float, "data": Any, "path": str}
        self._store: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(path: str, params: Dict[str, Any]) -> str:
        raw = path + json.dumps(params, sort_keys=True, default=str)
        return hashlib.md5(raw.encode("utf-8")).hexdigest()

    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Optional[Any]:
        """Return a cached value or None when missing/expired."""
        params = params or {}
        key = self._key(path, params)
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            if (time.time() - entry["ts"]) >= self._ttl:
                self._store.pop(key, None)
                return None
            return entry["data"]

    def set(self, path: str, params: Optional[Dict[str, Any]], data: Any) -> None:
        """Store a value with the current timestamp."""
        params = params or {}
        key = self._key(path, params)
        with self._lock:
            self._store[key] = {"ts": time.time(), "data": data, "path": path}

    def invalidate(self, *prefixes: str) -> int:
        """Drop entries whose cached path starts with any of the given prefixes.

        With no prefixes, every entry is removed. Returns the number of
        entries invalidated.
        """
        with self._lock:
            to_remove = [
                key
                for key, entry in self._store.items()
                if not prefixes or any(
                    entry["path"].startswith(prefix) for prefix in prefixes
                )
            ]
            for key in to_remove:
                self._store.pop(key, None)
            return len(to_remove)

    def clear(self) -> int:
        """Drop every cached entry."""
        with self._lock:
            count = len(self._store)
            self._store.clear()
            return count


# Module-level singleton used by the application.
_cache = ResponseCache()


def cache_get(path: str, params: Optional[Dict[str, Any]] = None):
    return _cache.get(path, params)


def cache_set(path: str, params: Optional[Dict[str, Any]], data: Any) -> None:
    _cache.set(path, params, data)


def cache_invalidate(*prefixes: str) -> int:
    """Invalidate cache entries whose path starts with any given prefix.

    When no prefixes are supplied, the entire cache is cleared (used after
    any mutating operation to guarantee consistency).
    """
    if not prefixes:
        return _cache.clear()
    return _cache.invalidate(*prefixes)