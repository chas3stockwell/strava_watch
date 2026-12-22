"""HTTP API: telemetry ingest and live projection query."""

from __future__ import annotations

import time
from typing import Dict, Optional

from fastapi import FastAPI, HTTPException

from .cache import CacheBackend, ProjectionCache, build_cache
from .config import served_region_override
from .drift import DriftMonitor
from .model import PaceModel, load_default_model
from .routing import healthy_regions, pick_region, reset_region_health, set_region_health
from .marathons.routes import router as marathon_router
from .schemas import InfraMetadata, ProjectionOut, TelemetryIn
from .watermark import WatermarkBuffer

app = FastAPI(title="strava_watch projection API")
app.include_router(marathon_router)

# In-process state. Redis is used when REDIS_URL is configured.
cache: CacheBackend = build_cache()
model: PaceModel = load_default_model()
drift = DriftMonitor()
buffers: Dict[str, WatermarkBuffer] = {}
latest_telemetry: Dict[str, TelemetryIn] = {}
REGION = served_region_override() or "us-east-1"


def reset_state() -> None:
    """Clear process state. Used by tests and the race-replay driver."""
    global cache, model
    buffers.clear()
    latest_telemetry.clear()
    drift.reset()
    reset_region_health()
    if hasattr(cache, "clear"):
        cache.clear()
    else:
        cache = ProjectionCache()
    from .marathons.service import reset_marathon_state

    reset_marathon_state()


def _apply_recalibration(projection, race_id: str):
    factor = drift.recalibration_factor(race_id)
    if abs(factor - 1.0) < 1e-6:
        return projection
    pace = max(180, int(round(projection.next_5k_pace_sec_per_km * factor)))
    finish = max(1, int(round(projection.predicted_finish_seconds * factor)))
    return projection.__class__(
        predicted_finish_seconds=finish,
        next_5k_pace_sec_per_km=pace,
        heat_drift_adjustment_sec=projection.heat_drift_adjustment_sec,
        cardiac_drift_risk=projection.cardiac_drift_risk,
    )


def _region_for(telemetry: TelemetryIn) -> str:
    override = served_region_override()
    if override:
        return override
    picked = pick_region(telemetry.race_id, healthy_regions())
    if picked is None:
        raise HTTPException(status_code=503, detail="no healthy edge region")
    return picked


# Cloud Run's Google frontend reserves /healthz and returns 404 before the
# request reaches the container. /health is the public probe; /healthz stays
# for local, Docker, and Kubernetes checks. Both routes call this function.
@app.get("/health")
@app.get("/healthz")
def healthz() -> Dict[str, object]:
    return {
        "ok": True,
        "region": REGION,
        "healthy_regions": healthy_regions(),
        "cache": type(cache).__name__,
        "model": type(model).__name__,
    }


@app.post("/v1/ops/regions/{region}/health")
def set_health(region: str, healthy: bool = True) -> Dict[str, object]:
    """Toggle region health for failover drills (Scenario C)."""
    try:
        set_region_health(region, healthy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"region": region, "healthy": healthy, "healthy_regions": healthy_regions()}


@app.get("/v1/races/{race_id}/drift")
def race_drift(race_id: str) -> Dict[str, object]:
    state = drift.race_state(race_id)
    return {
        "race_id": race_id,
        "detected": state.detected,
        "pack_error": round(state.pack_error, 4),
        "recalibration_factor": round(state.recalibration_factor, 4),
        "samples": state.samples,
        "detected_at": state.detected_at.isoformat() if state.detected_at else None,
    }


@app.post("/v1/telemetry", status_code=202)
def ingest_telemetry(packet: TelemetryIn) -> Dict[str, object]:
    buf = buffers.setdefault(packet.runner_id, WatermarkBuffer())
    released = buf.add(packet.event_timestamp, packet)
    cache.invalidate(packet.runner_id)
    if released:
        latest = released[-1]
        latest_telemetry[packet.runner_id] = latest
        drift.observe_telemetry(
            latest.race_id,
            latest.runner_id,
            latest.distance_km,
            latest.event_timestamp,
        )
    return {
        "accepted": True,
        "released": len(released),
        "late_dropped_total": buf.late_dropped,
    }


@app.get("/v1/runners/{runner_id}/projection", response_model=ProjectionOut)
def get_projection(runner_id: str, routing_policy: Optional[str] = None) -> ProjectionOut:
    telemetry = latest_telemetry.get(runner_id)
    if telemetry is None:
        raise HTTPException(status_code=404, detail="no telemetry for runner")

    cached = cache.get(runner_id)
    if cached is not None:
        cached.infra_metadata.cache_hit = True
        cached.infra_metadata.inference_latency_ms = 0.0
        return cached

    started = time.perf_counter()
    projection = model.predict(telemetry)
    projection = _apply_recalibration(projection, telemetry.race_id)
    latency_ms = (time.perf_counter() - started) * 1000.0
    drift.record_prediction(
        telemetry.race_id, runner_id, float(projection.next_5k_pace_sec_per_km)
    )

    finish = projection.predicted_finish_seconds
    hh, rem = divmod(finish, 3600)
    mm, ss = divmod(rem, 60)
    result = ProjectionOut(
        runner_id=runner_id,
        predicted_finish_time=f"{hh:02d}:{mm:02d}:{ss:02d}",
        next_5k_pace_sec_per_km=projection.next_5k_pace_sec_per_km,
        heat_drift_adjustment_sec=f"{projection.heat_drift_adjustment_sec:+.1f}",
        cardiac_drift_risk=projection.cardiac_drift_risk,
        infra_metadata=InfraMetadata(
            served_by_region=_region_for(telemetry),
            routing_policy_applied=routing_policy or telemetry.routing_policy,
            inference_latency_ms=round(latency_ms, 3),
            cache_hit=False,
            estimated_cost_usd=0.000012,
        ),
    )
    cache.set(runner_id, result)
    return result
