# strava_watch

Personal marathon training tracker built around Strava activity data, plus a live race projection service.

## Purpose

Follow marathon training progress in one place: weekly mileage, pace trends, and long-run progression leading up to race day. The live projection service estimates finish times for runners during a race. Its design is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). GCP deployment is in [docs/GCP.md](docs/GCP.md).

## Layout

```
src/strava_watch/
  api.py        FastAPI app: POST /v1/telemetry, GET /v1/runners/{id}/projection
  schemas.py    Request and response models, matching the spec
  cache.py      In-memory and Redis projection cache (10 s TTL)
  watermark.py  Event-time watermark buffer (30 s lateness window)
  model.py      ONNX Runtime CPU pace-decay model
  train.py      Reproducible training/export for models/pace_decay.onnx
  drift.py      Prediction-error drift detection and pack recalibration
  routing.py    Edge region selection and failover
benchmarks/race_replay/   Load driver and SLA evaluation for scenarios A, B, C
models/pace_decay.onnx    Lightweight tabular ONNX artifact
infra/gcp/                Terraform for 3-region Cloud Run + Memorystore + GLB
tests/                    Unit, API, cache, ONNX, drift, and benchmark tests
docs/ARCHITECTURE.md      Design spec
```

## Running locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
PYTHONPATH=src:. .venv/bin/python -m pytest
PYTHONPATH=src .venv/bin/uvicorn strava_watch.api:app --reload
```

The API loads `models/pace_decay.onnx` on startup. To retrain and export:

```bash
PYTHONPATH=src .venv/bin/python -m strava_watch.train --out models/pace_decay.onnx
```

### Redis

Without `REDIS_URL`, the process uses the in-memory cache. Point the API at local Redis or GCP Memorystore with:

```bash
export REDIS_URL=redis://localhost:6379/0
```

### Docker Compose

```bash
docker compose up --build
# API: http://localhost:8080/healthz
```

### Codespaces

Open the repository in GitHub Codespaces. `.devcontainer/` starts Python 3.12 and a Redis service, installs `requirements-dev.txt`, and sets `REDIS_URL`.

## Benchmarks

```bash
# Fast CI / local smoke
PYTHONPATH=src:. python -m benchmarks.race_replay --scale ci

# Larger local run
PYTHONPATH=src:. python -m benchmarks.race_replay --scale local

# Full-scale marathon parameters from the architecture spec
# (50,000 runners, 200,000 spectators, 4 hours). The default full run
# records those targets and executes a representative sample; pass
# --runners 50000 to drive the documented concurrency.
PYTHONPATH=src:. python -m benchmarks.race_replay --scale full
```

Each run writes `reports/benchmark.json`, `reports/index.html`, `reports/openapi.json`, and `reports/api.html`.

- **Scenario A:** 15% packet loss, 3-minute tunnel bursts, watermark recovery, p99 read latency &lt; 50 ms
- **Scenario B:** WBGT 16 °C → 27 °C at km 20, &gt;3% prediction error within 180 s, pack-level recalibration
- **Scenario C:** primary region failover time and tail-latency impact

## GCP

Owner preference is GCP. See [docs/GCP.md](docs/GCP.md) for Terraform under `infra/gcp/`:

- Cloud Run in `us-east1`, `europe-west3`, `asia-northeast1`
- Memorystore for Redis with Direct VPC Egress / Serverless VPC Access
- Artifact Registry
- Global External Application Load Balancer with cross-region failover
- GitHub Actions deploy via Workload Identity Federation (no JSON keys)

Set repository variables `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, and `GCP_SERVICE_ACCOUNT` before running the GCP deploy workflow.

## GitHub Pages

The Pages workflow publishes the HTML SLA report and API docs on pushes to `main`. Enable Pages with the GitHub Actions source in the repository settings.

## Setup for Strava

1. Create a Strava API application at https://www.strava.com/settings/api.
2. Copy the client ID and client secret into a local `.env` file (never commit it):

   ```
   STRAVA_CLIENT_ID=your_client_id
   STRAVA_CLIENT_SECRET=your_client_secret
   ```

## Notes

- Keep credentials in `.env`, Secret Manager, or a password manager, not in the repository.
- API request and response fields match [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) section 6.
