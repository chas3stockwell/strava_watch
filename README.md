# strava_watch

Personal marathon training tracker built around Strava activity data, plus a live race projection service.

## Purpose

Follow marathon training progress in one place: weekly mileage, pace trends, and long-run progression leading up to race day. The live projection service estimates finish times for runners during a race. Its design is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Layout

```
src/strava_watch/
  api.py          FastAPI app: POST /v1/telemetry, GET /v1/runners/{id}/projection
  schemas.py      Request and response models, matching the spec
  cache.py        In-memory and Redis projection caches (10 s TTL)
  watermark.py    Event-time watermark buffer (30 s lateness window)
  model.py        ONNX Runtime pace-decay model (CPU, batch size 1)
  features.py     Rolling runner state and tabular features
  drift.py        Pack-level prediction-error detection and recalibration
  routing.py      Edge region selection and failover
  service.py      Ingest, inference, cache, and drift orchestration
  cluster.py      Three-region edge cluster used by Scenario C
  train_model.py  Reproducible trainer/exporter for the ONNX artifact
models/pace_decay.onnx                 Quantized tabular pace-decay model
scripts/train_pace_model.py            Rebuild the ONNX artifact
benchmarks/race_replay/                Scenarios A/B/C, load driver, CLI
tests/                                 Unit, API, cache, and scaled benchmark tests
docs/ARCHITECTURE.md                   Design spec
```

## Architecture

Edge CPU nodes in `us-east-1`, `eu-central-1`, and `ap-northeast-1` serve batch-size-1 ONNX inferences. Telemetry is watermarked on device event time with a 30-second lateness window so tunnel dropouts can arrive out of order without corrupting rolling pace. Spectator reads hit a 10-second projection cache that is invalidated as soon as a new packet is released for that runner.

The pace model predicts remaining marathon pace from distance, rolling pace, heart rate, WBGT, and elevation. Finish time is elapsed race time plus remaining distance times the (optionally pack-recalibrated) remaining pace. Heat-drift adjustment is the extra finish time versus a 16 °C WBGT baseline. Cardiac-drift risk uses heart-rate bands plus late-race decoupling.

When pack-level finish-time error exceeds 3%, the detector flags drift and scales subsequent projections by the observed/predicted pace ratio. Scenario B (WBGT 16 °C → 27 °C at km 20) is the acceptance test for that loop.

## Running locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m pytest
PYTHONPATH=src .venv/bin/uvicorn strava_watch.api:app --reload
```

The API keeps the schemas in `docs/ARCHITECTURE.md`:

- `POST /v1/telemetry` accepts a runner packet and returns `202`
- `GET /v1/runners/{runner_id}/projection` returns finish time, next-5k pace, heat adjustment, cardiac risk, and infra metadata (`cache_hit`, region, latency, cost)

A projection is available after the watermark releases the first packet (send a later event to advance the watermark).

## ONNX model

A small quantized MLP ships at `models/pace_decay.onnx`. ONNX Runtime loads it on CPU at process start. If the artifact is missing, the service trains and exports it automatically.

Rebuild it explicitly with:

```bash
PYTHONPATH=src python3 scripts/train_pace_model.py
```

Training is seeded (`20260927`) and writes `models/pace_decay.json` with feature names and train MAE. Override the path with `ONNX_MODEL_PATH`.

## Redis configuration

By default the service uses the in-memory cache so local runs work without Redis.

```bash
# production / shared cache
export CACHE_BACKEND=redis
export REDIS_URL=redis://localhost:6379/0
PYTHONPATH=src uvicorn strava_watch.api:app
```

`REDIS_URL` alone also selects Redis. The Redis backend stores JSON projections with a 10-second TTL and deletes the runner key on telemetry release. If Redis is unreachable and `CACHE_REDIS_FALLBACK` is not `0`, the process falls back to the in-memory cache. Set `CACHE_TTL_SECONDS` to override the TTL. Keep Redis passwords in the environment, never in the repository.

## Race replay benchmarks

```bash
# fast local / CI scale
PYTHONPATH=src:. python3 -m benchmarks.race_replay --scale ci

# documented full-scale counts (50,000 runners, 200,000 spectators)
PYTHONPATH=src:. python3 -m benchmarks.race_replay --scale full

# one scenario, JSON metrics
PYTHONPATH=src:. python3 -m benchmarks.race_replay --scale ci --scenario B --json
```

The CLI prints structured pass/fail SLA metrics:

- **Scenario A** (Tokyo/Berlin urban canyon): 15% packet loss, 3-minute tunnel bursts, watermark out-of-order recovery, p99 read latency under 50 ms
- **Scenario B** (Luxor): WBGT 16 °C → 27 °C at km 20, drift flag within 180 s, pack-level recalibration
- **Scenario C**: kill the primary regional edge mid-race, measure failover time and tail latency

`--scale ci` uses a reduced runner/spectator count so the suite finishes quickly. `--scale full` uses the architecture counts; event time is replayed in coarse steps so the run stays executable, and Scenario C fans telemetry out to a representative runner subset while still sampling the spectator read path.

## Status

- Implemented: API schemas and routes, TTL cache with invalidation, Redis backend with in-memory fallback, watermark buffering, region failover, ONNX pace-decay inference, WBGT heat adjustment, cardiac-drift risk, pack-level drift detection and recalibration, race-replay load driver, unit/API/benchmark tests.
- Credentials stay in `.env` or a password manager, not in the repository.

## Setup for Strava

1. Create a Strava API application at https://www.strava.com/settings/api.
2. Copy the client ID and client secret into a local `.env` file (never commit it):

   ```
   STRAVA_CLIENT_ID=your_client_id
   STRAVA_CLIENT_SECRET=your_client_secret
   ```

## Notes

- Keep credentials in `.env` or a password manager, not in the repository.
