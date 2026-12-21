from datetime import timedelta

from strava_watch.watermark import WatermarkBuffer
from tests.test_scaffold import T0


def test_watermark_holds_packets_inside_lateness_window():
    buf = WatermarkBuffer()
    assert buf.add(T0, "a") == []
    assert buf.add(T0 + timedelta(seconds=20), "b") == []
    released = buf.add(T0 + timedelta(seconds=55), "c")
    assert released == ["a", "b"]
    assert buf.watermark == T0 + timedelta(seconds=25)
