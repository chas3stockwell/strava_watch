"""Region selection for edge CPU nodes.

Edge nodes run in us-east-1, eu-central-1, and ap-northeast-1. Requests go to
the nearest healthy region for the runner's race, and fail over to the next
region when the primary is down (Scenario C).
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional

REGIONS = ("us-east-1", "eu-central-1", "ap-northeast-1")

# Preferred region order per race location. Extend as races are added.
RACE_REGION_PREFERENCE: Dict[str, List[str]] = {
    "berlin-marathon-2026": ["eu-central-1", "us-east-1", "ap-northeast-1"],
    "tokyo-marathon-2026": ["ap-northeast-1", "us-east-1", "eu-central-1"],
    "luxor-marathon-2026": ["eu-central-1", "us-east-1", "ap-northeast-1"],
}


def pick_region(race_id: str, healthy: Iterable[str]) -> Optional[str]:
    """Return the first preferred region that is healthy, or None if all are down."""
    healthy_set = set(healthy)
    preferred = RACE_REGION_PREFERENCE.get(race_id, list(REGIONS))
    for region in preferred:
        if region in healthy_set:
            return region
    return None
