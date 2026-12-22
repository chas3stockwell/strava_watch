"""Pluggable timing ingestion.

Adapters parse public JSON shapes (RTRT, Mika Timing, Athlinks, ChronoTrack,
and a generic feed) into normalized splits. They never invent runners: an
empty payload, an unrecognized shape, or a failed request yields no splits.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Protocol
from urllib.parse import urlparse

import httpx

_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?$")


class TimingFeedError(Exception):
    """The timing URL could not be read as JSON."""


@dataclass(frozen=True)
class NormalizedSplit:
    runner_id: str
    name: str
    bib: str
    distance_km: float
    elapsed_seconds: float
    event_timestamp: datetime
    heart_rate_bpm: Optional[int] = None
    heart_rate_estimated: bool = False
    category: str = "open"
    simulated: bool = False


class TimingAdapter(Protocol):
    provider: str

    def parse(self, payload: Any, *, race_id: str, now: datetime) -> list[NormalizedSplit]:
        """Normalize one feed payload. Return an empty list when nothing matches."""


_DISTANCE_ALIASES = {
    "5k": 5.0,
    "5km": 5.0,
    "10k": 10.0,
    "10km": 10.0,
    "15k": 15.0,
    "15km": 15.0,
    "20k": 20.0,
    "20km": 20.0,
    "half": 21.0975,
    "halfmarathon": 21.0975,
    "21.1k": 21.0975,
    "21.1km": 21.0975,
    "21k": 21.0975,
    "21km": 21.0975,
    "25k": 25.0,
    "25km": 25.0,
    "30k": 30.0,
    "30km": 30.0,
    "35k": 35.0,
    "35km": 35.0,
    "40k": 40.0,
    "40km": 40.0,
    "finish": 42.195,
    "marathon": 42.195,
    "42k": 42.195,
    "42.2k": 42.195,
    "42.195k": 42.195,
    "42.195km": 42.195,
}


def parse_duration(value: Any) -> Optional[float]:
    """Parse seconds, milliseconds-looking numbers, or ``H:MM:SS`` / ``M:SS``."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text in {"-", "—", "DNF", "DNS"}:
        return None
    if _DURATION_RE.match(text):
        return float(text)
    parts = text.split(":")
    if not 2 <= len(parts) <= 3:
        return None
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return None
    if len(numbers) == 3:
        return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    return numbers[0] * 60 + numbers[1]


def distance_from_name(name: str) -> Optional[float]:
    text = re.sub(r"\s+", "", name.strip().lower())
    return _DISTANCE_ALIASES.get(text)


def _first_number(point: dict, keys: Iterable[str]) -> Optional[float]:
    for key in keys:
        if point.get(key) is not None:
            try:
                return float(point[key])
            except (TypeError, ValueError):
                continue
    return None


def distance_km(point: dict) -> Optional[float]:
    explicit = _first_number(point, ("distance_km", "km", "distanceKm"))
    if explicit is not None:
        return explicit
    meters = _first_number(point, ("distance_m", "distanceMeters", "distance_meters"))
    if meters is not None:
        return meters / 1000.0
    raw = _first_number(point, ("distance",))
    if raw is not None:
        # Feeds mix metres (21100) and kilometres (21.1). A marathon split above
        # 200 is metres; a kilometre marker is not.
        return raw / 1000.0 if raw > 200 else raw
    for key in ("name", "control", "point", "split", "interval"):
        if point.get(key):
            named = distance_from_name(str(point[key]))
            if named is not None:
                return named
    return None


def elapsed_seconds(point: dict) -> Optional[float]:
    for key in ("elapsed_seconds", "chipTimeSeconds", "chip_seconds", "time_s"):
        if point.get(key) is not None:
            parsed = parse_duration(point[key])
            if parsed is not None:
                return parsed
    if point.get("chipTimeInMillis") is not None:
        return float(point["chipTimeInMillis"]) / 1000.0
    if point.get("time_ms") is not None:
        return float(point["time_ms"]) / 1000.0
    for key in ("chipTime", "gunTime", "time", "clock", "splitTime"):
        if point.get(key) is not None:
            parsed = parse_duration(point[key])
            if parsed is not None:
                return parsed
    return None


def heart_rate(point: dict) -> Optional[int]:
    for key in ("heart_rate_bpm", "hr", "heartRate", "heart_rate"):
        if point.get(key) is None:
            continue
        try:
            bpm = int(float(point[key]))
        except (TypeError, ValueError):
            continue
        if 0 <= bpm <= 260:
            return bpm
    return None


def event_timestamp(point: dict, now: datetime) -> datetime:
    for key in ("event_timestamp", "timestamp", "timeIso"):
        raw = point.get(key)
        if not isinstance(raw, str):
            continue
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _as_rows(payload: Any, keys: tuple[str, ...]) -> list[dict]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in keys:
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def _safe_token(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))


def _runner_identity(athlete: dict, *, race_id: str, prefix: str) -> tuple[str, str, str]:
    raw_id = (
        athlete.get("runner_id")
        or athlete.get("pid")
        or athlete.get("athleteId")
        or athlete.get("entry_id")
        or athlete.get("id")
        or athlete.get("bib")
    )
    bib = str(athlete.get("bib") or raw_id or "unknown")
    token = _safe_token(raw_id) or _safe_token(bib) or "unknown"
    name = str(
        athlete.get("name")
        or athlete.get("displayName")
        or athlete.get("athlete")
        or athlete.get("full_name")
        or "Runner"
    )
    return f"{prefix}-{race_id}-{token}", name, bib


