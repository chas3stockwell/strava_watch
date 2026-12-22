# CPU-only edge image: slim Python, ONNX Runtime, fast cold start.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    OMP_NUM_THREADS=1 \
    PACE_MODEL_PATH=/app/models/pace_decay.onnx \
    PORT=8080

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY models ./models
COPY benchmarks ./benchmarks

EXPOSE 8080

# Single worker keeps memory low on edge CPU nodes; Cloud Run scales by instance.
CMD ["sh", "-c", "uvicorn strava_watch.api:app --host 0.0.0.0 --port ${PORT} --workers 1"]
