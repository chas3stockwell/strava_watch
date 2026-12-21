"""HTTP API: telemetry ingest and live projection query."""

from __future__ import annotations

from typing import Dict, Optional

from fastapi import FastAPI, HTTPException

from .cache import CacheBackend, build_cache
from .config import load_settings
from .model import PaceModel, load_default_model
from .schemas import ProjectionOut, TelemetryIn
from .service import ProjectionService
from .watermark import WatermarkBuffer

settings = load_settings()
app = FastAPI(title="strava_watch projection API")

service = ProjectionService(
    cache=build_cache(settings),
    model=load_default_model(settings.onnx_model_path),
    region=settings.region,
    settings=settings,
)

# Module-level aliases kept for tests and local debugging.
cache: CacheBackend = service.cache
model: PaceModel = service.model
buffers: Dict[str, WatermarkBuffer] = service.buffers
latest_telemetry: Dict[str, TelemetryIn] = service.latest_telemetry
REGION = service.region


def reset_runtime(
    cache_backend: Optional[CacheBackend] = None,
    pace_model: Optional[PaceModel] = None,
) -> ProjectionService:
    """Rebuild in-process state. Used by tests and the benchmark driver."""
    global service, cache, model, buffers, latest_telemetry, REGION
    service = ProjectionService(
        cache=cache_backend or build_cache(settings),
        model=pace_model or model,
        region=settings.region,
        settings=settings,
    )
    cache = service.cache
    model = service.model
    buffers = service.buffers
    latest_telemetry = service.latest_telemetry
    REGION = service.region
    return service


def _sync_aliases() -> None:
    global cache, model, buffers, latest_telemetry
    cache = service.cache
    model = service.model
    buffers = service.buffers
    latest_telemetry = service.latest_telemetry


@app.post("/v1/telemetry", status_code=202)
def ingest_telemetry(packet: TelemetryIn) -> Dict[str, object]:
    # Honour test reassignment of api.cache / api.model.
    service.cache = cache
    service.model = model
    result = service.ingest(packet)
    _sync_aliases()
    return result


@app.get("/v1/runners/{runner_id}/projection", response_model=ProjectionOut)
def get_projection(runner_id: str, routing_policy: Optional[str] = None) -> ProjectionOut:
    service.cache = cache
    service.model = model
    try:
        result = service.projection(runner_id, routing_policy=routing_policy)
    except KeyError:
        raise HTTPException(status_code=404, detail="no telemetry for runner") from None
    _sync_aliases()
    return result


@app.get("/health")
def health() -> Dict[str, object]:
    return {
        "status": "ok",
        "region": REGION,
        "cache_backend": type(service.cache).__name__,
        "model": type(service.model).__name__,
    }
