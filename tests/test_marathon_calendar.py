"""Curated marathon calendar: metadata, status, and sort order."""

from datetime import datetime, timedelta, timezone

from strava_watch.marathons.calendar import (
    CHECKPOINTS_KM,
    MAJOR_IDS,
    all_races,
    load_races,
    sort_races,
    start_utc,
    status_at,
)
from strava_watch.routing import healthy_regions, pick_region

FROZEN = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


def test_calendar_covers_majors_and_top_races():
    races = load_races(force=True)
    assert 15 <= len(races) <= 18
    assert set(races) >= MAJOR_IDS
    majors = [race for race in races.values() if race.is_major]
    assert len(majors) == 7
    assert {race.id for race in majors} == set(MAJOR_IDS)
    names = {race.name for race in majors}
    for expected in (
        "Tokyo Marathon",
        "Boston Marathon",
        "TCS London Marathon",
        "TCS Sydney Marathon",
        "Berlin Marathon",
        "Bank of America Chicago Marathon",
        "TCS New York City Marathon",
    ):
        assert expected in names

    ids = {race.id for race in races.values()}
    for race_id in (
        "houston-2027",
        "los-angeles-2027",
        "paris-2027",
        "rotterdam-2027",
        "valencia-2027",
        "eugene-2027",
        "twin-cities-2027",
        "marine-corps-2027",
        "cim-2027",
        "honolulu-2027",
    ):
        assert race_id in ids

    us = [race for race in races.values() if race.region == "US"]
    intl = [race for race in races.values() if race.region == "INTL"]
    assert len(us) == 10
    assert len(intl) == 7
    assert all(race.country == "United States" for race in us)
    assert all(race.checkpoints_km == CHECKPOINTS_KM for race in races.values())
    assert all(race.official_url.startswith("https://") for race in races.values())
    assert all(race.date.startswith("2027-") for race in races.values())


def test_status_window_is_gun_to_seven_hours():
    race = load_races()["boston-2027"]
    start = start_utc(race)
    assert status_at(race, start - timedelta(seconds=1)) == "upcoming"
    assert status_at(race, start) == "live"
    assert status_at(race, start + timedelta(hours=6, minutes=59)) == "live"
    assert status_at(race, start + timedelta(hours=7)) == "completed"


def test_sort_live_then_soonest_upcoming_then_recent_completed():
    races = all_races()
    december = sort_races(races, FROZEN)
    assert [race.id for race in december[:3]] == ["houston-2027", "tokyo-2027", "los-angeles-2027"]
    assert all(status_at(race, FROZEN) == "upcoming" for race in december)

    # 10:00 America/New_York on 19 Apr 2027 is 14:00 UTC. Half an hour later Boston is live.
    during_boston = datetime(2027, 4, 19, 14, 30, tzinfo=timezone.utc)
    ordered = sort_races(races, during_boston)
    assert ordered[0].id == "boston-2027"
    assert status_at(ordered[0], during_boston) == "live"
    upcoming = [race.id for race in ordered if status_at(race, during_boston) == "upcoming"]
    completed = [race.id for race in ordered if status_at(race, during_boston) == "completed"]
    assert upcoming[0] == "london-2027"
    assert completed[0] == "rotterdam-2027"
    assert ordered.index(ordered[0]) < ordered.index(next(race for race in ordered if race.id == upcoming[0]))
    assert ordered.index(next(race for race in ordered if race.id == upcoming[-1])) < ordered.index(
        next(race for race in ordered if race.id == completed[0])
    )


def test_edge_region_follows_the_start_line():
    load_races(force=True)
    healthy = healthy_regions()
    assert pick_region("boston-2027", healthy) == "us-east-1"
    assert pick_region("london-2027", healthy) == "eu-central-1"
    assert pick_region("berlin-2027", healthy) == "eu-central-1"
    assert pick_region("tokyo-2027", healthy) == "ap-northeast-1"
    assert pick_region("sydney-2027", healthy) == "ap-northeast-1"
    assert pick_region("berlin-marathon-2026", healthy) == "eu-central-1"
