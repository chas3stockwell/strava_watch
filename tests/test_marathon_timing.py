"""Timing adapters normalize public JSON and never invent runners."""

from datetime import datetime, timezone

from strava_watch.marathons.timing import (
    AthlinksAdapter,
    ChronotrackAdapter,
    GenericJsonAdapter,
    MikaAdapter,
    RtrtAdapter,
    validate_feed_url,
)

NOW = datetime(2027, 4, 19, 15, 0, tzinfo=timezone.utc)
RACE = "boston-2027"


def test_each_adapter_reads_its_public_shape():
    rtrt = RtrtAdapter().parse(
        {
            "list": [
                {
                    "bib": "1",
                    "pid": "e1",
                    "name": "ELITE, RUNNER",
                    "points": [
                        {"name": "5K", "time": "00:14:55"},
                        {"name": "10K", "time": "00:30:10"},
                    ],
                }
            ]
        },
        race_id=RACE,
        now=NOW,
    )
    assert len(rtrt) == 1
    assert rtrt[0].distance_km == 10
    assert rtrt[0].elapsed_seconds == 30 * 60 + 10
    assert rtrt[0].runner_id == "rtrt-boston-2027-e1"
    assert rtrt[0].simulated is False

    mika = MikaAdapter().parse(
        {
            "results": [
                {
                    "bib": "101",
                    "athleteId": "m1",
                    "name": "Mika Runner",
                    "splits": [
                        {"control": "10 km", "distance": 10, "chipTime": "00:31:40"},
                        {"control": "Half", "chipTime": "01:07:05"},
                    ],
                }
            ]
        },
        race_id=RACE,
        now=NOW,
    )
    assert mika[0].distance_km == 21.0975
    assert mika[0].elapsed_seconds == 3600 + 7 * 60 + 5
    assert mika[0].name == "Mika Runner"

    athlinks = AthlinksAdapter().parse(
        {
            "individuals": [
                {
                    "id": "a1",
                    "bib": "5",
                    "displayName": "Athlete Example",
                    "intervals": [
                        {"name": "10K", "distanceMeters": 10000, "chipTimeInMillis": 1_800_000},
                        {"name": "Half", "distanceMeters": 21097.5, "chipTimeInMillis": 3_900_000},
                    ],
                }
            ]
        },
        race_id=RACE,
        now=NOW,
    )
    assert round(athlinks[0].distance_km, 4) == 21.0975
    assert athlinks[0].elapsed_seconds == 3900

    chrono = ChronotrackAdapter().parse(
        {
            "entries": [
                {
                    "entry_id": "c8",
                    "bib": "8",
                    "name": "Chrono Runner",
                    "splits": [
                        {"name": "5K", "distance_m": 5000, "time_ms": 900_000},
                        {"name": "15 km", "distance_m": 15000, "time_ms": 2_800_000},
                    ],
                }
            ]
        },
        race_id=RACE,
        now=NOW,
    )
    assert chrono[0].distance_km == 15
    assert chrono[0].elapsed_seconds == 2800
    assert chrono[0].bib == "8"

    generic = GenericJsonAdapter().parse(
        {
            "runners": [
                {
                    "runner_id": "feed-1",
                    "name": "Feed Runner",
                    "bib": "42",
                    "distance_km": 30,
                    "elapsed_seconds": 6400,
                    "heart_rate_bpm": 166,
                    "event_timestamp": "2027-04-19T15:10:00Z",
                }
            ]
        },
        race_id="tokyo-2027",
        now=NOW,
    )
    assert generic[0].heart_rate_bpm == 166
    assert generic[0].distance_km == 30
    assert generic[0].event_timestamp == datetime(2027, 4, 19, 15, 10, tzinfo=timezone.utc)
    assert generic[0].runner_id == "official-tokyo-2027-feed-1"


def test_adapters_drop_unrecognized_payloads_without_inventing_runners():
    payloads = [{}, [], {"nope": True}, {"runners": [{"name": "Nobody"}]}, {"list": [{"bib": "1"}]}]
    for adapter in (
        RtrtAdapter(),
        MikaAdapter(),
        AthlinksAdapter(),
        ChronotrackAdapter(),
        GenericJsonAdapter(),
    ):
        for payload in payloads:
            assert adapter.parse(payload, race_id=RACE, now=NOW) == []


def test_feed_url_guard_blocks_local_and_metadata_hosts():
    assert validate_feed_url("https://timing.example/live.json") == "https://timing.example/live.json"
    for blocked in (
        "http://127.0.0.1/secret",
        "http://169.254.169.254/computeMetadata/v1/",
        "http://localhost/feed",
        "http://10.0.0.5/feed",
        "file:///etc/passwd",
        "not a url",
    ):
        try:
            validate_feed_url(blocked)
        except ValueError:
            continue
        raise AssertionError(blocked)
