"""Region selection for edge CPU nodes.

Edge nodes run in us-east-1, eu-central-1, and ap-northeast-1. Requests go to
the nearest healthy region for the runner's race, and fail over to the next
region when the primary is down (Scenario C).

GCP mapping used by infra/gcp:
  us-east-1        -> us-east1
  eu-central-1     -> europe-west3
  ap-northeast-1   -> asia-northeast1
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Set

REGIONS = ("us-east-1", "eu-central-1", "ap-northeast-1")

GCP_REGION_MAP: Dict[str, str] = {
    "us-east-1": "us-east1",
    "eu-central-1": "europe-west3",
    "ap-northeast-1": "asia-northeast1",
}

# Preferred region order per race location. Extend as races are added.
RACE_REGION_PREFERENCE: Dict[str, List[str]] = {
    "berlin-marathon-2026": ["eu-central-1", "us-east-1", "ap-northeast-1"],
    "tokyo-marathon-2026": ["ap-northeast-1", "us-east-1", "eu-central-1"],
    "luxor-marathon-2026": ["eu-central-1", "us-east-1", "ap-northeast-1"],
}

_healthy: Set[str] = set(REGIONS)


def healthy_regions() -> List[str]:
    return [region for region in REGIONS if region in _healthy]


def set_region_health(region: str, healthy: bool) -> None:
    if region not in REGIONS:
        raise ValueError(f"unknown region: {region}")
    if healthy:
        _healthy.add(region)
    else:
        _healthy.discard(region)


def reset_region_health() -> None:
    _healthy.clear()
    _healthy.update(REGIONS)


def set_race_region_preference(race_id: str, regions: List[str]) -> None:
    """Register nearest-first edge regions for a marathon id."""
    unknown = [region for region in regions if region not in REGIONS]
    if not regions or unknown:
        raise ValueError(f"unknown region in preference for {race_id}")
    RACE_REGION_PREFERENCE[race_id] = list(regions)


def pick_region(race_id: str, healthy: Iterable[str]) -> Optional[str]:
    """Return the first preferred region that is healthy, or None if all are down."""
    healthy_set = set(healthy)
    preferred = RACE_REGION_PREFERENCE.get(race_id, list(REGIONS))
    for region in preferred:
        if region in healthy_set:
            return region
    return None
