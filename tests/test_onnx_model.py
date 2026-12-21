from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import onnxruntime as ort

from strava_watch.features import N_FEATURES, feature_vector
from strava_watch.model import OnnxPaceModel, risk_from_score
from strava_watch.schemas import CardiacDriftRisk, TelemetryIn
from strava_watch.train import default_model_path, train_and_export

T0 = datetime(2026, 9, 27, 9, 42, 15, tzinfo=timezone.utc)


def _telemetry(**over) -> TelemetryIn:
    base = dict(
        race_id="berlin-marathon-2026",
        runner_id="r_88412",
        event_timestamp=T0,
        distance_km=24.5,
        elevation_gain_m=42,
        heart_rate_bpm=168,
        wbgt_celsius=19.4,
        routing_policy="BALANCED_SLA",
    )
    base.update(over)
    return TelemetryIn(**base)


def test_onnx_artifact_loads_and_has_expected_io():
    path = default_model_path()
    if not path.exists():
        train_and_export(path)
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    outputs = session.get_outputs()
    assert inputs[0].shape[-1] == N_FEATURES
    features = feature_vector(_telemetry()).reshape(1, -1)
    raw = session.run(None, {inputs[0].name: features})[0]
    assert np.asarray(raw).reshape(-1).shape[0] == 3
    assert outputs


def test_pace_decay_and_heat_and_cardiac_risk():
    model = OnnxPaceModel(str(default_model_path()))
    early = model.predict(_telemetry(distance_km=8.0, wbgt_celsius=16.0, heart_rate_bpm=150))
    late = model.predict(_telemetry(distance_km=36.0, wbgt_celsius=16.0, heart_rate_bpm=150))
    assert late.next_5k_pace_sec_per_km > early.next_5k_pace_sec_per_km

    cool = model.predict(_telemetry(wbgt_celsius=16.0))
    hot = model.predict(_telemetry(wbgt_celsius=27.0))
    assert hot.heat_drift_adjustment_sec > cool.heat_drift_adjustment_sec
    assert hot.next_5k_pace_sec_per_km > cool.next_5k_pace_sec_per_km

    low = model.predict(_telemetry(heart_rate_bpm=142, distance_km=6.0, wbgt_celsius=14.0))
    high = model.predict(_telemetry(heart_rate_bpm=186, distance_km=38.0, wbgt_celsius=28.0))
    assert low.cardiac_drift_risk == CardiacDriftRisk.LOW
    assert high.cardiac_drift_risk in {CardiacDriftRisk.MODERATE, CardiacDriftRisk.HIGH}
    assert risk_from_score(0.2) == CardiacDriftRisk.LOW
    assert 2 * 3600 <= early.predicted_finish_seconds <= 4 * 3600


def test_missing_artifact_is_auto_generated(tmp_path: Path):
    target = tmp_path / "pace_decay.onnx"
    model = OnnxPaceModel(str(target))
    assert target.exists()
    projection = model.predict(_telemetry())
    assert projection.next_5k_pace_sec_per_km > 0
