"""Race replay stress scenarios from the benchmark plan (spec section 7).

Each scenario is a parameter set. `python -m benchmarks.race_replay` drives
load against the API at CI, local, or full-scale marathon parameters.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    targets: dict


SCENARIO_A_URBAN_CANYON = Scenario(
    name="A: Tokyo / Berlin urban canyon",
    description="15% packet loss and 3-minute tunnel bursts. Verify out-of-order recovery.",
    targets={"packet_loss": 0.15, "tunnel_burst_minutes": 3, "p99_read_latency_ms_max": 50},
)

SCENARIO_B_HOT_WEATHER = Scenario(
    name="B: Luxor / hot-weather drift",
    description="WBGT steps 16C to 27C at km 20. Drift detector must flag >3% error within 180s.",
    targets={
        "wbgt_step_from_c": 16,
        "wbgt_step_to_c": 27,
        "step_at_km": 20,
        "error_threshold_pct": 3,
        "detect_within_seconds": 180,
    },
)

SCENARIO_C_REGIONAL_FAILOVER = Scenario(
    name="C: Regional failover",
    description="Terminate the primary edge node mid-race. Measure failover time and tail latency.",
    targets={"killed_region": "primary", "measure": ["failover_seconds", "tail_latency_ms"]},
)

ALL_SCENARIOS = [SCENARIO_A_URBAN_CANYON, SCENARIO_B_HOT_WEATHER, SCENARIO_C_REGIONAL_FAILOVER]
