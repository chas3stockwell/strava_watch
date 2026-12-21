"""Shared marathon pace-decay physics used for training labels and replay."""

from __future__ import annotations

import numpy as np

from .features import MARATHON_KM

# Typical training-world heat response (model learns this).
TRAIN_HEAT_PER_C = 0.012
# Extreme dry-heat response used by Scenario B ground truth (Luxor).
EXTREME_HEAT_PER_C = 0.022
HEAT_BASELINE_C = 16.0


def fatigue_factor(distance_km: float | np.ndarray) -> float | np.ndarray:
    frac = np.clip(np.asarray(distance_km, dtype=np.float64) / MARATHON_KM, 0.0, 1.0)
    return 1.0 + 0.055 * np.power(frac, 1.35)


def heat_factor(wbgt_celsius: float | np.ndarray, per_degree: float = TRAIN_HEAT_PER_C):
    excess = np.maximum(0.0, np.asarray(wbgt_celsius, dtype=np.float64) - HEAT_BASELINE_C)
    return 1.0 + excess * per_degree


def cardiac_factor(heart_rate_bpm: float | np.ndarray):
    excess = np.maximum(0.0, np.asarray(heart_rate_bpm, dtype=np.float64) - 158.0)
    return 1.0 + excess * 0.0022


def elevation_factor(elevation_gain_m: float | np.ndarray):
    return 1.0 + np.maximum(0.0, np.asarray(elevation_gain_m, dtype=np.float64)) / 8000.0


def remaining_pace_sec_per_km(
    distance_km,
    base_pace_sec_per_km,
    heart_rate_bpm,
    wbgt_celsius,
    elevation_gain_m,
    heat_per_degree: float = TRAIN_HEAT_PER_C,
):
    """Instantaneous remaining pace after fatigue, heat, cardiac, and elevation."""
    pace = (
        np.asarray(base_pace_sec_per_km, dtype=np.float64)
        * fatigue_factor(distance_km)
        * heat_factor(wbgt_celsius, heat_per_degree)
        * cardiac_factor(heart_rate_bpm)
        * elevation_factor(elevation_gain_m)
    )
    return pace
