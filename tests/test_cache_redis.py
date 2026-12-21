import time

import fakeredis
import redis

from strava_watch.cache import ProjectionCache, RedisProjectionCache, build_cache
from strava_watch.config import Settings, default_model_path
from strava_watch.schemas import CardiacDriftRisk, InfraMetadata, ProjectionOut, RoutingPolicy


def _projection(runner_id="r1", cache_hit=False) -> ProjectionOut:
    return ProjectionOut(
        runner_id=runner_id,
        predicted_finish_time="02:58:14",
        next_5k_pace_sec_per_km=254,
        heat_drift_adjustment_sec="+6.2",
        cardiac_drift_risk=CardiacDriftRisk.MODERATE,
        infra_metadata=InfraMetadata(
            served_by_region="eu-central-1",
            routing_policy_applied=RoutingPolicy.BALANCED_SLA,
            inference_latency_ms=12.0,
            cache_hit=cache_hit,
            estimated_cost_usd=0.000012,
        ),
    )


def test_redis_round_trip_and_invalidate():
    client = fakeredis.FakeRedis(decode_responses=True)
    cache = RedisProjectionCache(client, ttl_seconds=10)
    cache.set("r1", _projection())
    hit = cache.get("r1")
    assert hit is not None
    assert hit.predicted_finish_time == "02:58:14"
    cache.invalidate("r1")
    assert cache.get("r1") is None


def test_redis_ttl_expiry():
    client = fakeredis.FakeRedis(decode_responses=True)
    cache = RedisProjectionCache(client, ttl_seconds=0.2)
    cache.set("r1", _projection())
    assert cache.get("r1") is not None
    time.sleep(0.3)
    assert cache.get("r1") is None


def test_redis_client_from_url_wiring():
    client = redis.Redis.from_url(
        "redis://localhost:6379/15", decode_responses=True, socket_connect_timeout=0.05
    )
    cache = RedisProjectionCache.from_url("redis://localhost:6379/15", ttl_seconds=10)
    assert cache.ttl_seconds == 10
    assert cache._key("r_88412") == "projection:r_88412"
    assert client.connection_pool.connection_kwargs.get("db") in (15, "15")


def test_build_cache_falls_back_to_memory_when_redis_down():
    settings = Settings(
        cache_backend="redis",
        redis_url="redis://127.0.0.1:1/0",
        cache_ttl_seconds=10,
        onnx_model_path=default_model_path(),
        region="us-east-1",
        redis_fallback=True,
    )
    cache = build_cache(settings)
    assert isinstance(cache, ProjectionCache)


def test_build_cache_uses_injected_redis_client():
    client = fakeredis.FakeRedis(decode_responses=True)
    settings = Settings(
        cache_backend="memory",
        redis_url=None,
        cache_ttl_seconds=10,
        onnx_model_path=default_model_path(),
        region="us-east-1",
        redis_fallback=True,
    )
    cache = build_cache(settings, redis_client=client)
    assert isinstance(cache, RedisProjectionCache)
    cache.set("r9", _projection("r9"))
    assert cache.get("r9").runner_id == "r9"
