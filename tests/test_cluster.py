from datetime import datetime, timedelta, timezone

from strava_watch.cluster import EdgeCluster
from strava_watch.schemas import TelemetryIn

T0 = datetime(2026, 9, 27, 9, 0, tzinfo=timezone.utc)


def _ingest_until_ready(cluster: EdgeCluster, runner="r1"):
    for i, dt in enumerate((0, 60)):
        cluster.ingest(
            TelemetryIn(
                race_id="berlin-marathon-2026",
                runner_id=runner,
                event_timestamp=T0 + timedelta(seconds=dt),
                distance_km=10 + i * 0.2,
                elevation_gain_m=5,
                heart_rate_bpm=160,
                wbgt_celsius=17.0,
            )
        )


def test_cluster_routes_berlin_to_eu_central():
    cluster = EdgeCluster()
    assert cluster.route("berlin-marathon-2026") == "eu-central-1"


def test_cluster_failover_when_primary_killed():
    cluster = EdgeCluster()
    _ingest_until_ready(cluster)
    result, region, _ = cluster.projection("berlin-marathon-2026", "r1")
    assert region == "eu-central-1"
    cluster.kill("eu-central-1")
    result, region, latency = cluster.projection("berlin-marathon-2026", "r1")
    assert region == "us-east-1"
    assert result.infra_metadata.served_by_region == "us-east-1"
    assert latency >= 0
