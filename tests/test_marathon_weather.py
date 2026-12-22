"""WBGT math and the Open-Meteo client (HTTP is mocked)."""

import httpx

from strava_watch.marathons.wbgt import heat_risk, pace_impact, wbgt_celsius, wet_bulb_stull
from strava_watch.marathons.weather import OpenMeteoClient, TtlCache


def test_stull_wet_bulb_and_heat_bands():
    # Published-shape check: 20 °C at 50% RH is about 13.7 °C wet bulb.
    assert round(wet_bulb_stull(20, 50), 2) == 13.70
    assert wet_bulb_stull(25, 80) > wet_bulb_stull(25, 30)
    assert wet_bulb_stull(30, 50) <= 30

    calm_sun = wbgt_celsius(30, 50, wind_m_s=0.5, shortwave_w_m2=900)[0]
    windy_sun = wbgt_celsius(30, 50, wind_m_s=8, shortwave_w_m2=900)[0]
    calm_night = wbgt_celsius(30, 50, wind_m_s=0.5, shortwave_w_m2=0)[0]
    assert calm_sun > windy_sun
    assert calm_sun > calm_night

    assert heat_risk(17.9) == "LOW"
    assert heat_risk(18) == "MODERATE"
    assert heat_risk(22.99) == "MODERATE"
    assert heat_risk(23) == "HIGH"
    assert heat_risk(27.99) == "HIGH"
    assert heat_risk(28) == "EXTREME"

    cool_per_km, cool_total, cool_note = pace_impact(14.9)
    assert cool_per_km == 0
    assert cool_total == 0
    assert "No expected heat slowdown" in cool_note
    warm_per_km, warm_total, warm_note = pace_impact(20)
    assert warm_per_km > 0 and warm_total > 0
    assert "s/km" in warm_note
    assert pace_impact(30)[0] > pace_impact(24)[0] > warm_per_km


class _Box:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False
        self.temp = 18.0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        assert request.url.params["wind_speed_unit"] == "ms"
        assert "temperature_2m" in request.url.params["current"]
        if self.fail:
            return httpx.Response(503, json={"reason": "rate limited"})
        return httpx.Response(
            200,
            json={
                "current": {
                    "time": "2026-12-21T12:00:00Z",
                    "temperature_2m": self.temp,
                    "relative_humidity_2m": 55,
                    "wind_speed_10m": 3.2,
                    "precipitation": 0.0,
                    "shortwave_radiation": 120,
                }
            },
        )


def _client(box: _Box, cache: TtlCache) -> OpenMeteoClient:
    return OpenMeteoClient(http=httpx.Client(transport=httpx.MockTransport(box.handler)), cache=cache)


def test_open_meteo_caches_and_falls_back():
    box = _Box()
    clock = [0.0]
    cache = TtlCache(ttl_seconds=600, clock=lambda: clock[0])
    client = _client(box, cache)

    first = client.fetch(42.25, -71.52)
    second = client.fetch(42.25, -71.52)
    assert box.calls == 1
    assert first.source == "open-meteo"
    assert second.source == "cache"
    assert first.available is True
    assert first.fallback is False
    assert first.temperature_c == 18.0
    assert first.heat_risk in {"LOW", "MODERATE", "HIGH", "EXTREME"}
    assert first.wbgt_c is not None
    assert second.wbgt_c == first.wbgt_c

    refreshed = client.fetch(42.25, -71.52, refresh=True)
    assert box.calls == 2
    assert refreshed.source == "open-meteo"

    clock[0] = 600
    box.fail = True
    stale = client.fetch(42.25, -71.52, refresh=True)
    assert stale.available is True
    assert stale.fallback is True
    assert stale.stale is True
    assert stale.source == "stale-cache"
    assert stale.temperature_c == 18.0
    assert "Open-Meteo unavailable" in (stale.detail or "")

    offline_box_fail = _Box()
    offline_box_fail.fail = True
    missing = OpenMeteoClient(
        http=httpx.Client(transport=httpx.MockTransport(offline_box_fail.handler)),
        cache=TtlCache(),
    )
    report = missing.fetch(1, 2)
    assert report.available is False
    assert report.fallback is True
    assert report.source == "unavailable"
    assert report.temperature_c is None
    assert report.wbgt_c is None


def test_open_meteo_rejects_incomplete_payload():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"current": {"time": "2026-12-21T12:00:00Z"}})

    client = OpenMeteoClient(http=httpx.Client(transport=httpx.MockTransport(handler)), cache=TtlCache())
    report = client.fetch(10, 10)
    assert report.available is False
    assert report.source == "unavailable"
