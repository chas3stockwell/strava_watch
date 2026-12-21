from datetime import timedelta

from fastapi.testclient import TestClient

from strava_watch import api
from tests.test_scaffold import T0, packet


def test_projection_404_without_telemetry():
    client = TestClient(api.app)
    assert client.get("/v1/runners/missing/projection").status_code == 404


def test_health_reports_onnx_model():
    client = TestClient(api.app)
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["model"] == "OnnxPaceModel"


def test_cache_invalidated_when_new_telemetry_released():
    client = TestClient(api.app)
    client.post("/v1/telemetry", json=packet().model_dump(mode="json"))
    client.post("/v1/telemetry", json=packet(t=T0 + timedelta(seconds=60), distance_km=24.7).model_dump(mode="json"))
    first = client.get("/v1/runners/r_88412/projection").json()
    assert first["infra_metadata"]["cache_hit"] is False
    cached = client.get("/v1/runners/r_88412/projection").json()
    assert cached["infra_metadata"]["cache_hit"] is True
    assert cached["infra_metadata"]["inference_latency_ms"] == 0.0

    client.post(
        "/v1/telemetry",
        json=packet(t=T0 + timedelta(seconds=120), distance_km=25.0).model_dump(mode="json"),
    )
    after = client.get("/v1/runners/r_88412/projection").json()
    assert after["infra_metadata"]["cache_hit"] is False


def test_routing_policy_query_override():
    client = TestClient(api.app)
    client.post("/v1/telemetry", json=packet().model_dump(mode="json"))
    client.post("/v1/telemetry", json=packet(t=T0 + timedelta(seconds=60)).model_dump(mode="json"))
    body = client.get("/v1/runners/r_88412/projection", params={"routing_policy": "LOWEST_LATENCY"}).json()
    assert body["infra_metadata"]["routing_policy_applied"] == "LOWEST_LATENCY"


def test_tokyo_race_served_from_ap_northeast():
    client = TestClient(api.app)
    p1 = packet(race_id="tokyo-marathon-2026").model_dump(mode="json")
    p2 = packet(race_id="tokyo-marathon-2026", t=T0 + timedelta(seconds=60)).model_dump(mode="json")
    client.post("/v1/telemetry", json=p1)
    client.post("/v1/telemetry", json=p2)
    body = client.get("/v1/runners/r_88412/projection").json()
    assert body["infra_metadata"]["served_by_region"] == "ap-northeast-1"


def test_heat_adjustment_sign_format():
    client = TestClient(api.app)
    client.post("/v1/telemetry", json=packet(wbgt_celsius=22.0).model_dump(mode="json"))
    client.post(
        "/v1/telemetry",
        json=packet(t=T0 + timedelta(seconds=60), wbgt_celsius=22.0).model_dump(mode="json"),
    )
    body = client.get("/v1/runners/r_88412/projection").json()
    assert body["heat_drift_adjustment_sec"].startswith("+") or body["heat_drift_adjustment_sec"].startswith("-")
