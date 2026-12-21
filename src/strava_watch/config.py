"""Environment configuration for cache, model, and region."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def default_model_path() -> Path:
    return Path(__file__).resolve().parents[2] / "models" / "pace_decay.onnx"


def redis_url() -> Optional[str]:
    value = os.getenv("REDIS_URL", "").strip()
    return value or None


def pace_model_path() -> Path:
    override = os.getenv("PACE_MODEL_PATH", "").strip()
    if override:
        return Path(override)
    return default_model_path()


def served_region_override() -> Optional[str]:
    value = os.getenv("STRAVA_WATCH_REGION", "").strip()
    return value or None


def cache_ttl_seconds() -> float:
    raw = os.getenv("CACHE_TTL_SECONDS", "10").strip()
    try:
        return float(raw)
    except ValueError:
        return 10.0
