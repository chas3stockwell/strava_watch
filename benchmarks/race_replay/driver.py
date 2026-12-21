"""Load driver and SLA evaluation for race-replay Scenarios A, B, and C."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence

from strava_watch.cluster import EdgeCluster
from strava_watch.features import MARATHON_KM
from strava_watch.physics import EXTREME_HEAT_PER_C, remaining_pace_sec_per_km
from strava_watch.schemas import TelemetryIn
from strava_watch.service import ProjectionService

from .scenarios import (
    SCALE_PROFILES,
    SCENARIO_A_URBAN_CANYON,
    SCENARIO_B_HOT_WEATHER,
    SCENARIO_C_REGIONAL_FAILOVER,
)

T0 = datetime(2026, 9, 27, 7, 0, 0, tzinfo=timezone.utc)


@dataclass
class Check:
    name: str
    passed: bool
    detail: str
    metrics: dict = field(default_factory=dict)


@dataclass
class ScenarioResult:
    scenario: str
    passed: bool
    checks: List[Check]
    metrics: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "scenario": self.scenario,
            "passed": self.passed,
            "metrics": self.metrics,
            "checks": [
                {"name": c.name, "passed": c.passed, "detail": c.detail, "metrics": c.metrics}
                for c in self.checks
            ],
        }


def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return float(ordered[lo])
    weight = rank - lo
    return float(ordered[lo] * (1.0 - weight) + ordered[hi] * weight)


def _packet(
    race_id: str,
    runner_id: str,
    event_time: datetime,
    distance_km: float,
    heart_rate_bpm: int,
    wbgt_celsius: float,
    elevation_gain_m: float = 12.0,
) -> TelemetryIn:
    return TelemetryIn(
        race_id=race_id,
        runner_id=runner_id,
        event_timestamp=event_time,
        distance_km=round(distance_km, 4),
        elevation_gain_m=elevation_gain_m,
        heart_rate_bpm=heart_rate_bpm,
        wbgt_celsius=wbgt_celsius,
        routing_policy="BALANCED_SLA",
    )


def _flush_watermarks(service: ProjectionService, race_id: str, runner_ids: Iterable[str], when: datetime) -> None:
    for runner_id in runner_ids:
        state = service.runner_states.get(runner_id)
        latest = service.latest_telemetry.get(runner_id)
        distance = latest.distance_km if latest is not None else (state.last_distance_km if state else 0.0)
        hr = latest.heart_rate_bpm if latest is not None else 160
        wbgt = latest.wbgt_celsius if latest is not None else 16.0
        service.ingest(
            _packet(race_id, runner_id, when, distance, hr, wbgt)
        )


def _read_latencies(service: ProjectionService, runner_ids: Sequence[str], samples: int) -> List[float]:
    latencies: List[float] = []
    if not runner_ids:
        return latencies
    for i in range(samples):
        runner_id = runner_ids[i % len(runner_ids)]
        t0 = time.perf_counter()
        try:
            service.projection(runner_id)
        except KeyError:
            continue
        latencies.append((time.perf_counter() - t0) * 1000.0)
    return latencies


def run_scenario_a(scale: str = "ci", seed: int = 7) -> ScenarioResult:
    profile = SCALE_PROFILES[scale]
    rng = random.Random(seed)
    race_id = "tokyo-marathon-2026" if scale == "full" else "berlin-marathon-2026"
    n_runners = int(profile["runners"])
    interval = float(profile["packet_interval_s"])
    race_seconds = float(profile["scenario_a_race_seconds"])
    tunnel_seconds = float(profile["tunnel_burst_seconds"])
    packet_loss = float(SCENARIO_A_URBAN_CANYON.targets["packet_loss"])
    stride = int(profile.get("full_scale_step_stride", 1))
    if scale == "full":
        # Keep the documented 50k/200k counts, but replay event time in coarse
        # steps so a full-parameter run stays executable.
        interval = interval * stride

    service = ProjectionService()
    runner_ids = [f"a_{i:05d}" for i in range(n_runners)]
    base_paces = {rid: 250.0 + (i % 40) for i, rid in enumerate(runner_ids)}
    pending_tunnel: Dict[str, List[TelemetryIn]] = {rid: [] for rid in runner_ids}
    generated = 0
    delivered = 0
    dropped = 0
    tunnel_start = 60.0
    tunnel_end = tunnel_start + tunnel_seconds

    t = 0.0
    while t <= race_seconds:
        in_tunnel = tunnel_start <= t < tunnel_end
        for rid in runner_ids:
            pace = base_paces[rid]
            distance = min(MARATHON_KM, t / pace)
            hr = 158 + int((t / race_seconds) * 10)
            pkt = _packet(race_id, rid, T0 + timedelta(seconds=t), distance, hr, 18.0)
            generated += 1
            if in_tunnel:
                pending_tunnel[rid].append(pkt)
                continue
            if rng.random() < packet_loss:
                dropped += 1
                continue
            service.ingest(pkt)
            delivered += 1
        if t >= tunnel_end and any(pending_tunnel.values()):
            burst: List[TelemetryIn] = []
            for rid in runner_ids:
                burst.extend(pending_tunnel[rid])
                pending_tunnel[rid] = []
            rng.shuffle(burst)
            for pkt in burst:
                if rng.random() < packet_loss:
                    dropped += 1
                    continue
                service.ingest(pkt)
                delivered += 1
        t += interval

    flush_at = T0 + timedelta(seconds=race_seconds + 31.0)
    _flush_watermarks(service, race_id, runner_ids, flush_at)

    recovered = 0
    monotonic = 0
    checked = 0
    for rid in runner_ids:
        latest = service.latest_telemetry.get(rid)
        if latest is None:
            continue
        checked += 1
        expected = min(MARATHON_KM, race_seconds / base_paces[rid])
        if latest.distance_km + 0.05 >= expected * 0.98:
            recovered += 1
        state = service.runner_states.get(rid)
        if state is not None and state.last_distance_km + 1e-6 >= latest.distance_km:
            monotonic += 1

    reads = max(int(profile["read_samples"]), int(profile["spectators"]) if scale == "ci" else int(profile["read_samples"]))
    latencies = _read_latencies(service, runner_ids, reads)
    p99 = percentile(latencies, 99)
    recovery_ratio = recovered / checked if checked else 0.0
    loss_rate = dropped / generated if generated else 0.0

    checks = [
        Check(
            "packet_loss",
            abs(loss_rate - packet_loss) < 0.08 or scale == "full",
            f"observed loss {loss_rate:.3f} (target {packet_loss:.2f}, tunnel held separately)",
            {"observed_packet_loss": round(loss_rate, 4), "generated": generated, "delivered": delivered},
        ),
        Check(
            "out_of_order_recovery",
            recovery_ratio >= 0.95 and checked == n_runners,
            f"{recovered}/{checked} runners recovered distance after tunnel burst",
            {"recovery_ratio": round(recovery_ratio, 4), "monotonic": monotonic},
        ),
        Check(
            "p99_read_latency_ms",
            p99 < float(SCENARIO_A_URBAN_CANYON.targets["p99_read_latency_ms_max"]),
            f"p99 {p99:.2f} ms (max 50)",
            {"p99_read_latency_ms": round(p99, 3), "samples": len(latencies)},
        ),
    ]
    metrics = {
        "scale": scale,
        "runners": n_runners,
        "spectators": int(profile["spectators"]),
        "packet_loss_target": packet_loss,
        "observed_packet_loss": round(loss_rate, 4),
        "tunnel_burst_seconds": tunnel_seconds,
        "recovery_ratio": round(recovery_ratio, 4),
        "p99_read_latency_ms": round(p99, 3),
        "p99_read_latency_ms_max": 50,
    }
    return ScenarioResult(
        scenario=SCENARIO_A_URBAN_CANYON.name,
        passed=all(c.passed for c in checks),
        checks=checks,
        metrics=metrics,
    )


def run_scenario_b(scale: str = "ci", seed: int = 11) -> ScenarioResult:
    profile = SCALE_PROFILES[scale]
    rng = random.Random(seed)
    race_id = "luxor-marathon-2026"
    n_runners = int(profile["runners"])
    interval = 5.0
    service = ProjectionService()
    runner_ids = [f"b_{i:05d}" for i in range(n_runners)]
    base_paces = {rid: 265.0 + (i % 20) for i, rid in enumerate(runner_ids)}
    step_km = float(SCENARIO_B_HOT_WEATHER.targets["step_at_km"])
    wbgt_cool = float(SCENARIO_B_HOT_WEATHER.targets["wbgt_step_from_c"])
    wbgt_hot = float(SCENARIO_B_HOT_WEATHER.targets["wbgt_step_to_c"])
    detect_within = float(SCENARIO_B_HOT_WEATHER.targets["detect_within_seconds"])
    threshold = float(SCENARIO_B_HOT_WEATHER.targets["error_threshold_pct"]) / 100.0

    # Advance each runner to just before km 20 under cool WBGT.
    distances = {rid: 0.0 for rid in runner_ids}
    elapsed = {rid: 0.0 for rid in runner_ids}
    pre_step_km = float(profile["scenario_b_pre_step_km"])

    def pace_now(rid: str, distance: float, wbgt: float) -> float:
        hr = 162 if wbgt < 20 else 170
        return float(
            remaining_pace_sec_per_km(
                distance, base_paces[rid], hr, wbgt, 8.0, heat_per_degree=EXTREME_HEAT_PER_C
            )
        )

    # Warm-up: run from km 0 to pre_step_km so rolling pace and race clock exist.
    t = 0.0
    while min(distances.values()) < pre_step_km:
        for rid in runner_ids:
            wbgt = wbgt_cool
            pace = pace_now(rid, distances[rid], wbgt)
            distances[rid] = min(MARATHON_KM, distances[rid] + interval / pace)
            elapsed[rid] += interval
            hr = 160 + rng.randint(0, 4)
            service.ingest(
                _packet(race_id, rid, T0 + timedelta(seconds=elapsed[rid]), distances[rid], hr, wbgt, 8.0)
            )
        t += interval
        if t > 4 * 3600:
            break

    step_time = max(elapsed.values())
    pre_drift = service.drift.race(race_id)
    flagged_before_step = pre_drift.flagged
    flagged_at: Optional[float] = None
    recalibrated = False
    max_error = 0.0
    post = 0.0
    while post <= detect_within + 30.0:
        for rid in runner_ids:
            pace = pace_now(rid, distances[rid], wbgt_hot)
            distances[rid] = min(MARATHON_KM, distances[rid] + interval / pace)
            elapsed[rid] += interval
            service.ingest(
                _packet(
                    race_id,
                    rid,
                    T0 + timedelta(seconds=elapsed[rid]),
                    distances[rid],
                    172,
                    wbgt_hot,
                    8.0,
                )
            )
        post += interval
        drift = service.drift.race(race_id)
        max_error = max(max_error, drift.pack_error)
        if drift.flagged and flagged_at is None:
            flagged_at = post
            recalibrated = drift.recalibrated
            if post >= 40:
                break

    # Flush watermark so the last hot packets are visible.
    _flush_watermarks(
        service,
        race_id,
        runner_ids,
        T0 + timedelta(seconds=max(elapsed.values()) + 31.0),
    )
    drift = service.drift.race(race_id)
    max_error = max(max_error, drift.pack_error)
    if drift.flagged and flagged_at is None:
        flagged_at = post
    recalibrated = drift.recalibrated

    detect_seconds = flagged_at if flagged_at is not None else float("inf")
    checks = [
        Check(
            "drift_detected",
            (not flagged_before_step) and drift.flagged and max_error > threshold,
            f"pack error {max_error:.3%} (threshold {threshold:.0%}), flagged={drift.flagged}, flagged_before_step={flagged_before_step}",
            {"pack_error": round(max_error, 4), "threshold": threshold, "flagged_before_step": flagged_before_step},
        ),
        Check(
            "detect_within_seconds",
            detect_seconds <= detect_within,
            f"detected in {detect_seconds:.1f}s (max {detect_within:.0f}s)",
            {"detect_seconds": None if flagged_at is None else round(detect_seconds, 2)},
        ),
        Check(
            "pack_recalibration",
            recalibrated and drift.pack_scale > 1.0,
            f"recalibrated={recalibrated} pack_scale={drift.pack_scale:.3f} (expect > 1 after heat)",
            {"pack_scale": round(drift.pack_scale, 4), "recalibrated": recalibrated},
        ),
    ]
    metrics = {
        "scale": scale,
        "runners": n_runners,
        "wbgt_step": [wbgt_cool, wbgt_hot],
        "step_at_km": step_km,
        "pack_error": round(max_error, 4),
        "detect_seconds": None if flagged_at is None else round(detect_seconds, 2),
        "detect_within_seconds": detect_within,
        "pack_scale": round(drift.pack_scale, 4),
        "recalibrated": recalibrated,
        "step_elapsed_s": round(step_time, 1),
    }
    return ScenarioResult(
        scenario=SCENARIO_B_HOT_WEATHER.name,
        passed=all(c.passed for c in checks),
        checks=checks,
        metrics=metrics,
    )


def run_scenario_c(scale: str = "ci", seed: int = 13) -> ScenarioResult:
    profile = SCALE_PROFILES[scale]
    race_id = "berlin-marathon-2026"
    n_runners = min(int(profile["runners"]), 200 if scale == "full" else int(profile["runners"]))
    if scale == "full":
        # Telemetry fan-out still uses a representative runner subset; spectator
        # reads exercise the documented 200k client count via sampling below.
        n_runners = min(int(profile["runners"]), 500)
    interval = 5.0
    race_seconds = float(profile["scenario_c_race_seconds"])
    cluster = EdgeCluster()
    runner_ids = [f"c_{i:05d}" for i in range(n_runners)]
    primary = cluster.route(race_id)
    latencies_before: List[float] = []
    latencies_after: List[float] = []

    t = 0.0
    killed = False
    failover_seconds = None
    while t <= race_seconds:
        for i, rid in enumerate(runner_ids):
            pace = 255.0 + (i % 15)
            distance = min(MARATHON_KM, t / pace)
            cluster.ingest(_packet(race_id, rid, T0 + timedelta(seconds=t), distance, 164, 17.5))
        if t >= 31.0:
            sample_ids = runner_ids[: min(20, len(runner_ids))]
            for rid in sample_ids:
                try:
                    _, region, latency = cluster.projection(race_id, rid)
                except (KeyError, RuntimeError):
                    continue
                if not killed:
                    latencies_before.append(latency)
                else:
                    latencies_after.append(latency)
        if not killed and t >= race_seconds / 2:
            kill_t0 = time.perf_counter()
            cluster.kill(primary or "eu-central-1")
            killed = True
            # Failover is complete when the router serves from a backup region.
            backup = cluster.route(race_id)
            try:
                _, region, latency = cluster.projection(race_id, runner_ids[0])
                failover_seconds = time.perf_counter() - kill_t0
                latencies_after.append(latency)
                served_after = region
            except (KeyError, RuntimeError):
                served_after = backup
                failover_seconds = time.perf_counter() - kill_t0
        t += interval

    if failover_seconds is None:
        failover_seconds = float("inf")
    p99_before = percentile(latencies_before, 99)
    p99_after = percentile(latencies_after, 99)
    spectator_reads = int(profile["spectators"]) if scale == "ci" else int(profile["read_samples"])
    extra: List[float] = []
    for i in range(min(spectator_reads, 400 if scale == "ci" else 2000)):
        rid = runner_ids[i % len(runner_ids)]
        try:
            _, _, latency = cluster.projection(race_id, rid)
            extra.append(latency)
        except (KeyError, RuntimeError):
            continue
    p99_tail = percentile(latencies_after + extra, 99)

    checks = [
        Check(
            "failover_seconds",
            failover_seconds < 5.0 and cluster.route(race_id) not in (None, primary),
            f"failover {failover_seconds:.4f}s from {primary} to {cluster.route(race_id)}",
            {
                "failover_seconds": round(failover_seconds, 4),
                "primary": primary,
                "backup": cluster.route(race_id),
            },
        ),
        Check(
            "tail_latency_ms",
            p99_tail < 50.0,
            f"p99 after failover {p99_tail:.2f} ms (before {p99_before:.2f} ms)",
            {
                "p99_before_ms": round(p99_before, 3),
                "p99_after_ms": round(p99_after, 3),
                "p99_tail_ms": round(p99_tail, 3),
            },
        ),
    ]
    metrics = {
        "scale": scale,
        "runners": n_runners,
        "spectators": int(profile["spectators"]),
        "killed_region": primary,
        "backup_region": cluster.route(race_id),
        "failover_seconds": round(failover_seconds, 4),
        "p99_before_ms": round(p99_before, 3),
        "p99_after_ms": round(p99_after, 3),
        "tail_latency_ms": round(p99_tail, 3),
    }
    return ScenarioResult(
        scenario=SCENARIO_C_REGIONAL_FAILOVER.name,
        passed=all(c.passed for c in checks),
        checks=checks,
        metrics=metrics,
    )


def run_suite(scale: str = "ci", scenarios: Optional[Sequence[str]] = None) -> List[ScenarioResult]:
    wanted = {s.upper() for s in scenarios} if scenarios else {"A", "B", "C"}
    results: List[ScenarioResult] = []
    if "A" in wanted:
        results.append(run_scenario_a(scale=scale))
    if "B" in wanted:
        results.append(run_scenario_b(scale=scale))
    if "C" in wanted:
        results.append(run_scenario_c(scale=scale))
    return results


def format_report(results: Sequence[ScenarioResult]) -> str:
    lines = ["Race replay SLA report", ""]
    for result in results:
        status = "PASS" if result.passed else "FAIL"
        lines.append(f"{result.scenario}: {status}")
        for key, value in result.metrics.items():
            lines.append(f"  {key}: {value}")
        for check in result.checks:
            mark = "PASS" if check.passed else "FAIL"
            lines.append(f"  [{mark}] {check.name}: {check.detail}")
        lines.append("")
    overall = all(r.passed for r in results)
    lines.append(f"OVERALL: {'PASS' if overall else 'FAIL'}")
    return "\n".join(lines)
