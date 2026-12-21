"""Marathon desk: weather, timing polls, course replay, and projections.

Live leaderboards are filled only from a timing feed. Course replay is stored
separately and always labeled ``replay``. An upcoming or completed race with
no feed returns an empty live leaderboard.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..features import MARATHON_KM
from ..schemas import RoutingPolicy, TelemetryIn
from .calendar import Marathon, get_race, iso_z, serialize_race, sort_races, status_at
from .replay import REPLAY_LABEL, build_replay_splits
from .timing import (
    NormalizedSplit,
    TimingFeedClient,
    TimingFeedError,
    adapter_for,
    configured_feed_url,
)
from .weather import OpenMeteoClient, WeatherOut, model_wbgt

NONE_NOTES = {
    "upcoming": "No live timing feed is active. This race has not started, so the live leaderboard is empty.",
    "live": "This race is in its live window, but no timing feed is configured. No runners were added.",
    "completed": "No live timing feed is active. This race is over, so the live leaderboard is empty.",
}
REPLAY_NOTE = (
    "Simulated Replay + Live Weather. These runners are simulated for this course, not a live field."
)
ASSUMED_WBGT_NOTE = (
    " Open-Meteo was unavailable, so projections use a 16 °C WBGT baseline instead of a live reading."
)


@dataclass
class BoardEntry:
    split: NormalizedSplit
    projection: dict


@dataclass
class RaceSnapshot:
    entries: list[BoardEntry]
    updated_at: datetime
    note: str
    # Off-window reads (a configured feed before the gun or after the close)
    # stay visible. In-window polls are hidden once the race is no longer live,
    # so a finished race does not keep a stale "live" board.
    show_outside_window: bool = False


class MarathonService:
    def __init__(
        self,
        weather: Optional[OpenMeteoClient] = None,
        feeds: Optional[TimingFeedClient] = None,
        clock=None,
    ) -> None:
        self.weather = weather or OpenMeteoClient()
        self.feeds = feeds or TimingFeedClient()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._live: dict[str, RaceSnapshot] = {}
        self._replay: dict[str, RaceSnapshot] = {}

    def now(self) -> datetime:
        current = self.clock()
        if current.tzinfo is None:
            return current.replace(tzinfo=timezone.utc)
        return current

    def list_races(
        self,
        *,
        region: Optional[str] = None,
        status: Optional[str] = None,
        major: Optional[bool] = None,
    ) -> dict:
        from .calendar import all_races

        now = self.now()
        races = all_races()
        if region is not None:
            races = [race for race in races if race.region == region]
        if major is not None:
            races = [race for race in races if race.is_major is major]
        if status is not None:
            races = [race for race in races if status_at(race, now) == status]
        ordered = sort_races(races, now)
        points = [(race.lat, race.lon) for race in ordered]
        reports = self.weather.fetch_many(points) if points else []
        cards = []
        for race, report in zip(ordered, reports):
            card = serialize_race(race, now)
            card["weather"] = report.model_dump()
            cards.append(card)
        return {"as_of": iso_z(now), "count": len(cards), "races": cards}

    def race_detail(self, race: Marathon) -> dict:
        now = self.now()
        weather = self.weather.fetch(race.lat, race.lon)
        mode, entries, note = self._select_board(race, now)
        wbgt, assumed = model_wbgt(weather)
        return {
            "race": serialize_race(race, now),
            "course": {
                "distance_km": MARATHON_KM,
                "elevation_gain_m": race.elevation_gain_m,
                "checkpoints_km": list(race.checkpoints_km),
                "profile_note": (
                    "Standard 5K checkpoints plus the half-marathon mark. "
                    "Point elevations are not surveyed here; elevation_gain_m is the "
                    "approximate course gain passed to the projection model."
                ),
            },
            "weather": weather.model_dump(),
            "data_mode": mode,
            "leaderboard_note": note,
            "wbgt_celsius_used": wbgt if mode == "replay" else (wbgt if mode == "live" else None),
            "wbgt_assumed": assumed if mode != "none" else False,
            "leaderboard": [entry.projection for entry in entries],
        }

    def sync(self, race: Marathon, feed_url: Optional[str] = None) -> dict:
        now = self.now()
        weather = self.weather.fetch(race.lat, race.lon, refresh=True)
        status = status_at(race, now)
        url = feed_url or _safe_configured_url(race.id)
        polled = False
        accepted = 0
        if url is None and status != "live":
            reason = "Weather refreshed. Race is not live and no timing feed URL was provided."
        elif url is None:
            reason = "Weather refreshed. " + NONE_NOTES["live"]
        else:
            polled = True
            splits, error = self._poll(race, url, now)
            if error:
                reason = error
            else:
                outside = status != "live"
                note = "Splits read from the timing feed."
                if outside:
                    note += " The race is outside its live window; these rows are feed results, not an on-course simulation."
                snapshot = RaceSnapshot(
                    entries=self._project(race, splits, weather),
                    updated_at=now,
                    note=note,
                    show_outside_window=outside,
                )
                self._live[race.id] = snapshot
                accepted = len(snapshot.entries)
                reason = note
        mode, entries, note = self._select_board(race, now)
        wbgt, assumed = model_wbgt(weather)
        return {
            "race_id": race.id,
            "status": status,
            "weather": weather.model_dump(),
            "timing": {"polled": polled, "accepted": accepted, "reason": reason},
            "data_mode": mode,
            "leaderboard_note": note,
            "wbgt_celsius_used": None if mode == "none" else wbgt,
            "wbgt_assumed": False if mode == "none" else assumed,
            "leaderboard": [entry.projection for entry in entries],
        }

    def replay(self, race: Marathon) -> dict:
        now = self.now()
        weather = self.weather.fetch(race.lat, race.lon)
        wbgt, assumed = model_wbgt(weather)
        splits = build_replay_splits(race, now=now, wbgt_c=wbgt)
        entries = self._project(race, splits, weather)
        note = REPLAY_NOTE
        if assumed:
            note += ASSUMED_WBGT_NOTE
        self._replay[race.id] = RaceSnapshot(entries=entries, updated_at=now, note=note)
        return {
            "race_id": race.id,
            "mode": "replay",
            "label": REPLAY_LABEL,
            "simulated": True,
            "weather": weather.model_dump(),
            "wbgt_celsius_used": wbgt,
            "wbgt_assumed": assumed,
            "data_mode": "replay",
            "leaderboard_note": note,
            "runners": [entry.projection for entry in entries],
        }

    def _select_board(self, race: Marathon, now: datetime) -> tuple[str, list[BoardEntry], str]:
        status = status_at(race, now)
        live = self._live.get(race.id)
        replay = self._replay.get(race.id)
        live_active = bool(live and live.entries and (status == "live" or live.show_outside_window))
        if live_active and live is not None:
            return "live", live.entries, live.note
        if replay and replay.entries:
            return "replay", replay.entries, replay.note
        return "none", [], NONE_NOTES[status]

    def _poll(self, race: Marathon, url: str, now: datetime) -> tuple[list[NormalizedSplit], Optional[str]]:
        try:
            payload = self.feeds.load(url)
        except TimingFeedError as exc:
            return [], f"Timing feed request failed ({exc})."
        splits = adapter_for(race.timing_provider).parse(payload, race_id=race.id, now=now)
        if not splits:
            return [], "Timing feed returned no recognizable runner splits."
        return splits, None

    def _project(self, race: Marathon, splits: list[NormalizedSplit], weather: WeatherOut) -> list[BoardEntry]:
        wbgt, _assumed = model_wbgt(weather)
        entries: list[BoardEntry] = []
        for split in splits:
            prepared = _with_heart_rate(split)
            projection = project_split(race, prepared, wbgt)
            entries.append(BoardEntry(split=prepared, projection=projection))
        # Race order: furthest athlete, then the faster clock at that mark.
        # Predicted finish stays a column — it is the ONNX output, not the chip rank.
        entries.sort(key=lambda entry: (-entry.split.distance_km, entry.split.elapsed_seconds))
        return entries


def _safe_configured_url(race_id: str) -> Optional[str]:
    try:
        return configured_feed_url(race_id)
    except ValueError:
        return None


def _with_heart_rate(split: NormalizedSplit) -> NormalizedSplit:
    if split.heart_rate_bpm is not None:
        return split
    return replace(split, heart_rate_bpm=_estimate_hr(split), heart_rate_estimated=True)


def _estimate_hr(split: NormalizedSplit) -> int:
    """Device-less feeds still need a heart rate for the pace model.

    The leaderboard marks these rows ``heart_rate_estimated``.
    """
    if split.distance_km <= 0 or split.elapsed_seconds <= 0:
        return 150
    pace = split.elapsed_seconds / split.distance_km
    effort = min(1.0, max(0.0, (420.0 - pace) / 240.0))
    progress = min(1.0, split.distance_km / MARATHON_KM)
    bpm = 132 + effort * 40 + progress * 10
    return int(max(110, min(195, round(bpm))))


def _elevation_at(race: Marathon, distance_km: float) -> float:
    progress = min(1.0, max(0.0, distance_km / MARATHON_KM))
    return round(float(race.elevation_gain_m) * progress, 2)


def project_split(race: Marathon, split: NormalizedSplit, wbgt_c: float) -> dict:
    """Push one split through telemetry ingest and the ONNX projection API.

    The watermark releases a packet only after a later event is seen, so a
    short follow-up observation is ingested solely to release ``split``. The
    projection is for the split itself.
    """
    api = _api()
    _clear_runner(split.runner_id)
    primary = TelemetryIn(
        race_id=race.id,
        runner_id=split.runner_id,
        event_timestamp=split.event_timestamp,
        distance_km=round(float(split.distance_km), 4),
        elevation_gain_m=_elevation_at(race, split.distance_km),
        heart_rate_bpm=int(split.heart_rate_bpm or 150),
        wbgt_celsius=float(wbgt_c),
        routing_policy=RoutingPolicy.BALANCED_SLA,
    )
    follow = primary.model_copy(
        update={
            "event_timestamp": primary.event_timestamp + timedelta(seconds=45),
            "distance_km": round(primary.distance_km + 0.12, 4),
            "elevation_gain_m": round(min(float(race.elevation_gain_m), primary.elevation_gain_m + 0.4), 2),
        }
    )
    api.ingest_telemetry(primary)
    api.ingest_telemetry(follow)
    if split.runner_id not in api.latest_telemetry:
        raise RuntimeError(f"telemetry for {split.runner_id} was not released")
    projected = api.get_projection(split.runner_id)
    infra = projected.infra_metadata
    return {
        "runner_id": split.runner_id,
        "name": split.name,
        "bib": split.bib,
        "category": split.category,
        "simulated": split.simulated,
        "distance_km": round(float(split.distance_km), 4),
        "elapsed_time": _format_hms(split.elapsed_seconds),
        "elapsed_seconds": int(round(split.elapsed_seconds)),
        "heart_rate_bpm": int(split.heart_rate_bpm or 0),
        "heart_rate_estimated": split.heart_rate_estimated,
        "wbgt_celsius": round(float(wbgt_c), 2),
        "predicted_finish_time": projected.predicted_finish_time,
        "next_5k_pace_sec_per_km": projected.next_5k_pace_sec_per_km,
        "heat_drift_adjustment_sec": projected.heat_drift_adjustment_sec,
        "cardiac_drift_risk": projected.cardiac_drift_risk.value,
        "cache_hit": infra.cache_hit,
        "inference_latency_ms": infra.inference_latency_ms,
        "served_by_region": infra.served_by_region,
    }


def _format_hms(seconds: float) -> str:
    whole = max(0, int(round(seconds)))
    hours, rem = divmod(whole, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _clear_runner(runner_id: str) -> None:
    api = _api()
    api.buffers.pop(runner_id, None)
    api.latest_telemetry.pop(runner_id, None)
    api.cache.invalidate(runner_id)


def _api():
    from .. import api

    return api


_service: Optional[MarathonService] = None


def get_service() -> MarathonService:
    global _service
    if _service is None:
        _service = MarathonService()
    return _service


def reset_marathon_state() -> None:
    global _service
    _service = MarathonService()


def require_race(race_id: str) -> Marathon:
    race = get_race(race_id)
    if race is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="unknown marathon")
    return race
