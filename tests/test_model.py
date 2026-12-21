from datetime import datetime, timezone
from pathlib import Path

from strava_watch.features import RunnerState, build_feature_vector
from strava_watch.model import OnnxPaceModel, StubPaceModel, load_default_model
from strava_watch.schemas import CardiacDriftRisk, TelemetryIn
from strava_watch.train_model import ensure_model, generate_training_table

T0 = datetime(2026, 9, 27, 9, 42, 15, tzinfo=timezone.utc)


def packet(**over):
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


def _state(pace=280.0, elapsed=7000.0):
    return RunnerState(
        race_id="berlin-marathon-2026",
        first_event_time=T0,
        first_distance_km=0.0,
        last_event_time=T0,
        last_distance_km=24.5,
        rolling_pace_sec_per_km=pace,
        elapsed_seconds=elapsed,
        packets=20,
        recent_paces=[pace, pace, pace],
    )


def test_training_table_shapes():
    x, y = generate_training_table(n_samples=32, seed=1)
    assert x.shape == (32, 8)
    assert y.shape == (32,)
    assert (y > 150).all()


def test_ensure_model_uses_existing_artifact():
    path = ensure_model()
    assert path.exists()
    assert path.stat().st_size > 0


def test_onnx_model_loads_and_predicts():
    model = load_default_model()
    proj = model.predict(packet(), state=_state())
    assert proj.predicted_finish_seconds > 0
    assert 150 <= proj.next_5k_pace_sec_per_km <= 720
    assert proj.heat_drift_adjustment_sec >= 0
    assert proj.cardiac_drift_risk in CardiacDriftRisk


def test_onnx_heat_increases_pace_and_adjustment():
    model = OnnxPaceModel(ensure_model())
    cool = model.predict(packet(wbgt_celsius=16.0), state=_state())
    hot = model.predict(packet(wbgt_celsius=27.0), state=_state())
    assert hot.remaining_pace_sec_per_km > cool.remaining_pace_sec_per_km
    assert hot.heat_drift_adjustment_sec > cool.heat_drift_adjustment_sec
    assert cool.heat_drift_adjustment_sec == 0.0


def test_onnx_pace_decay_with_distance():
    model = load_default_model()
    early = model.predict(packet(distance_km=8.0), state=_state(pace=270.0, elapsed=2200.0))
    late = model.predict(packet(distance_km=35.0), state=_state(pace=270.0, elapsed=9800.0))
    assert late.remaining_pace_sec_per_km >= early.remaining_pace_sec_per_km - 5


def test_cardiac_risk_bands():
    model = load_default_model()
    low = model.predict(packet(heart_rate_bpm=148), state=_state())
    mid = model.predict(packet(heart_rate_bpm=168), state=_state())
    high = model.predict(packet(heart_rate_bpm=180), state=_state())
    assert low.cardiac_drift_risk == CardiacDriftRisk.LOW
    assert mid.cardiac_drift_risk == CardiacDriftRisk.MODERATE
    assert high.cardiac_drift_risk == CardiacDriftRisk.HIGH


def test_pack_scale_slows_projection():
    model = load_default_model()
    base = model.predict(packet(), state=_state(), pack_scale=1.0)
    scaled = model.predict(packet(), state=_state(), pack_scale=1.15)
    assert scaled.predicted_finish_seconds > base.predicted_finish_seconds
    assert scaled.next_5k_pace_sec_per_km > base.next_5k_pace_sec_per_km


def test_stub_model_still_available():
    proj = StubPaceModel().predict(packet())
    assert proj.predicted_finish_seconds == 2 * 3600 + 58 * 60 + 14


def test_feature_vector_dim():
    row = build_feature_vector(packet(), _state())
    assert row.shape == (8,)


def test_missing_model_path_raises_or_builds(tmp_path: Path):
    target = tmp_path / "pace_decay.onnx"
    built = ensure_model(target)
    assert built.exists()
    model = OnnxPaceModel(built)
    assert model.predict(packet(), state=_state()).predicted_finish_seconds > 0
