"""Pack-level prediction-error detection and recalibration.

After each released telemetry packet the detector compares observed split pace
with the model's raw remaining-pace prediction. When the pack median error
exceeds 3%, projections are scaled by the observed/predicted ratio so a sudden
WBGT step (Scenario B) is absorbed within the 180-second SLA.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Optional

ERROR_THRESHOLD = 0.03
MIN_RUNNERS = 3
MIN_PACKETS = 8
MIN_DISTANCE_KM = 5.0


@dataclass
class RunnerDriftSample:
    error: float
    observed_pace: float
    predicted_pace: float
    event_time: datetime
    distance_km: float


@dataclass
class RaceDriftState:
    samples: Dict[str, RunnerDriftSample] = field(default_factory=dict)
    flagged: bool = False
    flagged_at: Optional[datetime] = None
    recalibrated: bool = False
    pack_scale: float = 1.0
    pack_error: float = 0.0
    first_sample_at: Optional[datetime] = None


class DriftDetector:
    def __init__(
        self,
        error_threshold: float = ERROR_THRESHOLD,
        min_runners: int = MIN_RUNNERS,
    ) -> None:
        self.error_threshold = error_threshold
        self.min_runners = min_runners
        self._races: Dict[str, RaceDriftState] = {}

    def race(self, race_id: str) -> RaceDriftState:
        return self._races.setdefault(race_id, RaceDriftState())

    def pack_scale(self, race_id: str) -> float:
        return self.race(race_id).pack_scale

    def observe(
        self,
        race_id: str,
        runner_id: str,
        event_time: datetime,
        distance_km: float,
        observed_pace: float,
        predicted_pace: float,
        packets: int,
        detection_error: Optional[float] = None,
        scale_pace: Optional[float] = None,
    ) -> RaceDriftState:
        state = self.race(race_id)
        if (
            packets < MIN_PACKETS
            or distance_km < MIN_DISTANCE_KM
            or predicted_pace <= 0
            or observed_pace <= 0
        ):
            return state
        pace_error = abs(observed_pace - predicted_pace) / predicted_pace
        # Prefer finish-time / published-projection error when the caller
        # supplies it; raw pace error is the fallback for early packets.
        error = pace_error if detection_error is None else detection_error
        state.samples[runner_id] = RunnerDriftSample(
            error=error,
            observed_pace=scale_pace if scale_pace and scale_pace > 0 else observed_pace,
            predicted_pace=predicted_pace,
            event_time=event_time,
            distance_km=distance_km,
        )
        if state.first_sample_at is None:
            state.first_sample_at = event_time
        if len(state.samples) < self.min_runners:
            return state

        errors = sorted(sample.error for sample in state.samples.values())
        mid = len(errors) // 2
        pack_error = errors[mid] if len(errors) % 2 else 0.5 * (errors[mid - 1] + errors[mid])
        state.pack_error = pack_error
        if pack_error > self.error_threshold:
            if not state.flagged:
                state.flagged = True
                state.flagged_at = event_time
            if not state.recalibrated:
                ratios = [
                    sample.observed_pace / sample.predicted_pace
                    for sample in state.samples.values()
                    if sample.predicted_pace > 0
                ]
                ratios.sort()
                rmid = len(ratios) // 2
                scale = ratios[rmid] if len(ratios) % 2 else 0.5 * (ratios[rmid - 1] + ratios[rmid])
                state.recalibrated = True
                state.pack_scale = float(min(1.6, max(0.7, scale)))
        return state

    def clear(self) -> None:
        self._races.clear()
