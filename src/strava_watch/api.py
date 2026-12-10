"""HTTP API: telemetry ingest and live projection query."""

from __future__ import annotations

from typing import Dict, Optional

from fastapi import FastAPI, HTTPException

from .cache import ProjectionCache
from .model import PaceModel, StubPaceModel
from .schemas import InfraMetadata, ProjectionOut, TelemetryIn
from .watermark import WatermarkBuffer

app = FastAPI(title="strava_watch projection API")

# In-process state. Replace with Redis and a durable store when deployed.
cache = ProjectionCache()
model: PaceModel = StubPaceModel()
buffers: Dict[str, WatermarkBuffer] = {}
latest_telemetry: Dict[str, TelemetryIn] = {}
REGION = "us-east-1"


@app.post("/v1/telemetry", status_code=202)
def ingest_telemetry(packet: TelemetryIn) -> Dict[str, object]:
    buf = buffers.setdefault(packet.runner_id, WatermarkBuffer())
    released = buf.add(packet.event_timestamp, packet)
    if released:
        latest_telemetry[packet.runner_id] = released[-1]
        cache.invalidate(packet.runner_id)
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

    projection = model.predict(telemetry)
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
            served_by_region=REGION,
            routing_policy_applied=routing_policy or telemetry.routing_policy,
            inference_latency_ms=0.0,
            cache_hit=False,
            estimated_cost_usd=0.000012,
        ),
    )
    cache.set(runner_id, result)
    return result
