"""In-process live projection service used by the API and the race replay driver."""

from __future__ import annotations

import time
from typing import Dict, Optional, Set

from .cache import CacheBackend, ProjectionCache, build_cache
from .config import Settings, load_settings
from .drift import DriftDetector
from .features import MARATHON_KM, RaceClock, RunnerState, update_runner_state
from .model import OnnxPaceModel, PaceModel, load_default_model
from .routing import REGIONS, pick_region
from .schemas import InfraMetadata, ProjectionOut, RoutingPolicy, TelemetryIn
from .watermark import WatermarkBuffer

ESTIMATED_COST_USD = 0.000012


def format_finish_time(total_seconds: int) -> str:
    total = max(0, int(total_seconds))
    hh, rem = divmod(total, 3600)
    mm, ss = divmod(rem, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def format_heat_adjustment(seconds: float) -> str:
    return f"{seconds:+.1f}"


class ProjectionService:
    def __init__(
        self,
        cache: Optional[CacheBackend] = None,
        model: Optional[PaceModel] = None,
        region: Optional[str] = None,
        settings: Optional[Settings] = None,
        drift: Optional[DriftDetector] = None,
    ) -> None:
        self.settings = settings or load_settings()
        self.cache: CacheBackend = cache or build_cache(self.settings)
        self.model: PaceModel = model or load_default_model(self.settings.onnx_model_path)
        self.region = region or self.settings.region
        self.drift = drift or DriftDetector()
        self.clock = RaceClock()
        self.buffers: Dict[str, WatermarkBuffer] = {}
        self.latest_telemetry: Dict[str, TelemetryIn] = {}
        self.runner_states: Dict[str, RunnerState] = {}
        self.healthy_regions: Set[str] = set(REGIONS)

    def reset(self) -> None:
        self.buffers.clear()
        self.latest_telemetry.clear()
        self.runner_states.clear()
        self.clock.clear()
        self.drift.clear()
        self.healthy_regions = set(REGIONS)
        if isinstance(self.cache, ProjectionCache):
            self.cache._store.clear()

    def ingest(self, packet: TelemetryIn) -> Dict[str, object]:
        buf = self.buffers.setdefault(packet.runner_id, WatermarkBuffer())
        released = buf.add(packet.event_timestamp, packet)
        race_start = self.clock.observe(packet)
        for item in released:
            self._apply_released(item, race_start)
        return {
            "accepted": True,
            "released": len(released),
            "late_dropped_total": buf.late_dropped,
        }

    def _apply_released(self, packet: TelemetryIn, race_start) -> None:
        previous = self.runner_states.get(packet.runner_id)
        prev_finish = previous.last_predicted_finish_seconds if previous else None
        state = update_runner_state(previous, packet, race_start=race_start)
        self.runner_states[packet.runner_id] = state
        self.latest_telemetry[packet.runner_id] = packet
        raw = self.model.predict(packet, state=state, pack_scale=1.0)
        predicted_pace = raw.remaining_pace_sec_per_km or float(raw.next_5k_pace_sec_per_km)
        observed_pace = state.observed_pace_sec_per_km
        latest_pace = state.recent_paces[-1] if state.recent_paces else observed_pace
        detection_error = None
        # Finish-time error against the last published projection catches a WBGT
        # step even after the model has begun to absorb the new conditions.
        if (
            prev_finish
            and prev_finish > 0
            and packet.distance_km >= 5.0
            and len(state.recent_paces) >= 4
        ):
            remaining_km = max(0.0, MARATHON_KM - packet.distance_km)
            implied_finish = state.elapsed_seconds + remaining_km * observed_pace
            detection_error = abs(implied_finish - prev_finish) / prev_finish
        if detection_error is not None:
            self.drift.observe(
                race_id=packet.race_id,
                runner_id=packet.runner_id,
                event_time=packet.event_timestamp,
                distance_km=packet.distance_km,
                observed_pace=observed_pace,
                predicted_pace=predicted_pace,
                packets=state.packets,
                detection_error=detection_error,
                scale_pace=latest_pace,
            )
        pack_scale = self.drift.pack_scale(packet.race_id)
        published = self.model.predict(packet, state=state, pack_scale=pack_scale)
        state.last_predicted_pace = published.remaining_pace_sec_per_km or predicted_pace
        state.last_predicted_finish_seconds = published.predicted_finish_seconds
        state.last_projection_distance_km = packet.distance_km
        state.last_projection_time = packet.event_timestamp
        self.cache.invalidate(packet.runner_id)

    def projection(
        self, runner_id: str, routing_policy: Optional[str] = None
    ) -> ProjectionOut:
        telemetry = self.latest_telemetry.get(runner_id)
        if telemetry is None:
            raise KeyError(runner_id)

        cached = self.cache.get(runner_id)
        if cached is not None:
            if isinstance(cached, ProjectionOut):
                cached = cached.model_copy(deep=True)
                cached.infra_metadata.cache_hit = True
                cached.infra_metadata.inference_latency_ms = 0.0
                return cached
            return cached

        state = self.runner_states.get(runner_id)
        pack_scale = self.drift.pack_scale(telemetry.race_id)
        t0 = time.perf_counter()
        projection = self.model.predict(telemetry, state=state, pack_scale=pack_scale)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        if hasattr(self.model, "last_inference_latency_ms"):
            latency_ms = max(latency_ms, float(getattr(self.model, "last_inference_latency_ms")))

        served = pick_region(telemetry.race_id, self.healthy_regions) or self.region
        policy = routing_policy or telemetry.routing_policy
        if isinstance(policy, str):
            policy = RoutingPolicy(policy)

        result = ProjectionOut(
            runner_id=runner_id,
            predicted_finish_time=format_finish_time(projection.predicted_finish_seconds),
            next_5k_pace_sec_per_km=projection.next_5k_pace_sec_per_km,
            heat_drift_adjustment_sec=format_heat_adjustment(projection.heat_drift_adjustment_sec),
            cardiac_drift_risk=projection.cardiac_drift_risk,
            infra_metadata=InfraMetadata(
                served_by_region=served,
                routing_policy_applied=policy,
                inference_latency_ms=round(latency_ms, 3),
                cache_hit=False,
                estimated_cost_usd=ESTIMATED_COST_USD,
            ),
        )
        self.cache.set(runner_id, result)
        return result
