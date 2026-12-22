"""Course replay: simulated elite and sub-elite splits for one marathon.

Every runner id, bib, and name is explicitly a replay. Splits follow that
race's elevation and the WBGT value the caller passes in (live Open-Meteo
when it is available). This module does not claim the runners are on course.
"""

from __future__ import annotations

from datetime import datetime

from ..features import MARATHON_KM
from .calendar import Marathon
from .timing import NormalizedSplit

# bib, display name, category, even-pace finish seconds, checkpoint kilometres.
# Names stay obviously synthetic so a screenshot cannot be read as a live field.
REPLAY_ROSTER: tuple[tuple[str, str, str, int, float], ...] = (
    ("SIM-01", "Replay · Elite Open 1", "elite", 2 * 3600 + 3 * 60 + 20, 35.0),
    ("SIM-02", "Replay · Elite Open 2", "elite", 2 * 3600 + 5 * 60 + 40, 35.0),
    ("SIM-03", "Replay · Elite Open 3", "elite", 2 * 3600 + 8 * 60 + 5, 30.0),
    ("SIM-04", "Replay · Elite Open 4", "elite", 2 * 3600 + 11 * 60 + 50, 30.0),
    ("SIM-05", "Replay · Elite Women 1", "elite", 2 * 3600 + 16 * 60 + 30, 30.0),
    ("SIM-06", "Replay · Elite Women 2", "elite", 2 * 3600 + 20 * 60 + 15, 25.0),
    ("SIM-07", "Replay · Elite Women 3", "elite", 2 * 3600 + 24 * 60 + 40, 25.0),
    ("SIM-08", "Replay · Sub-elite Open 1", "sub-elite", 2 * 3600 + 32 * 60, 25.0),
    ("SIM-09", "Replay · Sub-elite Open 2", "sub-elite", 2 * 3600 + 41 * 60, 21.0975),
    ("SIM-10", "Replay · Sub-elite Open 3", "sub-elite", 2 * 3600 + 49 * 60, 20.0),
    ("SIM-11", "Replay · Sub-elite Women 1", "sub-elite", 2 * 3600 + 56 * 60, 20.0),
    ("SIM-12", "Replay · Sub-elite Women 2", "sub-elite", 3 * 3600 + 8 * 60, 15.0),
)

REPLAY_LABEL = "Simulated Replay + Live Weather"


def build_replay_splits(race: Marathon, *, now: datetime, wbgt_c: float) -> list[NormalizedSplit]:
    """Build one mid-race split per simulated runner on ``race``'s course.

    Hillier courses add time across the full marathon (about 0.35 s per metre
    of gain). Heat already in the air slows the clock that has been run; the
    ONNX model still applies its own remaining-race heat adjustment on top.
    """
    hill_seconds = float(race.elevation_gain_m) * 0.35
    heat_per_km = max(0.0, float(wbgt_c) - 15.0) * 0.45
    splits: list[NormalizedSplit] = []
    for bib, name, category, base_finish, checkpoint in REPLAY_ROSTER:
        target = base_finish + hill_seconds
        distance = float(checkpoint)
        progress = distance / MARATHON_KM
        base_pace = target / MARATHON_KM
        # Modest positive split: a little faster than even pace early on.
        pace = base_pace * (0.965 + 0.07 * progress) + heat_per_km
        elapsed = distance * pace
        heart_rate = 148 + int(round(progress * 22 + max(0.0, float(wbgt_c) - 16.0) * 0.9))
        if category == "elite":
            heart_rate += 6
        heart_rate = max(120, min(196, heart_rate))
        splits.append(
            NormalizedSplit(
                runner_id=f"replay-{race.id}-{bib}",
                name=name,
                bib=bib,
                distance_km=distance,
                elapsed_seconds=elapsed,
                event_timestamp=now,
                heart_rate_bpm=heart_rate,
                heart_rate_estimated=False,
                category=category,
                simulated=True,
            )
        )
    return splits
