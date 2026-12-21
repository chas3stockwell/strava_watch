import time

import fakeredis
from fastapi.testclient import TestClient

from strava_watch import api
from strava_watch.cache import ProjectionCache, RedisProjectionCache, build_cache
from strava_watch.schemas import CardiacDriftRisk, InfraMetadata, ProjectionOut, RoutingPolicy


def _projection(runner_id: str = "r1") -> ProjectionOut:
    return ProjectionOut(
        runner_id=runner_id,
        predicted_finish_time="02:58:14",
        next_5k_pace_sec_per_km=254,
        heat_drift_adjustment_sec="+6.2",
        cardiac_drift_risk=CardiacDriftRisk.MODERATE,
        infra_metadata=InfraMetadata(
            served_by_region="eu-central-1",
            routing_policy_applied=RoutingPolicy.BALANCED_SLA,
            inference_latency_ms=1.2,
            cache_hit=False,
            estimated_cost_usd=0.000012,
        ),
    )


def test_redis_ttl_expiry():
    client = fakeredis.FakeRedis(decode_responses=True)
    cache = RedisProjectionCache(client, ttl_seconds=1)
    cache.set("r1", _projection())
    assert cache.get("r1") is not None
    time.sleep(1.2)
    assert cache.get("r1") is None


def test_redis_invalidate_on_telemetry():
    client = fakeredis.FakeRedis(decode_responses=True)
    cache = RedisProjectionCache(client, ttl_seconds=10)
    cache.set("r1", _projection())
    cache.invalidate("r1")
    assert cache.get("r1") is None


def test_build_cache_falls_back_without_redis(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    cache = build_cache()
    assert isinstance(cache, ProjectionCache)


def test_build_cache_wires_real_redis_client(monkeypatch):
    fake = fakeredis.FakeRedis(decode_responses=True)

    class _RedisModule:
        class Redis:
            @staticmethod
            def from_url(url, decode_responses=True):
                assert url.startswith("redis://")
                return fake

    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setitem(__import__("sys").modules, "redis", _RedisModule)
    cache = build_cache()
    assert isinstance(cache, RedisProjectionCache)
    cache.set("r9", _projection("r9"))
    assert cache.get("r9").runner_id == "r9"


def test_api_cache_hit_metadata_with_redis_backend():
    fake = fakeredis.FakeRedis(decode_responses=True)
    api.reset_state()
    api.cache = RedisProjectionCache(fake, ttl_seconds=10)
    client = TestClient(api.app)
    packet = {
        "race_id": "berlin-marathon-2026",
        "runner_id": "r_88412",
        "event_timestamp": "2026-09-27T09:42:15Z",
        "distance_km": 24.5,
        "elevation_gain_m": 42,
        "heart_rate_bpm": 168,
        "wbgt_celsius": 19.4,
        "routing_policy": "BALANCED_SLA",
    }
    assert client.post("/v1/telemetry", json=packet).status_code == 202
    packet["event_timestamp"] = "2026-09-27T09:43:15Z"
    packet["distance_km"] = 24.7
    assert client.post("/v1/telemetry", json=packet).status_code == 202

    first = client.get("/v1/runners/r_88412/projection")
    assert first.status_code == 200
    assert first.json()["infra_metadata"]["cache_hit"] is False

    second = client.get("/v1/runners/r_88412/projection")
    assert second.json()["infra_metadata"]["cache_hit"] is True

    packet["event_timestamp"] = "2026-09-27T09:44:15Z"
    packet["distance_km"] = 24.9
    assert client.post("/v1/telemetry", json=packet).status_code == 202
    third = client.get("/v1/runners/r_88412/projection")
    assert third.json()["infra_metadata"]["cache_hit"] is False
