"""Event-time watermark buffer for out-of-order telemetry.

Packets are ordered by device event_timestamp, not server arrival time.
A packet is released to the feature pipeline only once the watermark
(max event time seen minus the lateness window) has passed it. Packets that
arrive later than the window are dropped and counted, so rolling pace
features are not corrupted by late tunnel-dropout bursts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, List, Optional, Tuple

DEFAULT_LATENESS = timedelta(seconds=30)


@dataclass
class WatermarkBuffer:
    lateness: timedelta = DEFAULT_LATENESS
    _pending: List[Tuple[datetime, Any]] = field(default_factory=list)
    _max_event_time: Optional[datetime] = None
    _watermark: Optional[datetime] = None
    late_dropped: int = 0

    @property
    def watermark(self) -> Optional[datetime]:
        return self._watermark

    def add(self, event_time: datetime, payload: Any) -> List[Any]:
        """Add one packet. Returns payloads now safe to release, in event-time order."""
        if self._watermark is not None and event_time <= self._watermark:
            self.late_dropped += 1
            return []

        self._pending.append((event_time, payload))
        self._pending.sort(key=lambda item: item[0])

        if self._max_event_time is None or event_time > self._max_event_time:
            self._max_event_time = event_time
            self._watermark = event_time - self.lateness

        released = [p for t, p in self._pending if t <= self._watermark]
        self._pending = [(t, p) for t, p in self._pending if t > self._watermark]
        return released
