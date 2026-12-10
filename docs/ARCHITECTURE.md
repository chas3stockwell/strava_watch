# Architecture: live race projection

This is the design spec for the live projection service.

## 5. Key architectural and product trade-offs

**Quantized CPU edge nodes vs. centralized GPUs**
- Decision: package tabular pace-decay models in ONNX Runtime on lightweight edge CPU containers across three regions (us-east, eu-central, ap-northeast), instead of centralizing on GPU instances.
- Why: tabular inference on batch-size-1 requests is network-bound, not FLOP-bound. Edge CPU nodes remove cross-ocean network hops (about 140 ms saved), start in under 400 ms, and cut unit compute cost by about 65%.

**Micro-batched read caching vs. per-query inference**
- Decision: cache runner projections in Redis with a 10-second TTL, invalidated early only when a new telemetry packet arrives for that runner.
- Why: when 10 spectators refresh the same runner's ETA at once, 9 queries are served from memory in under 3 ms instead of paying for redundant model runs.

**Watermark buffering for out-of-order packets**
- Decision: tag incoming telemetry with device event time, not server arrival time. Use a 30-second watermark window to reconcile tunnel dropouts without corrupting rolling pace features.

## 6. Core API specification

### Ingest runner telemetry: `POST /v1/telemetry`

```json
{
  "race_id": "berlin-marathon-2026",
  "runner_id": "r_88412",
  "event_timestamp": "2026-09-27T09:42:15Z",
  "distance_km": 24.5,
  "elevation_gain_m": 42,
  "heart_rate_bpm": 168,
  "wbgt_celsius": 19.4,
  "routing_policy": "BALANCED_SLA"
}
```

### Query live projection: `GET /v1/runners/{runner_id}/projection`

```json
{
  "runner_id": "r_88412",
  "predicted_finish_time": "02:58:14",
  "next_5k_pace_sec_per_km": 254,
  "heat_drift_adjustment_sec": "+6.2",
  "cardiac_drift_risk": "MODERATE",
  "infra_metadata": {
    "served_by_region": "eu-central-1",
    "routing_policy_applied": "BALANCED_SLA",
    "inference_latency_ms": 18.4,
    "cache_hit": false,
    "estimated_cost_usd": 0.000012
  }
}
```

## 7. Benchmark and evaluation plan (race replay suite)

Validate platform SLAs before race day with a reproducible 4-hour international marathon stress test: 50,000 concurrent runners and 200,000 spectator clients.

- **Scenario A, Tokyo / Berlin urban canyon:** 15% packet loss and 3-minute tunnel bursts. Verify out-of-order state recovery and p99 read latency under 50 ms.
- **Scenario B, Luxor / hot-weather drift:** WBGT steps from 16 °C to 27 °C at km 20. Verify the drift detector flags prediction error above 3% within 180 seconds and applies pack-level recalibration.
- **Scenario C, regional failover:** terminate the primary regional edge node mid-race. Measure automatic geo-router failover time and tail-latency impact.
