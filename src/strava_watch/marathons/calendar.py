"""Curated US and international marathon calendar for the 2027 season.

Dates are the organizer-published 2027 editions (Tokyo 7 Mar through Honolulu
12 Dec). ``start_time_local`` is the elite or first-wave gun. Coordinates are
the start-line area used to sample course weather, and ``elevation_gain_m`` is
an approximate course gain for the projection model, not a surveyed profile.

Race status is computed from the gun time and a 7-hour live window. Nothing
in this module invents runners.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from ..routing import set_race_region_preference

CHECKPOINTS_KM: List[float] = [5, 10, 15, 20, 21.0975, 25, 30, 35, 40, 42.195]
RACE_WINDOW = timedelta(hours=7)
DATA_PATH = Path(__file__).resolve().parent / "marathons.json"
_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

MAJOR_IDS = frozenset(
    {
        "tokyo-2027",
        "boston-2027",
        "london-2027",
        "sydney-2027",
        "berlin-2027",
        "chicago-2027",
        "nyc-2027",
    }
)

RaceStatus = Literal["live", "upcoming", "completed"]


class Marathon(BaseModel):
    """One curated race. Field names match the calendar contract."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    city: str
    country: str
    region: Literal["US", "INTL"]
    is_major: bool
    date: str = Field(..., description="ISO date of the elite / first-wave gun")
    start_time_local: str = Field(..., description="Local gun time, HH:MM")
    timezone: str
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    elevation_gain_m: float = Field(..., ge=0)
    checkpoints_km: List[float]
    timing_provider: Literal["rtrt", "mika", "athlinks", "chronotrack", "official"]
    official_url: str


_RACES: Optional[Dict[str, Marathon]] = None


def regions_for_longitude(lon: float) -> List[str]:
    """Preferred edge regions, nearest first, for a start-line longitude."""
    if lon < -30:
        return ["us-east-1", "eu-central-1", "ap-northeast-1"]
    if lon < 60:
        return ["eu-central-1", "us-east-1", "ap-northeast-1"]
    return ["ap-northeast-1", "eu-central-1", "us-east-1"]


def _validate(race: Marathon) -> None:
    if not _ID_RE.match(race.id):
        raise ValueError(f"{race.id}: id must be a lowercase slug")
    year = race.date[:4]
    if not race.id.endswith("-" + year):
        raise ValueError(f"{race.id}: id must end with -{year}")
    datetime.strptime(race.date, "%Y-%m-%d")
    datetime.strptime(race.start_time_local, "%H:%M")
    ZoneInfo(race.timezone)
    if [round(point, 4) for point in race.checkpoints_km] != [round(point, 4) for point in CHECKPOINTS_KM]:
        raise ValueError(f"{race.id}: checkpoints_km must be the standard marathon set")
    if not race.official_url.startswith("https://"):
        raise ValueError(f"{race.id}: official_url must be https")
    if (race.region == "US") != (race.country == "United States"):
        raise ValueError(f"{race.id}: region and country disagree")
    if race.is_major != (race.id in MAJOR_IDS):
        raise ValueError(f"{race.id}: is_major does not match the World Marathon Majors set")


def load_races(path: Optional[Path] = None, *, force: bool = False) -> Dict[str, Marathon]:
    """Load and validate the curated calendar. Cached after the first read."""
    global _RACES
    if _RACES is not None and not force and path is None:
        return _RACES

    source = path or DATA_PATH
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("marathon calendar must be a list")

    races: Dict[str, Marathon] = {}
    for item in payload:
        race = Marathon.model_validate(item)
        _validate(race)
        if race.id in races:
            raise ValueError(f"duplicate marathon id: {race.id}")
        races[race.id] = race
        set_race_region_preference(race.id, regions_for_longitude(race.lon))

    if path is None:
        _RACES = races
    return races


def all_races() -> List[Marathon]:
    return list(load_races().values())


def get_race(race_id: str) -> Optional[Marathon]:
    return load_races().get(race_id)


def start_utc(race: Marathon) -> datetime:
    local = datetime.strptime(f"{race.date} {race.start_time_local}", "%Y-%m-%d %H:%M")
    aware = local.replace(tzinfo=ZoneInfo(race.timezone))
    return aware.astimezone(timezone.utc)


def live_until(race: Marathon) -> datetime:
    return start_utc(race) + RACE_WINDOW


def status_at(race: Marathon, now: datetime) -> RaceStatus:
    """``live`` during the gun-to-gun+7h window, else ``upcoming`` or ``completed``."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    start = start_utc(race)
    if now < start:
        return "upcoming"
    if now < live_until(race):
        return "live"
    return "completed"


def sort_races(races: List[Marathon], now: datetime) -> List[Marathon]:
    """Live races first, then soonest upcoming, then most recently completed."""

    def key(race: Marathon):
        status = status_at(race, now)
        start = start_utc(race).timestamp()
        bucket = {"live": 0, "upcoming": 1, "completed": 2}[status]
        order = start if status != "completed" else -start
        return (bucket, order, race.id)

    return sorted(races, key=key)


def iso_z(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def race_timing(race: Marathon, now: datetime) -> Dict[str, object]:
    start = start_utc(race)
    end = start + RACE_WINDOW
    status = status_at(race, now)
    countdown: Optional[int]
    elapsed: Optional[int]
    if status == "upcoming":
        countdown = int((start - now).total_seconds())
        elapsed = None
    elif status == "live":
        countdown = 0
        elapsed = int((now - start).total_seconds())
    else:
        countdown = None
        elapsed = None
    return {
        "status": status,
        "start_time_utc": iso_z(start),
        "live_until_utc": iso_z(end),
        "countdown_seconds": countdown,
        "elapsed_seconds": elapsed,
    }


def serialize_race(race: Marathon, now: datetime) -> Dict[str, object]:
    payload = race.model_dump()
    payload.update(race_timing(race, now))
    return payload
