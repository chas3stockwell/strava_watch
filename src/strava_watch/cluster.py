"""Three-region edge cluster used to exercise geo-routing and failover."""

from __future__ import annotations

import time
from typing import Dict, Iterable, Optional, Tuple

from .routing import REGIONS, pick_region
from .schemas import ProjectionOut, TelemetryIn
from .service import ProjectionService


class EdgeCluster:
    """In-process stand-in for us-east, eu-central, and ap-northeast edge nodes."""

    def __init__(self, services: Optional[Dict[str, ProjectionService]] = None) -> None:
        if services is None:
            services = {region: ProjectionService(region=region) for region in REGIONS}
        self.nodes = services
        self.healthy = set(self.nodes)

    def set_healthy(self, regions: Iterable[str]) -> None:
        self.healthy = set(regions)
        for region, node in self.nodes.items():
            node.healthy_regions = set(self.healthy)

    def kill(self, region: str) -> None:
        self.healthy.discard(region)
        for node in self.nodes.values():
            node.healthy_regions = set(self.healthy)

    def restore(self, region: str) -> None:
        if region in self.nodes:
            self.healthy.add(region)
        for node in self.nodes.values():
            node.healthy_regions = set(self.healthy)

    def ingest(self, packet: TelemetryIn) -> None:
        for region in list(self.healthy):
            self.nodes[region].ingest(packet)

    def route(self, race_id: str) -> Optional[str]:
        return pick_region(race_id, self.healthy)

    def projection(
        self, race_id: str, runner_id: str, routing_policy: Optional[str] = None
    ) -> Tuple[ProjectionOut, str, float]:
        region = self.route(race_id)
        if region is None:
            raise RuntimeError("all regions unavailable")
        t0 = time.perf_counter()
        result = self.nodes[region].projection(runner_id, routing_policy=routing_policy)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        result.infra_metadata.served_by_region = region
        return result, region, latency_ms
