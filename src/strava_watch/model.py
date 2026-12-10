"""Pace-decay model runner.

The production path loads a quantized tabular model exported to ONNX and runs
it on CPU with onnxruntime (batch size 1, network-bound). Until a trained model
exists, `StubPaceModel` returns a fixed projection so the API can be exercised.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .schemas import CardiacDriftRisk, TelemetryIn


@dataclass(frozen=True)
class Projection:
    predicted_finish_seconds: int
    next_5k_pace_sec_per_km: int
    heat_drift_adjustment_sec: float
    cardiac_drift_risk: CardiacDriftRisk


class PaceModel(Protocol):
    def predict(self, telemetry: TelemetryIn) -> Projection: ...


class StubPaceModel:
    """Placeholder model. Replace with an ONNX-backed implementation."""

    def predict(self, telemetry: TelemetryIn) -> Projection:
        heat_adjust = max(0.0, (telemetry.wbgt_celsius - 16.0) * 0.5)
        risk = CardiacDriftRisk.LOW
        if telemetry.heart_rate_bpm >= 175:
            risk = CardiacDriftRisk.HIGH
        elif telemetry.heart_rate_bpm >= 160:
            risk = CardiacDriftRisk.MODERATE
        return Projection(
            predicted_finish_seconds=2 * 3600 + 58 * 60 + 14,
            next_5k_pace_sec_per_km=254,
            heat_drift_adjustment_sec=round(heat_adjust, 1),
            cardiac_drift_risk=risk,
        )


class OnnxPaceModel:
    """Stub for the ONNX Runtime CPU implementation."""

    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        raise NotImplementedError("ONNX model loading is not implemented yet")
