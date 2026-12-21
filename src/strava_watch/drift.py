"""Prediction-error drift detection and pack-level recalibration.

When observed pace diverges from the last projection by more than 3%, the
detector flags the race pack and applies a multiplicative recalibration so
subsequent ETAs track the new conditions (Scenario B: WBGT step at km 20).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import Dict, List, Optional

ERROR_THRESHOLD = 0.03
MIN_DISTANCE_DELTA_KM = 0.08
MIN_TIME_DELTA_SEC = 20.0


@dataclass
class RunnerDriftState:
    last_distance_km: Optional[float] = None
    last_event_time: Optional[datetime] = None
    last_predicted_pace: Optional[float] = None
    last_error: float = 0.0
    last_ratio: Optional[float] = None


@dataclass
class RaceDriftState:
    runners: Dict[str, RunnerDriftState] = field(default_factory=dict)
    detected: bool = False
    detected_at: Optional[datetime] = None
    pack_error: float = 0.0
    recalibration_factor: float = 1.0
    samples: int = 0


class DriftMonitor:
    def __init__(self, error_threshold: float = ERROR_THRESHOLD) -> None:
        self.error_threshold = error_threshold
        self._races: Dict[str, RaceDriftState] = {}

    def reset(self) -> None:
        self._races.clear()

    def race_state(self, race_id: str) -> RaceDriftState:
        return self._races.setdefault(race_id, RaceDriftState())

    def record_prediction(self, race_id: str, runner_id: str, pace_sec_per_km: float) -> None:
        runner = self.race_state(race_id).runners.setdefault(runner_id, RunnerDriftState())
        runner.last_predicted_pace = float(pace_sec_per_km)

    def observe_telemetry(
        self,
        race_id: str,
        runner_id: str,
        distance_km: float,
        event_time: datetime,
    ) -> Optional[float]:
        """Update observed pace error. Returns the runner error fraction if measurable."""
        race = self.race_state(race_id)
        runner = race.runners.setdefault(runner_id, RunnerDriftState())
        error: Optional[float] = None

        if (
            runner.last_distance_km is not None
            and runner.last_event_time is not None
            and runner.last_predicted_pace
        ):
            delta_km = float(distance_km) - runner.last_distance_km
            delta_sec = (event_time - runner.last_event_time).total_seconds()
            if delta_km >= MIN_DISTANCE_DELTA_KM and delta_sec >= MIN_TIME_DELTA_SEC:
                actual_pace = delta_sec / delta_km
                predicted = runner.last_predicted_pace
                error = abs(actual_pace - predicted) / predicted
                runner.last_error = error
                runner.last_ratio = actual_pace / predicted
                race.samples += 1

        runner.last_distance_km = float(distance_km)
        runner.last_event_time = event_time
        self._refresh_pack(race, event_time)
        return error

    def _refresh_pack(self, race: RaceDriftState, event_time: datetime) -> None:
        errors: List[float] = [
            runner.last_error for runner in race.runners.values() if runner.last_error > 0.0
        ]
        ratios: List[float] = [
            runner.last_ratio
            for runner in race.runners.values()
            if runner.last_ratio is not None
        ]
        if errors:
            race.pack_error = float(median(errors))
        if race.pack_error > self.error_threshold:
            if not race.detected:
                race.detected = True
                race.detected_at = event_time
            if ratios:
                race.recalibration_factor = float(median(ratios))

    def recalibration_factor(self, race_id: str) -> float:
        return self.race_state(race_id).recalibration_factor

    def detected(self, race_id: str) -> bool:
        return self.race_state(race_id).detected

    def pack_error(self, race_id: str) -> float:
        return self.race_state(race_id).pack_error
