"""Pace-decay model runner.

Loads a quantized tabular model exported to ONNX and runs it on CPU with
onnxruntime (batch size 1). The model estimates next-5k pace, WBGT heat-drift
adjustment, and a cardiac-drift risk score from live telemetry.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

import numpy as np

from .config import pace_model_path
from .features import MARATHON_KM, feature_vector
from .schemas import CardiacDriftRisk, TelemetryIn


@dataclass(frozen=True)
class Projection:
    predicted_finish_seconds: int
    next_5k_pace_sec_per_km: int
    heat_drift_adjustment_sec: float
    cardiac_drift_risk: CardiacDriftRisk


class PaceModel(Protocol):
    def predict(self, telemetry: TelemetryIn) -> Projection: ...


def risk_from_score(score: float) -> CardiacDriftRisk:
    if score >= 0.70:
        return CardiacDriftRisk.HIGH
    if score >= 0.42:
        return CardiacDriftRisk.MODERATE
    return CardiacDriftRisk.LOW


def finish_seconds_from_pace(telemetry: TelemetryIn, pace_sec_per_km: float) -> int:
    """Estimate finish time from distance covered and predicted remaining pace.

    Early kilometres are assumed slightly faster than the decayed remaining pace
    so a mid-race snapshot still produces a full marathon clock.
    """
    distance = max(0.0, float(telemetry.distance_km))
    remaining = max(0.0, MARATHON_KM - distance)
    elapsed_pace = max(180.0, pace_sec_per_km * 0.96)
    elapsed = distance * elapsed_pace
    remaining_time = remaining * pace_sec_per_km
    return max(1, int(round(elapsed + remaining_time)))


def ensure_model_artifact(path: Path) -> Path:
    if path.exists():
        return path
    from .train import train_and_export

    return train_and_export(path)


class OnnxPaceModel:
    """ONNX Runtime CPU implementation of the pace-decay model."""

    def __init__(self, model_path: Optional[str] = None) -> None:
        import onnxruntime as ort

        path = Path(model_path) if model_path else pace_model_path()
        path = ensure_model_artifact(path)
        self.model_path = str(path)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.getenv("OMP_NUM_THREADS", "1"))
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(
            self.model_path, sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self._input_name = self._session.get_inputs()[0].name

    def predict(self, telemetry: TelemetryIn) -> Projection:
        features = feature_vector(telemetry).reshape(1, -1)
        outputs = self._session.run(None, {self._input_name: features})
        raw = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
        pace = float(np.clip(raw[0], 180.0, 540.0))
        heat_adj = float(max(0.0, raw[1]))
        risk_score = float(np.clip(raw[2], 0.0, 1.0))
        pace_i = int(round(pace))
        return Projection(
            predicted_finish_seconds=finish_seconds_from_pace(telemetry, pace),
            next_5k_pace_sec_per_km=pace_i,
            heat_drift_adjustment_sec=round(heat_adj, 1),
            cardiac_drift_risk=risk_from_score(risk_score),
        )


def load_default_model() -> OnnxPaceModel:
    return OnnxPaceModel()
