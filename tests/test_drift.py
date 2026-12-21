from datetime import datetime, timedelta, timezone

from strava_watch.drift import DriftMonitor

T0 = datetime(2026, 9, 27, 10, 0, 0, tzinfo=timezone.utc)


def test_pack_drift_detects_error_and_recalibrates():
    monitor = DriftMonitor()
    race = "luxor-marathon-2026"
    for i in range(6):
        runner = f"r{i}"
        monitor.observe_telemetry(race, runner, 20.0, T0)
        monitor.record_prediction(race, runner, 250.0)
        # 8% slower than predicted over 0.4 km.
        actual_pace = 270.0
        distance = 20.4
        event_time = T0 + timedelta(seconds=actual_pace * 0.4)
        error = monitor.observe_telemetry(race, runner, distance, event_time)
        assert error is not None and error > 0.03

    assert monitor.detected(race) is True
    assert monitor.pack_error(race) > 0.03
    assert monitor.recalibration_factor(race) > 1.03
    detected_at = monitor.race_state(race).detected_at
    assert detected_at is not None
    assert (detected_at - T0).total_seconds() <= 180