def parse_runner_record(athlete: dict, *, race_id: str, now: datetime, prefix: str) -> Optional[NormalizedSplit]:
    """Reduce one athlete object to the furthest split that has a time."""
    series = None
    for key in ("points", "splits", "intervals", "controls"):
        if isinstance(athlete.get(key), list):
            series = athlete[key]
            break

    chosen: Optional[tuple[float, float, dict]] = None
    if series is not None:
        for point in series:
            if not isinstance(point, dict):
                continue
            dist = distance_km(point)
            elapsed = elapsed_seconds(point)
            if dist is None or elapsed is None or dist <= 0 or elapsed < 0:
                continue
            if chosen is None or dist >= chosen[0]:
                chosen = (dist, elapsed, point)
        if chosen is None:
            return None
        distance, elapsed, point = chosen
        bpm = heart_rate(point)
        if bpm is None:
            bpm = heart_rate(athlete)
        stamp = event_timestamp(point, event_timestamp(athlete, now))
    else:
        distance = distance_km(athlete)
        elapsed = elapsed_seconds(athlete)
        if distance is None or elapsed is None or distance <= 0 or elapsed < 0:
            return None
        point = athlete
        bpm = heart_rate(athlete)
        stamp = event_timestamp(athlete, now)

    runner_id, name, bib = _runner_identity(athlete, race_id=race_id, prefix=prefix)
    category = str(athlete.get("category") or athlete.get("division") or "open")
    return NormalizedSplit(
        runner_id=runner_id,
        name=name,
        bib=bib,
        distance_km=float(distance),
        elapsed_seconds=float(elapsed),
        event_timestamp=stamp,
        heart_rate_bpm=bpm,
        category=category,
    )


class _KeyedAdapter:
    provider: str
    list_keys: tuple[str, ...]

    def parse(self, payload: Any, *, race_id: str, now: datetime) -> list[NormalizedSplit]:
        found: dict[str, NormalizedSplit] = {}
        for row in _as_rows(payload, self.list_keys):
            split = parse_runner_record(row, race_id=race_id, now=now, prefix=self.provider)
            if split is None:
                continue
            previous = found.get(split.runner_id)
            if previous is None or split.distance_km >= previous.distance_km:
                found[split.runner_id] = split
        return list(found.values())


class RtrtAdapter(_KeyedAdapter):
    """RTRT.me-style ``list`` / ``athletes`` with ``points``."""

    provider = "rtrt"
    list_keys = ("list", "athletes", "data")


class MikaAdapter(_KeyedAdapter):
    """Mika Timing-style ``results`` with ``splits`` and chip times."""

    provider = "mika"
    list_keys = ("results", "athletes", "runners")


class AthlinksAdapter(_KeyedAdapter):
    """Athlinks-style ``individuals`` with ``intervals`` in metres and milliseconds."""

    provider = "athlinks"
    list_keys = ("individuals", "athletes", "results")


class ChronotrackAdapter(_KeyedAdapter):
    """ChronoTrack-style ``entries`` with ``splits`` in metres and milliseconds."""

    provider = "chronotrack"
    list_keys = ("entries", "athletes", "results")


class GenericJsonAdapter(_KeyedAdapter):
    """Generic JSON feed used for official timing endpoints and custom URLs."""

    provider = "official"
    list_keys = ("runners", "athletes", "results", "data")


_ADAPTERS: dict[str, TimingAdapter] = {
    "rtrt": RtrtAdapter(),
    "mika": MikaAdapter(),
    "athlinks": AthlinksAdapter(),
    "chronotrack": ChronotrackAdapter(),
    "official": GenericJsonAdapter(),
}


def adapter_for(provider: str) -> TimingAdapter:
    try:
        return _ADAPTERS[provider]
    except KeyError as exc:
        raise ValueError(f"unknown timing provider: {provider}") from exc


def validate_feed_url(url: str) -> str:
    """Accept public http(s) URLs. Reject loopback, link-local, and private hosts."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("feed_url must be an http(s) URL")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".internal"):
        raise ValueError("feed_url host is not allowed")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
    ):
        raise ValueError("feed_url host is not allowed")
    return url


def configured_feed_url(race_id: str) -> Optional[str]:
    """Optional ``MARATHON_FEED_URLS`` JSON map of race id to timing URL."""
    raw = os.getenv("MARATHON_FEED_URLS", "").strip()
    if not raw:
        return None
    import json

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get(race_id)
    if not value:
        return None
    return validate_feed_url(str(value))


class TimingFeedClient:
    def __init__(self, http: Optional[httpx.Client] = None, timeout: float = 6.0) -> None:
        self._http = http
        self.timeout = timeout

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(timeout=self.timeout)
        return self._http

    def load(self, url: str) -> Any:
        try:
            response = self._client().get(url, timeout=self.timeout, follow_redirects=False)
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            raise TimingFeedError(type(exc).__name__) from exc
