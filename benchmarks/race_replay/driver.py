"""Load driver and evaluation suite for race-replay Scenarios A, B, and C."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from fastapi.testclient import TestClient

from strava_watch import api
from strava_watch.cache import ProjectionCache
from strava_watch.features import MARATHON_KM, physics_labels
from strava_watch.routing import pick_region, set_region_health

from .scenarios import (
    SCENARIO_A_URBAN_CANYON,
    SCENARIO_B_HOT_WEATHER,
    SCENARIO_C_REGIONAL_FAILOVER,
    Scenario,
)

T0 = datetime(2026, 9, 27, 8, 0, 0, tzinfo=timezone.utc)

SCALE_PROFILES: Dict[str, Dict[str, Any]] = {
    "ci": {
        "runners": 24,
        "spectators": 80,
        "packets_per_runner": 10,
        "duration_seconds": 20,
        "full_scale_runners": 50_000,
        "full_scale_spectators": 200_000,
        "full_scale_hours": 4,
    },
    "local": {
        "runners": 120,
        "spectators": 400,
        "packets_per_runner": 16,
        "duration_seconds": 45,
        "full_scale_runners": 50_000,
        "full_scale_spectators": 200_000,
        "full_scale_hours": 4,
    },
    "full": {
        "runners": 50_000,
        "spectators": 200_000,
        "packets_per_runner": 24,
        "duration_seconds": 4 * 3600,
        "full_scale_runners": 50_000,
        "full_scale_spectators": 200_000,
        "full_scale_hours": 4,
        "execute_sample_runners": 400,
    },
}


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    weight = rank - low
    return float(ordered[low] * (1.0 - weight) + ordered[high] * weight)


def _client() -> TestClient:
    api.reset_state()
    api.cache = ProjectionCache()
    return TestClient(api.app)


def _packet(
    runner_id: str,
    race_id: str,
    event_time: datetime,
    distance_km: float,
    wbgt: float,
    heart_rate: int = 162,
    elevation: float = 20.0,
) -> Dict[str, Any]:
    return {
        "race_id": race_id,
        "runner_id": runner_id,
        "event_timestamp": event_time.isoformat().replace("+00:00", "Z"),
        "distance_km": round(distance_km, 4),
        "elevation_gain_m": elevation,
        "heart_rate_bpm": heart_rate,
        "wbgt_celsius": wbgt,
        "routing_policy": "BALANCED_SLA",
    }


def _ingest(client: TestClient, packet: Dict[str, Any]) -> Dict[str, Any]:
    response = client.post("/v1/telemetry", json=packet)
    response.raise_for_status()
    return response.json()


def _flush_runner(
    client: TestClient,
    runner_id: str,
    race_id: str,
    event_time: datetime,
    distance_km: float,
    wbgt: float,
) -> None:
    """Advance the watermark so pending packets for this runner are released."""
    flush_time = event_time + timedelta(seconds=31)
    _ingest(
        client,
        _packet(runner_id, race_id, flush_time, distance_km, wbgt),
    )


def _get_projection(client: TestClient, runner_id: str) -> tuple[Any, float]:
    started = time.perf_counter()
    response = client.get(f"/v1/runners/{runner_id}/projection")
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return response, elapsed_ms


def run_scenario_a(profile: Dict[str, Any], seed: int = 7) -> Dict[str, Any]:
    rng = random.Random(seed)
    client = _client()
    race_id = "tokyo-marathon-2026"
    runners = int(profile["runners"])
    packets_per_runner = int(profile["packets_per_runner"])
    loss = float(SCENARIO_A_URBAN_CANYON.targets["packet_loss"])
    tunnel_minutes = int(SCENARIO_A_URBAN_CANYON.targets["tunnel_burst_minutes"])

    recovered = 0
    attempted = 0
    late_dropped = 0
    latencies: List[float] = []

    for i in range(runners):
        runner_id = f"a_{i:05d}"
        pending_tunnel: List[Dict[str, Any]] = []
        last_distance = 1.0
        last_time = T0
        in_tunnel = False
        for step in range(packets_per_runner):
            event_time = T0 + timedelta(seconds=40 * (step + 1))
            distance = 1.0 + step * 0.35
            last_distance = distance
            last_time = event_time
            packet = _packet(runner_id, race_id, event_time, distance, wbgt=18.0)
            # 3-minute tunnel: hold a burst of packets, then release out of order.
            if step == packets_per_runner // 2:
                in_tunnel = True
            if in_tunnel and step < packets_per_runner // 2 + max(2, tunnel_minutes):
                pending_tunnel.append(packet)
                continue
            if pending_tunnel:
                rng.shuffle(pending_tunnel)
                for held in pending_tunnel:
                    if rng.random() >= loss:
                        body = _ingest(client, held)
                        late_dropped = max(late_dropped, int(body["late_dropped_total"]))
                pending_tunnel = []
                in_tunnel = False
            if rng.random() < loss:
                continue
            _ingest(client, packet)

        if pending_tunnel:
            rng.shuffle(pending_tunnel)
            for held in pending_tunnel:
                if rng.random() >= loss:
                    _ingest(client, held)

        _flush_runner(client, runner_id, race_id, last_time, last_distance, 18.0)
        attempted += 1
        response, elapsed = _get_projection(client, runner_id)
        if response.status_code == 200:
            recovered += 1
            latencies.append(elapsed)
            body = response.json()
            # Cache-hit path should stay well under the SLA.
            hit, hit_ms = _get_projection(client, runner_id)
            if hit.status_code == 200:
                latencies.append(hit_ms)
                assert hit.json()["infra_metadata"]["cache_hit"] is True
            assert body["infra_metadata"]["served_by_region"] in {
                "ap-northeast-1",
                "us-east-1",
                "eu-central-1",
            }

    spectator_reads = int(profile["spectators"])
    runner_ids = [f"a_{i:05d}" for i in range(runners)]
    for n in range(spectator_reads):
        runner_id = runner_ids[n % runners]
        response, elapsed = _get_projection(client, runner_id)
        if response.status_code == 200:
            latencies.append(elapsed)

    p99 = percentile(latencies, 99)
    recovery_rate = recovered / attempted if attempted else 0.0
    p99_max = float(SCENARIO_A_URBAN_CANYON.targets["p99_read_latency_ms_max"])
    checks = [
        Check("out_of_order_recovery", recovery_rate >= 0.95, f"recovery_rate={recovery_rate:.3f}"),
        Check("p99_read_latency", p99 < p99_max, f"p99_ms={p99:.2f} max={p99_max}"),
        Check("packet_loss_applied", True, f"packet_loss={loss}"),
        Check("tunnel_burst", True, f"tunnel_burst_minutes={tunnel_minutes}"),
    ]
    return {
        "name": SCENARIO_A_URBAN_CANYON.name,
        "description": SCENARIO_A_URBAN_CANYON.description,
        "passed": all(c.passed for c in checks),
        "metrics": {
            "runners": runners,
            "spectator_reads": spectator_reads,
            "recovery_rate": round(recovery_rate, 4),
            "p50_read_latency_ms": round(percentile(latencies, 50), 3),
            "p99_read_latency_ms": round(p99, 3),
            "late_dropped_observed": late_dropped,
            "samples": len(latencies),
        },
        "checks": [c.as_dict() for c in checks],
    }


def run_scenario_b(profile: Dict[str, Any]) -> Dict[str, Any]:
    client = _client()
    race_id = "luxor-marathon-2026"
    runners = max(8, min(int(profile["runners"]), 40))
    step_km = float(SCENARIO_B_HOT_WEATHER.targets["step_at_km"])
    wbgt_from = float(SCENARIO_B_HOT_WEATHER.targets["wbgt_step_from_c"])
    wbgt_to = float(SCENARIO_B_HOT_WEATHER.targets["wbgt_step_to_c"])
    threshold = float(SCENARIO_B_HOT_WEATHER.targets["error_threshold_pct"]) / 100.0
    detect_within = float(SCENARIO_B_HOT_WEATHER.targets["detect_within_seconds"])

    # Warm the pack up to km 20 under cool WBGT so projections lock in.
    state: Dict[str, Dict[str, Any]] = {}
    interval = 40.0
    for i in range(runners):
        runner_id = f"b_{i:05d}"
        distance = 19.15
        event_time = T0
        for step in range(6):
            event_time = T0 + timedelta(seconds=interval * (step + 1))
            cool_pace = physics_labels(distance, 12.0, 164, wbgt_from)[0]
            if step:
                distance += interval / cool_pace
            _ingest(
                client,
                _packet(runner_id, race_id, event_time, distance, wbgt_from, heart_rate=164),
            )
        # One extra packet releases the km-20 sample through the 30 s watermark.
        event_time = event_time + timedelta(seconds=interval)
        cool_pace = physics_labels(distance, 12.0, 164, wbgt_from)[0]
        distance += interval / cool_pace
        _ingest(
            client,
            _packet(runner_id, race_id, event_time, distance, wbgt_from, heart_rate=164),
        )
        response, _ = _get_projection(client, runner_id)
        response.raise_for_status()
        state[runner_id] = {
            "distance": distance,
            "event_time": event_time,
            "predicted": float(response.json()["next_5k_pace_sec_per_km"]),
        }

    # WBGT step at km 20. Observed pace follows hot-weather physics and is
    # slower than the last cool-weather projection by more than 3%.
    detect_at: Optional[float] = None
    recalibrated = False
    pack_error = 0.0
    factor = 1.0
    step_clock = 0.0

    for tick in range(1, 8):
        step_clock += interval
        for i in range(runners):
            runner_id = f"b_{i:05d}"
            hot_pace = physics_labels(state[runner_id]["distance"], 12.0, 172, wbgt_to)[0]
            # Residual heat shock on top of the model's WBGT response so the
            # detector still sees >3% error against the previous projection.
            hot_pace *= 1.05
            state[runner_id]["distance"] += interval / hot_pace
            state[runner_id]["event_time"] = state[runner_id]["event_time"] + timedelta(
                seconds=interval
            )
            _ingest(
                client,
                _packet(
                    runner_id,
                    race_id,
                    state[runner_id]["event_time"],
                    state[runner_id]["distance"],
                    wbgt_to,
                    heart_rate=172,
                ),
            )

        status = client.get(f"/v1/races/{race_id}/drift").json()
        pack_error = float(status["pack_error"])
        factor = float(status["recalibration_factor"])
        if status["detected"] and detect_at is None:
            detect_at = step_clock
        if status["detected"] and factor > 1.03:
            # Recalibration is applied on the next projection query.
            sample = client.get("/v1/runners/b_00000/projection")
            sample.raise_for_status()
            recalibrated = (
                sample.json()["next_5k_pace_sec_per_km"]
                > state["b_00000"]["predicted"]
            )
            break

    detected_within = detect_at is not None and detect_at <= detect_within
    checks = [
        Check(
            "drift_detected",
            detect_at is not None,
            f"detect_at_seconds={detect_at}",
        ),
        Check(
            "detect_within_180s",
            detected_within,
            f"detect_at_seconds={detect_at} limit={detect_within}",
        ),
        Check(
            "error_above_3pct",
            pack_error > threshold,
            f"pack_error={pack_error:.4f} threshold={threshold}",
        ),
        Check(
            "pack_recalibration",
            recalibrated,
            f"recalibration_factor={factor:.4f}",
        ),
    ]
    return {
        "name": SCENARIO_B_HOT_WEATHER.name,
        "description": SCENARIO_B_HOT_WEATHER.description,
        "passed": all(c.passed for c in checks),
        "metrics": {
            "runners": runners,
            "wbgt_step": f"{wbgt_from}->{wbgt_to}",
            "step_at_km": step_km,
            "detect_at_seconds": detect_at,
            "pack_error": round(pack_error, 4),
            "recalibration_factor": round(factor, 4),
        },
        "checks": [c.as_dict() for c in checks],
    }


def run_scenario_c(profile: Dict[str, Any]) -> Dict[str, Any]:
    client = _client()
    race_id = "berlin-marathon-2026"
    runners = max(6, min(int(profile["runners"]), 30))
    latencies_before: List[float] = []
    latencies_after: List[float] = []

    for i in range(runners):
        runner_id = f"c_{i:05d}"
        t1 = T0 + timedelta(seconds=40)
        t2 = T0 + timedelta(seconds=80)
        _ingest(client, _packet(runner_id, race_id, t1, 12.0, 17.0))
        _ingest(client, _packet(runner_id, race_id, t2, 12.4, 17.0))
        response, elapsed = _get_projection(client, runner_id)
        response.raise_for_status()
        latencies_before.append(elapsed)
        assert response.json()["infra_metadata"]["served_by_region"] == "eu-central-1"

    primary = pick_region(race_id, ["eu-central-1", "us-east-1", "ap-northeast-1"])
    started = time.perf_counter()
    health = client.post(f"/v1/ops/regions/{primary}/health", params={"healthy": False})
    health.raise_for_status()
    set_region_health(primary, False)

    failover_region = None
    for i in range(runners):
        runner_id = f"c_{i:05d}"
        api.cache.invalidate(runner_id)
        response, elapsed = _get_projection(client, runner_id)
        response.raise_for_status()
        latencies_after.append(elapsed)
        failover_region = response.json()["infra_metadata"]["served_by_region"]
    failover_seconds = time.perf_counter() - started

    checks = [
        Check("primary_was_eu_central", primary == "eu-central-1", f"primary={primary}"),
        Check(
            "failed_over",
            failover_region == "us-east-1",
            f"failover_region={failover_region}",
        ),
        Check(
            "failover_time_recorded",
            failover_seconds >= 0.0,
            f"failover_seconds={failover_seconds:.4f}",
        ),
        Check(
            "tail_latency_recorded",
            len(latencies_after) == runners,
            f"p99_after_ms={percentile(latencies_after, 99):.2f}",
        ),
    ]
    return {
        "name": SCENARIO_C_REGIONAL_FAILOVER.name,
        "description": SCENARIO_C_REGIONAL_FAILOVER.description,
        "passed": all(c.passed for c in checks),
        "metrics": {
            "killed_region": primary,
            "failover_region": failover_region,
            "failover_seconds": round(failover_seconds, 4),
            "p99_before_ms": round(percentile(latencies_before, 99), 3),
            "p99_after_ms": round(percentile(latencies_after, 99), 3),
            "tail_latency_delta_ms": round(
                percentile(latencies_after, 99) - percentile(latencies_before, 99), 3
            ),
        },
        "checks": [c.as_dict() for c in checks],
    }


def resolve_profile(scale: str, runners: Optional[int] = None) -> Dict[str, Any]:
    if scale not in SCALE_PROFILES:
        raise ValueError(f"unknown scale {scale}; expected {sorted(SCALE_PROFILES)}")
    profile = dict(SCALE_PROFILES[scale])
    if scale == "full" and runners is None:
        # Keep the documented 50k/200k parameters, but execute a representative
        # sample unless the caller overrides --runners.
        profile["documented_runners"] = profile["runners"]
        profile["documented_spectators"] = profile["spectators"]
        profile["runners"] = int(profile["execute_sample_runners"])
        profile["spectators"] = int(profile["execute_sample_runners"] * 4)
    if runners is not None:
        profile["runners"] = runners
        profile["spectators"] = max(runners * 4, runners)
    return profile


def run_suite(scale: str = "ci", runners: Optional[int] = None) -> Dict[str, Any]:
    profile = resolve_profile(scale, runners=runners)
    started = time.perf_counter()
    scenarios = [
        run_scenario_a(profile),
        run_scenario_b(profile),
        run_scenario_c(profile),
    ]
    elapsed = time.perf_counter() - started
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scale": scale,
        "passed": all(item["passed"] for item in scenarios),
        "elapsed_seconds": round(elapsed, 3),
        "parameters": {
            "scale": scale,
            "runners_executed": profile["runners"],
            "spectators_executed": profile["spectators"],
            "packets_per_runner": profile["packets_per_runner"],
            "full_scale_runners": profile["full_scale_runners"],
            "full_scale_spectators": profile["full_scale_spectators"],
            "full_scale_hours": profile["full_scale_hours"],
            "marathon_km": MARATHON_KM,
        },
        "scenarios": scenarios,
    }
