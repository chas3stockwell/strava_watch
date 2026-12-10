"""Projection cache with a 10-second TTL and early invalidation on new telemetry.

Spectators refreshing the same runner's ETA should hit this cache instead of
re-running the model. This is an in-memory implementation; a Redis-backed
class with the same interface can replace it in production.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional, Tuple

DEFAULT_TTL_SECONDS = 10.0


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
