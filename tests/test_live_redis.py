import os
import time

import pytest

from strava_watch.cache import RedisProjectionCache, build_cache
from strava_watch.schemas import CardiacDriftRisk, InfraMetadata, ProjectionOut, RoutingPolicy

REDIS_URL = os.getenv("REDIS_URL", "")


def _projection() -> ProjectionOut:
    return ProjectionOut(
        runner_id="r_live",
        predicted_finish_time="03:01:02",
        next_5k_pace_sec_per_km=260,
        heat_drift_adjustment_sec="+4.0",
        cardiac_drift_risk=CardiacDriftRisk.MODERATE,
        infra_metadata=InfraMetadata(
            served_by_region="us-east-1",
            routing_policy_applied=RoutingPolicy.BALANCED_SLA,
            inference_latency_ms=2.0,
            cache_hit=False,
            estimated_cost_usd=0.000012,
        ),
    )


@pytest.mark.skipif(not REDIS_URL, reason="REDIS_URL not set")
def test_live_redis_ttl_and_invalidation():
    cache = build_cache()
    assert isinstance(cache, RedisProjectionCache)
    cache.clear()
    cache.set("r_live", _projection())
    assert cache.get("r_live").runner_id == "r_live"
    cache.invalidate("r_live")
    assert cache.get("r_live") is None

    short = RedisProjectionCache(cache._client, ttl_seconds=1, prefix="strava_watch:test:")
    short.set("r_ttl", _projection())
    time.sleep(1.2)
    assert short.get("r_ttl") is None
