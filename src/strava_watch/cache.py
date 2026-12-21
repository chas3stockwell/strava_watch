"""Projection cache with a 10-second TTL and early invalidation on new telemetry.

Spectators refreshing the same runner's ETA should hit this cache instead of
re-running the model. Redis is used when REDIS_URL is set (Memorystore or local
Redis). The in-memory cache is the fallback when Redis is not configured.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

from .config import cache_ttl_seconds, redis_url

DEFAULT_TTL_SECONDS = 10.0
logger = logging.getLogger(__name__)


class CacheBackend(Protocol):
    def get(self, runner_id: str) -> Optional[Any]: ...
    def set(self, runner_id: str, value: Any) -> None: ...
    def invalidate(self, runner_id: str) -> None: ...
    def clear(self) -> None: ...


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

    def clear(self) -> None:
        self._store.clear()


def _serialize(value: Any) -> str:
    if hasattr(value, "model_dump"):
        return json.dumps({"_kind": "projection", "payload": value.model_dump(mode="json")})
    return json.dumps({"_kind": "raw", "payload": value})


def _deserialize(raw: str) -> Any:
    data = json.loads(raw)
    if data.get("_kind") == "projection":
        from .schemas import ProjectionOut

        return ProjectionOut.model_validate(data["payload"])
    return data.get("payload")


class RedisProjectionCache:
    """Redis-backed projection cache. Compatible with Memorystore and local Redis."""

    def __init__(
        self,
        client: Any,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        prefix: str = "strava_watch:proj:",
    ) -> None:
        self._client = client
        self._ttl = max(1, int(round(ttl_seconds)))
        self._prefix = prefix

    def _key(self, runner_id: str) -> str:
        return f"{self._prefix}{runner_id}"

    def get(self, runner_id: str) -> Optional[Any]:
        raw = self._client.get(self._key(runner_id))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return _deserialize(raw)

    def set(self, runner_id: str, value: Any) -> None:
        self._client.set(self._key(runner_id), _serialize(value), ex=self._ttl)

    def invalidate(self, runner_id: str) -> None:
        self._client.delete(self._key(runner_id))

    def clear(self) -> None:
        keys = list(self._client.scan_iter(match=f"{self._prefix}*"))
        if keys:
            self._client.delete(*keys)


def build_cache(
    ttl_seconds: Optional[float] = None,
    client: Any = None,
) -> CacheBackend:
    ttl = DEFAULT_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    if client is not None:
        return RedisProjectionCache(client, ttl_seconds=ttl)
    url = redis_url()
    if not url:
        return ProjectionCache(ttl_seconds=ttl)
    try:
        import redis

        redis_client = redis.Redis.from_url(url, decode_responses=True)
        redis_client.ping()
        logger.info("using Redis projection cache")
        return RedisProjectionCache(redis_client, ttl_seconds=ttl)
    except Exception as exc:  # pragma: no cover - depends on live Redis
        logger.warning("Redis unavailable (%s); falling back to in-memory cache", exc)
        return ProjectionCache(ttl_seconds=ttl)


def default_ttl() -> float:
    return cache_ttl_seconds()
