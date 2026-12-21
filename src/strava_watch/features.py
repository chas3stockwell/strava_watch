"""Shared feature layout for training and ONNX inference."""

from __future__ import annotations

from typing import List, Sequence

import numpy as np

from .schemas import TelemetryIn

MARATHON_KM = 42.195
FEATURE_NAMES: Sequence[str] = (
    "distance_km",
    "elevation_gain_m",
    "heart_rate_bpm",
    "wbgt_celsius",
    "remaining_km",
    "progress",
    "heat_excess_c",
    "hr_load",
)
N_FEATURES = len(FEATURE_NAMES)
OUTPUT_NAMES: Sequence[str] = (
    "next_5k_pace_sec_per_km",
    "heat_drift_adjustment_sec",
    "cardiac_risk_score",
)


def heat_excess_c(wbgt_celsius: float) -> float:
    return max(0.0, float(wbgt_celsius) - 16.0)


def feature_vector(telemetry: TelemetryIn) -> np.ndarray:
    distance = float(telemetry.distance_km)
    remaining = max(0.0, MARATHON_KM - distance)
    progress = min(1.0, distance / MARATHON_KM)
    heat = heat_excess_c(telemetry.wbgt_celsius)
    hr_load = max(0.0, float(telemetry.heart_rate_bpm) - 150.0) * progress
    return np.array(
        [
            distance,
            float(telemetry.elevation_gain_m),
            float(telemetry.heart_rate_bpm),
            float(telemetry.wbgt_celsius),
            remaining,
            progress,
            heat,
            hr_load,
        ],
        dtype=np.float32,
    )


def physics_labels(
    distance_km: float,
    elevation_gain_m: float,
    heart_rate_bpm: float,
    wbgt_celsius: float,
) -> List[float]:
    """Synthetic but realistic marathon labels used to train the tabular model.

    Pace decays with distance, elevation, WBGT heat load, and cardiac drift.
    Heat adjustment is seconds per km above a 16 °C WBGT baseline. Cardiac risk
    rises with heart rate, race progress, and heat.
    """
    progress = min(1.0, max(0.0, distance_km / MARATHON_KM))
    heat = heat_excess_c(wbgt_celsius)
    base_pace = 245.0
    decay = 22.0 * (progress ** 1.35)
    elev = elevation_gain_m * 0.035
    heat_pace = heat * (0.45 + 1.05 * progress)
    cardiac_pace = max(0.0, heart_rate_bpm - 155.0) * 0.14 * progress
    pace = base_pace + decay + elev + heat_pace + cardiac_pace
    heat_adj = heat * (1.15 + 0.85 * progress)
    risk = (
        0.45 * min(1.0, max(0.0, (heart_rate_bpm - 145.0) / 40.0))
        + 0.30 * progress
        + 0.25 * min(1.0, heat / 14.0)
    )
    risk = min(1.0, max(0.0, risk))
    return [pace, heat_adj, risk]
