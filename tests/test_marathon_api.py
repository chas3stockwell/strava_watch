"""Marathon HTTP API, course replay, and the root dashboard."""

import json
import os
import re
from datetime import datetime, timezone

import httpx
from fastapi.testclient import TestClient

from strava_watch import api
from strava_watch.cache import ProjectionCache
from strava_watch.marathons.service import get_service
from strava_watch.marathons.timing import TimingFeedClient
from strava_watch.marathons.weather import OpenMeteoClient, TtlCache

FROZEN = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
FINISH = re.compile(r"^\d{2}:\d{2}:\d{2}$")


class FeedBox:
    def __init__(self) -> None:
        self.temp = 12.0
        self.fail_weather = False
        self.fail_feed = False
        self.feed = {
            "entries": [
                {
                    "entry_id": "h1",
                    "bib": "7",
                    "name": "Feed Runner",
                    "splits": [{"name": "Half", "distance_m": 21097.5, "time_ms": 3_900_000, "hr": 164}],
                }
            ]
        }
        self.weather_calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "timing.example":
            if self.fail_feed:
                return httpx.Response(503, text="down")
            return httpx.Response(200, json=self.feed)
        self.weather_calls += 1
        if self.fail_weather:
            return httpx.Response(503, json={"reason": "offline"})
        assert request.url.params["wind_speed_unit"] == "ms"
        return httpx.Response(
            200,
            json={
                "current": {
                    "time": "2026-12-21T15:00:00Z",
                    "temperature_2m": self.temp,
                    "relative_humidity_2m": 48,
                    "wind_speed_10m": 4.0,
                    "precipitation": 0.0,
                    "shortwave_radiation": 80,
                }
            },
        )


BOX = FeedBox()
CLIENT = TestClient(api.app)


def setup_function() -> None:
    api.reset_state()
    api.cache = ProjectionCache()
    BOX.temp = 12.0
    BOX.fail_weather = False
    BOX.fail_feed = False
    BOX.weather_calls = 0
    BOX.feed = {
        "entries": [
            {
                "entry_id": "h1",
                "bib": "7",
                "name": "Feed Runner",
                "splits": [{"name": "Half", "distance_m": 21097.5, "time_ms": 3_900_000, "hr": 164}],
            }
        ]
    }
    transport = httpx.MockTransport(BOX.handler)
    http = httpx.Client(transport=transport)
    service = get_service()
    service.weather = OpenMeteoClient(http=http, cache=TtlCache(ttl_seconds=600))
    service.feeds = TimingFeedClient(http=http)
    service.clock = lambda: FROZEN
    os.environ.pop("MARATHON_FEED_URLS", None)


def test_dashboard_is_served_at_the_root():
    response = CLIENT.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    html = response.text
    for snippet in (
        "All",
        "US",
        "International",
        "World Majors",
        "Run Course Replay",
        "Simulated Replay + Live Weather",
        "Refresh Weather / Sync",
        "/v1/marathons",
        "Open-Meteo",
    ):
        assert snippet in html


def test_list_filters_and_sort():
    listed = CLIENT.get("/v1/marathons")
    assert listed.status_code == 200
    body = listed.json()
    assert body["count"] == 17
    assert body["races"][0]["id"] == "houston-2027"
    assert body["races"][0]["status"] == "upcoming"
    assert body["races"][0]["weather"]["available"] is True
    assert body["races"][0]["weather"]["heat_risk"] in {"LOW", "MODERATE", "HIGH", "EXTREME"}
    assert all(race["status"] == "upcoming" for race in body["races"])

    us = CLIENT.get("/v1/marathons", params={"region": "US"}).json()
    assert us["count"] == 10
    assert all(race["region"] == "US" for race in us["races"])
    international = CLIENT.get("/v1/marathons", params={"region": "INTL"}).json()
    assert international["count"] == 7
    majors = CLIENT.get("/v1/marathons", params={"major": "true"}).json()
    assert majors["count"] == 7
    assert all(race["is_major"] for race in majors["races"])
    assert CLIENT.get("/v1/marathons", params={"major": "false"}).json()["count"] == 10
    assert CLIENT.get("/v1/marathons", params={"status": "live"}).json()["count"] == 0
    assert CLIENT.get("/v1/marathons", params={"status": "upcoming"}).json()["count"] == 17
    assert CLIENT.get("/v1/marathons", params={"region": "eu"}).status_code == 422
    assert CLIENT.get("/v1/marathons", params={"status": "soon"}).status_code == 422


