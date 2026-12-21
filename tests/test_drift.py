from datetime import datetime, timedelta, timezone

from strava_watch.drift import DriftDetector
from strava_watch.service import ProjectionService
from strava_watch.schemas import TelemetryIn

T0 = datetime(2026, 9, 27, 8, 0, 0, tzinfo=timezone.utc)


def test_detector_flags_and_recalibrates_pack():
    detector = DriftDetector(min_runners=3)
    t = T0
    for i in range(3):
        detector.observe(
            race_id="luxor-marathon-2026",
            runner_id=f"r{i}",
            event_time=t,
            distance_km=21.0,
            observed_pace=330.0,
            predicted_pace=300.0,
            packets=20,
            detection_error=0.06,
            scale_pace=330.0,
        )
    state = detector.race("luxor-marathon-2026")
    assert state.flagged is True
    assert state.recalibrated is True
    assert state.pack_scale > 1.0
    assert state.pack_error > 0.03


def test_detector_ignores_early_race_noise():
    detector = DriftDetector()
    detector.observe(
        race_id="berlin-marathon-2026",
        runner_id="r1",
        event_time=T0,
        distance_km=0.4,
        observed_pace=400.0,
        predicted_pace=280.0,
        packets=2,
        detection_error=0.2,
    )
    assert detector.race("berlin-marathon-2026").flagged is False


def test_service_does_not_flag_steady_cool_running():
    service = ProjectionService()
    for step in range(400):
        t = T0 + timedelta(seconds=step * 5)
        distance = min(12.0, step * 5 / 270.0)
        for i in range(4):
            service.ingest(
                TelemetryIn(
                    race_id="berlin-marathon-2026",
                    runner_id=f"cool_{i}",
                    event_timestamp=t,
                    distance_km=distance,
                    elevation_gain_m=10,
                    heart_rate_bpm=158,
                    wbgt_celsius=16.0,
                )
            )
    assert service.drift.race("berlin-marathon-2026").flagged is False
