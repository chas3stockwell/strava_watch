"""Runtime configuration loaded from the environment.

Credentials and connection strings stay in the environment or a local `.env`
file. Nothing secret is stored in the repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

DEFAULT_TTL_SECONDS = 10.0
DEFAULT_REGION = "us-east-1"


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_model_path() -> Path:
    env = os.environ.get("ONNX_MODEL_PATH")
    if env:
        return Path(env)
    return repo_root() / "models" / "pace_decay.onnx"


@dataclass(frozen=True)
class Settings:
    cache_backend: str
    redis_url: Optional[str]
    cache_ttl_seconds: float
    onnx_model_path: Path
    region: str
    redis_fallback: bool


def load_settings() -> Settings:
    redis_url = os.environ.get("REDIS_URL") or None
    backend = os.environ.get("CACHE_BACKEND", "").strip().lower()
    if not backend:
        backend = "redis" if redis_url else "memory"
    ttl = float(os.environ.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS))
    region = os.environ.get("STRAVA_WATCH_REGION", DEFAULT_REGION)
    fallback = os.environ.get("CACHE_REDIS_FALLBACK", "1") != "0"
    return Settings(
        cache_backend=backend,
        redis_url=redis_url,
        cache_ttl_seconds=ttl,
        onnx_model_path=default_model_path(),
        region=region,
        redis_fallback=fallback,
    )
