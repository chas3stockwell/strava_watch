"""Projection cache with a 10-second TTL and early invalidation on new telemetry.

Spectators refreshing the same runner's ETA should hit this cache instead of
re-running the model. `ProjectionCache` is the in-memory fallback for local
runs. `RedisProjectionCache` is the production backend: Redis TTL plus explicit
invalidation when a telemetry packet is released for that runner.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

from .config import Settings, load_settings
from .schemas import ProjectionOut

DEFAULT_TTL_SECONDS = 10.0
logger = logging.getLogger(__name__)


class CacheBackend(Protocol):
    def get(self, runner_id: str) -> Optional[Any]: ...
    def set(self, runner_id: str, value: Any) -> None: ...
    def invalidate(self, runner_id: str) -> None: ...


class ProjectionCache:
    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._store: Dict[str, Tuple[float, Any]] = {}

    def get(self, runner_id: str) -> Optional[Any]:
        entry = self._store.get(runner_id)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._store[runner_id]
            return None
        return value

    def set(self, runner_id: str, value: Any) -> None:
        self._store[runner_id] = (self._clock() + self._ttl, value)

    def invalidate(self, runner_id: str) -> None:
        """Called when a new telemetry packet arrives for this runner."""
        self._store.pop(runner_id, None)


def _serialize(value: Any) -> str:
    if isinstance(value, ProjectionOut):
        return value.model_dump_json()
    if hasattr(value, "model_dump"):
        return json.dumps(value.model_dump(mode="json"))
    return json.dumps(value)


def _deserialize(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    data = json.loads(raw)
    if isinstance(data, dict) and "predicted_finish_time" in data and "infra_metadata" in data:
        return ProjectionOut.model_validate(data)
    return data


class RedisProjectionCache:
    """Redis-backed projection cache with TTL and per-runner invalidation."""

    def __init__(
        self,
        client: Any,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        prefix: str = "projection:",
    ) -> None:
        self._client = client
        self.ttl_seconds = float(ttl_seconds)
        self._prefix = prefix

    @classmethod
    def from_url(
        cls,
        url: str,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        prefix: str = "projection:",
    ) -> "RedisProjectionCache":
        import redis

        client = redis.Redis.from_url(url, decode_responses=True)
        return cls(client, ttl_seconds=ttl_seconds, prefix=prefix)

    def _key(self, runner_id: str) -> str:
        return f"{self._prefix}{runner_id}"

    def ping(self) -> bool:
        return bool(self._client.ping())

    def get(self, runner_id: str) -> Optional[Any]:
        raw = self._client.get(self._key(runner_id))
        if raw is None:
            return None
        return _deserialize(raw)

    def set(self, runner_id: str, value: Any) -> None:
        payload = _serialize(value)
        ttl = self.ttl_seconds
        if ttl >= 1 and float(ttl).is_integer():
            self._client.set(self._key(runner_id), payload, ex=int(ttl))
        else:
            self._client.set(self._key(runner_id), payload, px=max(1, int(ttl * 1000)))

    def invalidate(self, runner_id: str) -> None:
        self._client.delete(self._key(runner_id))


def build_cache(settings: Optional[Settings] = None, redis_client: Any = None) -> CacheBackend:
    """Construct the configured cache, falling back to memory when Redis is absent."""
    settings = settings or load_settings()
    if redis_client is not None:
        return RedisProjectionCache(redis_client, ttl_seconds=settings.cache_ttl_seconds)

    if settings.cache_backend == "redis":
        url = settings.redis_url or "redis://localhost:6379/0"
        try:
            cache = RedisProjectionCache.from_url(url, ttl_seconds=settings.cache_ttl_seconds)
            cache.ping()
            return cache
        except Exception as exc:
            if not settings.redis_fallback:
                raise
            logger.warning("Redis unavailable (%s); using in-memory projection cache", exc)
            return ProjectionCache(ttl_seconds=settings.cache_ttl_seconds)

    return ProjectionCache(ttl_seconds=settings.cache_ttl_seconds)