def test_upcoming_race_has_an_empty_live_leaderboard():
    response = CLIENT.get("/v1/marathons/boston-2027")
    assert response.status_code == 200
    body = response.json()
    assert body["race"]["status"] == "upcoming"
    assert body["race"]["is_major"] is True
    assert body["data_mode"] == "none"
    assert body["leaderboard"] == []
    assert "No live timing feed is active" in body["leaderboard_note"]
    assert body["course"]["checkpoints_km"][4] == 21.0975
    assert body["weather"]["available"] is True
    assert not any(runner_id.startswith("replay-") for runner_id in api.latest_telemetry)

    synced = CLIENT.post("/v1/marathons/boston-2027/sync", json={})
    assert synced.status_code == 200
    sync_body = synced.json()
    assert sync_body["timing"]["polled"] is False
    assert sync_body["data_mode"] == "none"
    assert sync_body["leaderboard"] == []
    assert sync_body["timing"]["reason"].startswith("Weather refreshed.")
    assert "not live" in sync_body["timing"]["reason"]
    assert CLIENT.get("/v1/marathons/does-not-exist").status_code == 404


def test_replay_is_labeled_and_uses_the_real_projection_path():
    response = CLIENT.post("/v1/marathons/boston-2027/replay")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "replay"
    assert body["simulated"] is True
    assert body["label"] == "Simulated Replay + Live Weather"
    assert body["data_mode"] == "replay"
    assert body["wbgt_assumed"] is False
    assert len(body["runners"]) == 12
    assert body["runners"][0]["bib"] == "SIM-01"
    assert body["runners"][0]["distance_km"] == 35.0
    for runner in body["runners"]:
        assert runner["simulated"] is True
        assert runner["name"].startswith("Replay")
        assert runner["heart_rate_estimated"] is False
        assert FINISH.match(runner["predicted_finish_time"])
        assert runner["next_5k_pace_sec_per_km"] > 180
        assert runner["heat_drift_adjustment_sec"].startswith("+")
        assert runner["cardiac_drift_risk"] in {"LOW", "MODERATE", "HIGH"}
        assert runner["cache_hit"] is False
        assert runner["inference_latency_ms"] >= 0
        assert runner["served_by_region"] == "us-east-1"
        assert runner["wbgt_celsius"] == body["wbgt_celsius_used"]

    detail = CLIENT.get("/v1/marathons/boston-2027").json()
    assert detail["data_mode"] == "replay"
    assert len(detail["leaderboard"]) == 12
    assert all(row["simulated"] for row in detail["leaderboard"])
    assert "simulated" in detail["leaderboard_note"].lower()


def test_replay_clock_follows_the_course_and_live_wbgt():
    boston = CLIENT.post("/v1/marathons/boston-2027/replay").json()
    rotterdam = CLIENT.post("/v1/marathons/rotterdam-2027/replay").json()
    boston_clock = next(row["elapsed_seconds"] for row in boston["runners"] if row["bib"] == "SIM-01")
    rotterdam_clock = next(row["elapsed_seconds"] for row in rotterdam["runners"] if row["bib"] == "SIM-01")
    assert boston_clock > rotterdam_clock
    assert rotterdam["runners"][0]["served_by_region"] == "eu-central-1"

    service = get_service()
    service.weather.cache.clear()
    BOX.temp = 5.0
    cool = CLIENT.post("/v1/marathons/chicago-2027/replay").json()
    service.weather.cache.clear()
    BOX.temp = 35.0
    hot = CLIENT.post("/v1/marathons/chicago-2027/replay").json()
    assert hot["wbgt_celsius_used"] > cool["wbgt_celsius_used"]
    assert hot["runners"][0]["wbgt_celsius"] == hot["wbgt_celsius_used"]
    hot_row = next(row for row in hot["runners"] if row["bib"] == "SIM-01")
    cool_row = next(row for row in cool["runners"] if row["bib"] == "SIM-01")
    assert float(hot_row["heat_drift_adjustment_sec"]) >= float(cool_row["heat_drift_adjustment_sec"])


