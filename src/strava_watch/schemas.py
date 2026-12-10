"""Request and response models for the live race projection API.

Field names and examples match the spec in docs/ARCHITECTURE.md (section 6).
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class RoutingPolicy(str, Enum):
    BALANCED_SLA = "BALANCED_SLA"
    LOWEST_COST = "LOWEST_COST"
    LOWEST_LATENCY = "LOWEST_LATENCY"


class CardiacDriftRisk(str, Enum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"


class TelemetryIn(BaseModel):
    """One telemetry packet from a runner's device."""

    model_config = ConfigDict(extra="forbid")

    race_id: str = Field(..., examples=["berlin-marathon-2026"])
    runner_id: str = Field(..., examples=["r_88412"])
    event_timestamp: datetime = Field(
        ..., description="Device event time (UTC). Used for watermarking, not arrival time."
    )
    distance_km: float = Field(..., ge=0)
    elevation_gain_m: float = Field(..., ge=0)
    heart_rate_bpm: int = Field(..., ge=0, le=260)
    wbgt_celsius: float
    routing_policy: RoutingPolicy = RoutingPolicy.BALANCED_SLA


class InfraMetadata(BaseModel):
    served_by_region: str
    routing_policy_applied: RoutingPolicy
    inference_latency_ms: float
    cache_hit: bool
    estimated_cost_usd: float


class ProjectionOut(BaseModel):
    runner_id: str
    predicted_finish_time: str = Field(..., examples=["02:58:14"])
    next_5k_pace_sec_per_km: int
    heat_drift_adjustment_sec: str = Field(..., examples=["+6.2"])
    cardiac_drift_risk: CardiacDriftRisk
    infra_metadata: InfraMetadata
