from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from strava_watch import api
from strava_watch.cache import ProjectionCache
from strava_watch.routing import pick_region
from strava_watch.watermark import WatermarkBuffer
from strava_watch.schemas import TelemetryIn

T0 = datetime(2026, 9, 27, 9, 42, 15, tzinfo=timezone.utc)


def packet(runner="r_88412", t=T0, **over):
    base = dict(
        race_id="berlin-marathon-2026",
        runner_id=runner,
        event_timestamp=t,
        distance_km=24.5,
        elevation_gain_m=42,
        heart_rate_bpm=168,
        wbgt_celsius=19.4,
        routing_policy="BALANCED_SLA",
    )
    base.update(over)
    return TelemetryIn(**base)


def setup_function() -> None:
    api.reset_state()
    api.cache = ProjectionCache()


def test_cache_expires_after_ttl():
    now = [0.0]
    c = ProjectionCache(ttl_seconds=10, clock=lambda: now[0])
    c.set("r1", "v")
    now[0] = 9.9
    assert c.get("r1") == "v"
    now[0] = 10.0
    assert c.get("r1") is None


def test_cache_invalidate_on_new_telemetry():
    c = ProjectionCache()
    c.set("r1", "v")
    c.invalidate("r1")
    assert c.get("r1") is None


def test_watermark_releases_in_event_order_and_drops_late():
    buf = WatermarkBuffer()
    assert buf.add(T0 + timedelta(seconds=60), "b") == []
    released = buf.add(T0 + timedelta(seconds=100), "c")
    assert released == ["b"]  # watermark = 100s - 30s = 70s
    assert buf.add(T0 + timedelta(seconds=50), "late") == []
    assert buf.late_dropped == 1


def test_region_failover():
    assert pick_region("berlin-marathon-2026", ["eu-central-1", "us-east-1"]) == "eu-central-1"
    assert pick_region("berlin-marathon-2026", ["us-east-1"]) == "us-east-1"
    assert pick_region("berlin-marathon-2026", []) is None


def test_api_ingest_then_projection_and_cache_hit():
    client = TestClient(api.app)
    api.reset_state()
    api.cache = ProjectionCache()
    assert client.post("/v1/telemetry", json=packet().model_dump(mode="json")).status_code == 202
    # Second packet pushes the watermark past the first so it is released.
    later = packet(t=T0 + timedelta(seconds=60)).model_dump(mode="json")
    assert client.post("/v1/telemetry", json=later).status_code == 202

    first = client.get("/v1/runners/r_88412/projection")
    assert first.status_code == 200
    body = first.json()
    hh, mm, ss = body["predicted_finish_time"].split(":")
    assert len(hh) == 2 and len(mm) == 2 and len(ss) == 2
    finish_seconds = int(hh) * 3600 + int(mm) * 60 + int(ss)
    assert 2 * 3600 <= finish_seconds <= 4 * 3600
    assert body["next_5k_pace_sec_per_km"] > 180
    assert body["heat_drift_adjustment_sec"].startswith("+")
    assert body["cardiac_drift_risk"] in {"LOW", "MODERATE", "HIGH"}
    assert body["infra_metadata"]["cache_hit"] is False
    assert body["infra_metadata"]["served_by_region"] == "eu-central-1"
    assert set(body["infra_metadata"]) == {
        "served_by_region",
        "routing_policy_applied",
        "inference_latency_ms",
        "cache_hit",
        "estimated_cost_usd",
    }

    second = client.get("/v1/runners/r_88412/projection")
    assert second.json()["infra_metadata"]["cache_hit"] is True


def test_api_rejects_unknown_fields():
    client = TestClient(api.app)
    bad = packet().model_dump(mode="json")
    bad["surprise"] = 1
    assert client.post("/v1/telemetry", json=bad).status_code == 422


def test_health_and_healthz_share_handler_and_payload():
    client = TestClient(api.app)
    health = client.get("/health")
    healthz = client.get("/healthz")
    assert health.status_code == 200
    assert healthz.status_code == 200
    assert health.json() == healthz.json()
    body = health.json()
    assert body["ok"] is True
    assert set(body) == {"ok", "region", "healthy_regions", "cache", "model"}
    assert isinstance(body["healthy_regions"], list)
    assert body["region"]
    assert body["cache"]
    assert body["model"]

    by_path = {
        route.path: route.endpoint
        for route in api.app.routes
        if getattr(route, "path", None) in {"/health", "/healthz"}
    }
    assert set(by_path) == {"/health", "/healthz"}
    assert by_path["/health"] is by_path["/healthz"] is api.healthz
