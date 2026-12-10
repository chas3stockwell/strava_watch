# strava_watch

Personal marathon training tracker built around Strava activity data, plus a framework for live race projections.

## Purpose

Follow marathon training progress in one place: weekly mileage, pace trends, and long-run progression leading up to race day. The live projection service estimates finish times for runners during a race. Its design is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Layout

```
src/strava_watch/
  api.py        FastAPI app: POST /v1/telemetry, GET /v1/runners/{id}/projection
  schemas.py    Request and response models, matching the spec
  cache.py      Projection cache: 10 s TTL, invalidated on new telemetry
  watermark.py  Event-time watermark buffer (30 s lateness window)
  model.py      Pace model interface; StubPaceModel now, ONNX later
  routing.py    Edge region selection and failover
benchmarks/race_replay/scenarios.py   Stress scenarios A, B, C from the spec
tests/                                 Unit and API tests
docs/ARCHITECTURE.md                   Design spec
```

## Running locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m pytest
PYTHONPATH=src .venv/bin/uvicorn strava_watch.api:app --reload
```

## Status

- Implemented: API schemas and routes, TTL cache with invalidation, watermark buffering, region failover selection, unit and API tests.
- Stubbed: the pace model (returns fixed values), the ONNX loader (raises `NotImplementedError`), and the Redis backend (the in-memory cache is used for now).
- Not yet written: the load driver for the race replay scenarios.

## Setup for Strava

1. Create a Strava API application at https://www.strava.com/settings/api.
2. Copy the client ID and client secret into a local `.env` file (never commit it):

   ```
   STRAVA_CLIENT_ID=your_client_id
   STRAVA_CLIENT_SECRET=your_client_secret
   ```

## Notes

- Keep credentials in `.env` or a password manager, not in the repository.
