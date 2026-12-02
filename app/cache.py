"""Best-effort Redis cache. Redis is an optimisation, never a dependency:
every failure degrades to a direct DB read (availability over cache freshness)."""
import hashlib
import json
import logging
from typing import Any

import redis

from app.config import get_settings

log = logging.getLogger(__name__)
_VERSION_KEY = "resources:version"


class Cache:
    def __init__(self, client: "redis.Redis | None"):
        self._r = client

    def _safe(self, fn, default=None):
        if self._r is None:
            return default
        try:
            return fn()
        except redis.RedisError as exc:
            log.warning("cache unavailable, falling back to DB: %s", exc)
            return default

    def _version(self) -> str | None:
        """Current namespace version, or None when the cache is unusable."""
        if self._r is None:
            return None
        try:
            return self._r.get(_VERSION_KEY) or "0"
        except redis.RedisError as exc:
            log.warning("cache unavailable, falling back to DB: %s", exc)
            return None

    def ping(self) -> bool:
        return bool(self._safe(lambda: self._r.ping(), False))

    def _key(self, namespace: str, params: dict) -> str | None:
        version = self._version()
        if version is None:
            return None
        digest = hashlib.md5(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()
        return f"{namespace}:v{version}:{digest}"

    def get(self, namespace: str, params: dict) -> Any | None:
        key = self._key(namespace, params)
        raw = self._safe(lambda: self._r.get(key)) if key else None
        return json.loads(raw) if raw else None

    def set(self, namespace: str, params: dict, value: Any) -> None:
        key = self._key(namespace, params)
        if key:
            ttl = get_settings().cache_ttl_seconds
            self._safe(lambda: self._r.setex(key, ttl, json.dumps(value, default=str)))

    def invalidate_resources(self) -> None:
        """Bump the namespace version: O(1) invalidation of all cached resource reads."""
        self._safe(lambda: self._r.incr(_VERSION_KEY))


_cache: Cache | None = None


def get_cache() -> Cache:
    global _cache
    if _cache is None:
        url = get_settings().redis_url
        client = redis.Redis.from_url(
            url, socket_timeout=0.3, socket_connect_timeout=0.3, decode_responses=True
        ) if url else None
        _cache = Cache(client)
    return _cache