def test_sync_reads_a_configured_feed_and_does_not_call_it_a_simulation():
    blocked = CLIENT.post(
        "/v1/marathons/houston-2027/sync",
        json={"feed_url": "http://169.254.169.254/computeMetadata/v1/"},
    )
    assert blocked.status_code == 400
    assert CLIENT.post("/v1/marathons/houston-2027/sync", json={"feed_url": "https://timing.example/x", "extra": 1}).status_code == 422

    # Replay first. A real feed must replace it on the detail view.
    assert CLIENT.post("/v1/marathons/houston-2027/replay").status_code == 200
    synced = CLIENT.post(
        "/v1/marathons/houston-2027/sync",
        json={"feed_url": "https://timing.example/houston.json"},
    )
    assert synced.status_code == 200
    body = synced.json()
    assert body["status"] == "upcoming"
    assert body["timing"]["polled"] is True
    assert body["timing"]["accepted"] == 1
    assert "outside its live window" in body["timing"]["reason"]
    assert body["data_mode"] == "live"
    assert len(body["leaderboard"]) == 1
    row = body["leaderboard"][0]
    assert row["simulated"] is False
    assert row["name"] == "Feed Runner"
    assert row["distance_km"] == 21.0975
    assert FINISH.match(row["predicted_finish_time"])

    detail = CLIENT.get("/v1/marathons/houston-2027").json()
    assert detail["data_mode"] == "live"
    assert detail["leaderboard"][0]["simulated"] is False

    BOX.feed = {"entries": [{"entry_id": "h2", "bib": "9", "name": "No Splits"}]}
    empty = CLIENT.post(
        "/v1/marathons/houston-2027/sync",
        json={"feed_url": "https://timing.example/empty.json"},
    ).json()
    assert empty["timing"]["polled"] is True
    assert empty["timing"]["accepted"] == 0
    assert "no recognizable" in empty["timing"]["reason"]

    BOX.fail_feed = True
    failed = CLIENT.post(
        "/v1/marathons/houston-2027/sync",
        json={"feed_url": "https://timing.example/down.json"},
    ).json()
    assert failed["timing"]["accepted"] == 0
    assert "failed" in failed["timing"]["reason"]


def test_feed_without_heart_rate_is_marked_estimated():
    BOX.feed = {
        "runners": [
            {
                "runner_id": "feed-9",
                "name": "No Strap",
                "bib": "90",
                "distance_km": 20,
                "elapsed_seconds": 5400,
            }
        ]
    }
    synced = CLIENT.post(
        "/v1/marathons/tokyo-2027/sync",
        json={"feed_url": "https://timing.example/tokyo.json"},
    ).json()
    assert synced["timing"]["accepted"] == 1
    row = synced["leaderboard"][0]
    assert row["heart_rate_estimated"] is True
    assert 110 <= row["heart_rate_bpm"] <= 195
    assert row["simulated"] is False
    assert row["served_by_region"] == "ap-northeast-1"


def test_live_window_without_a_feed_stays_empty_and_in_window_results_expire():
    start = datetime(2027, 4, 19, 14, 30, tzinfo=timezone.utc)
    get_service().clock = lambda: start
    synced = CLIENT.post("/v1/marathons/boston-2027/sync", json={}).json()
    assert synced["status"] == "live"
    assert synced["timing"]["polled"] is False
    assert synced["data_mode"] == "none"
    assert synced["leaderboard"] == []
    assert "No runners were added" in synced["leaderboard_note"]

    os.environ["MARATHON_FEED_URLS"] = json.dumps({"boston-2027": "https://timing.example/boston.json"})
    BOX.feed = {
        "list": [
            {
                "bib": "1",
                "pid": "e1",
                "name": "Live Feed Runner",
                "points": [{"name": "10K", "time": "00:30:00", "hr": 170}],
            }
        ]
    }
    polled = CLIENT.post("/v1/marathons/boston-2027/sync", json={}).json()
    assert polled["timing"]["polled"] is True
    assert polled["timing"]["accepted"] == 1
    assert polled["data_mode"] == "live"
    assert polled["leaderboard"][0]["simulated"] is False

    get_service().clock = lambda: datetime(2027, 4, 19, 22, 0, tzinfo=timezone.utc)
    finished = CLIENT.get("/v1/marathons/boston-2027").json()
    assert finished["race"]["status"] == "completed"
    assert finished["data_mode"] == "none"
    assert finished["leaderboard"] == []
    assert "No live timing feed is active" in finished["leaderboard_note"]


def test_replay_labels_a_baseline_when_weather_is_down():
    BOX.fail_weather = True
    body = CLIENT.post("/v1/marathons/eugene-2027/replay").json()
    assert body["mode"] == "replay"
    assert body["simulated"] is True
    assert body["wbgt_assumed"] is True
    assert body["wbgt_celsius_used"] == 16.0
    assert body["weather"]["available"] is False
    assert "16 °C WBGT baseline" in body["leaderboard_note"]
    assert all(row["simulated"] and row["wbgt_celsius"] == 16.0 for row in body["runners"])


def test_list_sorts_a_live_race_ahead_of_upcoming_ones():
    get_service().clock = lambda: datetime(2027, 4, 19, 14, 30, tzinfo=timezone.utc)
    body = CLIENT.get("/v1/marathons").json()
    assert body["races"][0]["id"] == "boston-2027"
    assert body["races"][0]["status"] == "live"
    assert CLIENT.get("/v1/marathons", params={"status": "live"}).json()["count"] == 1
    assert CLIENT.get("/v1/marathons", params={"status": "completed"}).json()["races"][0]["id"] == "rotterdam-2027"
