"""Pace-decay model runner.

The production path loads a quantized tabular model exported to ONNX and runs
it on CPU with onnxruntime (batch size 1). `StubPaceModel` remains available as
a deterministic test double.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

import numpy as np

from .features import (
    MARATHON_KM,
    RunnerState,
    build_feature_vector,
    features_with_wbgt,
)
from .physics import HEAT_BASELINE_C
from .schemas import CardiacDriftRisk, TelemetryIn
from .train_model import ensure_model


@dataclass(frozen=True)
class Projection:
    predicted_finish_seconds: int
    next_5k_pace_sec_per_km: int
    heat_drift_adjustment_sec: float
    cardiac_drift_risk: CardiacDriftRisk
    remaining_pace_sec_per_km: float = 0.0


class PaceModel(Protocol):
    def predict(
        self,
        telemetry: TelemetryIn,
        state: Optional[RunnerState] = None,
        pack_scale: float = 1.0,
    ) -> Projection: ...


def cardiac_drift_risk(
    telemetry: TelemetryIn, state: Optional[RunnerState] = None
) -> CardiacDriftRisk:
    hr = telemetry.heart_rate_bpm
    frac = min(1.0, telemetry.distance_km / MARATHON_KM)
    pace = state.rolling_pace_sec_per_km if state is not None else 300.0
    expected_hr = 150.0 + max(0.0, (320.0 - pace) * 0.18) + frac * 10.0
    decoupling = hr - expected_hr
    if hr >= 175 or (frac >= 0.55 and decoupling >= 18):
        return CardiacDriftRisk.HIGH
    if hr >= 160 or decoupling >= 10:
        return CardiacDriftRisk.MODERATE
    return CardiacDriftRisk.LOW


def _finish_seconds(
    telemetry: TelemetryIn,
    state: Optional[RunnerState],
    remaining_pace: float,
) -> int:
    remaining_km = max(0.0, MARATHON_KM - float(telemetry.distance_km))
    if state is not None:
        elapsed = state.elapsed_seconds
    elif telemetry.distance_km > 0.05:
        elapsed = telemetry.distance_km * (state.rolling_pace_sec_per_km if state else 300.0)
    else:
        elapsed = 0.0
    total = elapsed + remaining_km * remaining_pace
    return max(0, int(round(total)))


class StubPaceModel:
    """Deterministic placeholder used only as a test double."""

    def predict(
        self,
        telemetry: TelemetryIn,
        state: Optional[RunnerState] = None,
        pack_scale: float = 1.0,
    ) -> Projection:
        heat_adjust = max(0.0, (telemetry.wbgt_celsius - 16.0) * 0.5)
        pace = 254 * pack_scale
        return Projection(
            predicted_finish_seconds=2 * 3600 + 58 * 60 + 14,
            next_5k_pace_sec_per_km=int(round(pace)),
            heat_drift_adjustment_sec=round(heat_adjust, 1),
            cardiac_drift_risk=cardiac_drift_risk(telemetry, state),
            remaining_pace_sec_per_km=pace,
        )


class OnnxPaceModel:
    """ONNX Runtime CPU implementation of the tabular pace-decay model."""

    def __init__(self, model_path: str | Path) -> None:
        import onnxruntime as ort

        self.model_path = str(ensure_model(Path(model_path)))
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            self.model_path, sess_options=so, providers=["CPUExecutionProvider"]
        )
        self._input_name = self._session.get_inputs()[0].name
        self.last_inference_latency_ms = 0.0

    def _infer_pace(self, features: np.ndarray) -> float:
        batch = np.asarray(features, dtype=np.float32).reshape(1, -1)
        t0 = time.perf_counter()
        outputs = self._session.run(None, {self._input_name: batch})
        self.last_inference_latency_ms = (time.perf_counter() - t0) * 1000.0
        pace = float(np.asarray(outputs[0]).reshape(-1)[0])
        return float(np.clip(pace, 150.0, 720.0))

    def predict(
        self,
        telemetry: TelemetryIn,
        state: Optional[RunnerState] = None,
        pack_scale: float = 1.0,
    ) -> Projection:
        features = build_feature_vector(telemetry, state)
        raw_pace = self._infer_pace(features)
        baseline_pace = self._infer_pace(features_with_wbgt(telemetry, state, HEAT_BASELINE_C))
        remaining_km = max(0.0, MARATHON_KM - float(telemetry.distance_km))
        heat_adjust = remaining_km * (raw_pace - baseline_pace)
        scaled = raw_pace * max(pack_scale, 0.5)
        next_5k = scaled
        if telemetry.distance_km + 5.0 < MARATHON_KM:
            # Mild extra decay over the next 5 km as fatigue accumulates.
            next_5k = scaled * 1.012
        return Projection(
            predicted_finish_seconds=_finish_seconds(telemetry, state, scaled),
            next_5k_pace_sec_per_km=int(round(next_5k)),
            heat_drift_adjustment_sec=round(float(heat_adjust), 1),
            cardiac_drift_risk=cardiac_drift_risk(telemetry, state),
            remaining_pace_sec_per_km=scaled,
        )


def load_default_model(model_path: str | Path | None = None) -> OnnxPaceModel:
    path = Path(model_path) if model_path is not None else ensure_model()
    return OnnxPaceModel(path)
