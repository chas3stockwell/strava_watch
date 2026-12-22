"""Marathon desk HTTP routes, including the root tracker page."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from .service import get_service, require_race
from .timing import validate_feed_url

router = APIRouter()
_DASHBOARD = Path(__file__).resolve().parent / "dashboard.html"

_REGIONS = {"US", "INTL"}
_STATUSES = {"live", "upcoming", "completed"}


class SyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feed_url: Optional[str] = None


def _check_filters(region: Optional[str], status: Optional[str]) -> None:
    if region is not None and region not in _REGIONS:
        raise HTTPException(status_code=422, detail="region must be US or INTL")
    if status is not None and status not in _STATUSES:
        raise HTTPException(status_code=422, detail="status must be live, upcoming, or completed")


def _feed_url(body: Optional[SyncIn]) -> Optional[str]:
    raw = ((body.feed_url if body else None) or "").strip()
    if not raw:
        return None
    try:
        return validate_feed_url(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/", response_class=HTMLResponse)
def marathon_desk() -> HTMLResponse:
    """Single-file tracker. No frontend build step."""
    html = _DASHBOARD.read_text(encoding="utf-8")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@router.get("/v1/marathons")
def list_marathons(
    region: Optional[str] = None,
    status: Optional[str] = None,
    major: Optional[bool] = None,
) -> dict:
    _check_filters(region, status)
    return get_service().list_races(region=region, status=status, major=major)


@router.get("/v1/marathons/{race_id}")
def get_marathon(race_id: str) -> dict:
    return get_service().race_detail(require_race(race_id))


@router.post("/v1/marathons/{race_id}/sync")
def sync_marathon(race_id: str, body: Optional[SyncIn] = None) -> dict:
    return get_service().sync(require_race(race_id), feed_url=_feed_url(body))


@router.post("/v1/marathons/{race_id}/replay")
def replay_marathon(race_id: str) -> dict:
    return get_service().replay(require_race(race_id))
