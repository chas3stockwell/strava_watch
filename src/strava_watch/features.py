"""Runner state and tabular features for the pace-decay model."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

import numpy as np

from .schemas import TelemetryIn

MARATHON_KM = 42.195
FEATURE_DIM = 8
DEFAULT_PACE_SEC_PER_KM = 300.0
FEATURE_NAMES = (
    "distance_frac",
    "remaining_frac",
    "rolling_pace_norm",
    "heart_rate_norm",
    "wbgt_norm",
    "elevation_norm",
    "fatigue_prior",
    "heat_prior",
)


@dataclass
class RunnerState:
    race_id: str
    first_event_time: datetime
    first_distance_km: float
    last_event_time: datetime
    last_distance_km: float
    rolling_pace_sec_per_km: float = DEFAULT_PACE_SEC_PER_KM
    elapsed_seconds: float = 0.0
    packets: int = 1
    recent_paces: List[float] = field(default_factory=list)
    last_predicted_pace: Optional[float] = None
    last_predicted_finish_seconds: Optional[int] = None
    last_projection_distance_km: Optional[float] = None
    last_projection_time: Optional[datetime] = None

    @property
    def observed_pace_sec_per_km(self) -> float:
        if self.recent_paces:
            window = self.recent_paces[-3:]
            return float(sum(window) / len(window))
        return self.rolling_pace_sec_per_km


def update_runner_state(
    state: Optional[RunnerState],
    packet: TelemetryIn,
    race_start: Optional[datetime] = None,
) -> RunnerState:
    """Fold one released telemetry packet into rolling runner features."""
    if state is None:
        elapsed = 0.0
        if race_start is not None:
            elapsed = max(0.0, (packet.event_timestamp - race_start).total_seconds())
        elif packet.distance_km > 0.05:
            elapsed = packet.distance_km * DEFAULT_PACE_SEC_PER_KM
        return RunnerState(
            race_id=packet.race_id,
            first_event_time=packet.event_timestamp,
            first_distance_km=packet.distance_km,
            last_event_time=packet.event_timestamp,
            last_distance_km=packet.distance_km,
            elapsed_seconds=elapsed,
        )

    dt = (packet.event_timestamp - state.last_event_time).total_seconds()
    dd = packet.distance_km - state.last_distance_km
    rolling = state.rolling_pace_sec_per_km
    recent = list(state.recent_paces)
    if dt > 0.5 and dd > 0.001:
        instant = dt / dd
        if 120.0 <= instant <= 900.0:
            rolling = 0.65 * rolling + 0.35 * instant
            recent.append(instant)
            recent = recent[-12:]

    if race_start is not None:
        elapsed = max(0.0, (packet.event_timestamp - race_start).total_seconds())
    else:
        elapsed = state.elapsed_seconds + max(dt, 0.0)

    state.last_event_time = packet.event_timestamp
    state.last_distance_km = packet.distance_km
    state.rolling_pace_sec_per_km = rolling
    state.elapsed_seconds = elapsed
    state.packets += 1
    state.recent_paces = recent
    return state


def build_feature_vector(telemetry: TelemetryIn, state: Optional[RunnerState] = None) -> np.ndarray:
    """Return a float32 feature row matching FEATURE_NAMES."""
    distance = max(0.0, float(telemetry.distance_km))
    frac = min(1.0, distance / MARATHON_KM)
    remaining_frac = max(0.0, 1.0 - frac)
    pace = state.rolling_pace_sec_per_km if state is not None else DEFAULT_PACE_SEC_PER_KM
    heat_prior = max(0.0, float(telemetry.wbgt_celsius) - 16.0) / 10.0
    row = np.array(
        [
            frac,
            remaining_frac,
            pace / 300.0,
            float(telemetry.heart_rate_bpm) / 180.0,
            float(telemetry.wbgt_celsius) / 30.0,
            float(telemetry.elevation_gain_m) / 100.0,
            frac ** 1.35,
            heat_prior,
        ],
        dtype=np.float32,
    )
    return row


def features_with_wbgt(
    telemetry: TelemetryIn, state: Optional[RunnerState], wbgt_celsius: float
) -> np.ndarray:
    clone = telemetry.model_copy(update={"wbgt_celsius": wbgt_celsius})
    return build_feature_vector(clone, state)


class RaceClock:
    """Tracks the earliest near-start event time for each race."""

    def __init__(self) -> None:
        self._starts: Dict[str, datetime] = {}

    def observe(self, packet: TelemetryIn) -> Optional[datetime]:
        if packet.distance_km <= 0.25:
            current = self._starts.get(packet.race_id)
            if current is None or packet.event_timestamp < current:
                self._starts[packet.race_id] = packet.event_timestamp
        return self._starts.get(packet.race_id)

    def start_for(self, race_id: str) -> Optional[datetime]:
        return self._starts.get(race_id)

    def clear(self) -> None:
        self._starts.clear()
