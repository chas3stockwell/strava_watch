"""Open-Meteo course weather and WBGT, with a short in-memory cache.

No API key. If the service is offline, rate-limited, or returns a bad payload,
callers get a stale cached reading when one exists, otherwise an explicit
unavailable report. This module never invents a temperature.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import httpx
from pydantic import BaseModel

from .wbgt import heat_risk, pace_impact, wbgt_celsius

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
CURRENT_VARS = (
    "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,shortwave_radiation"
)
DEFAULT_TTL_SECONDS = 600.0
CacheKey = Tuple[float, float]


class Observation(BaseModel):
    temperature_c: float
    relative_humidity_pct: float
    wind_speed_m_s: float
    precipitation_mm: float
    shortwave_radiation_w_m2: float
    observed_at: Optional[str] = None


class WeatherOut(BaseModel):
    available: bool
    fallback: bool
    stale: bool
    source: str
    temperature_c: Optional[float] = None
    relative_humidity_pct: Optional[float] = None
    wind_speed_m_s: Optional[float] = None
    precipitation_mm: Optional[float] = None
    shortwave_radiation_w_m2: Optional[float] = None
    wet_bulb_c: Optional[float] = None
    globe_c: Optional[float] = None
    wbgt_c: Optional[float] = None
    heat_risk: Optional[str] = None
    pace_impact_sec_per_km: Optional[float] = None
    pace_impact_marathon_sec: Optional[int] = None
    pace_impact_note: Optional[str] = None
    observed_at: Optional[str] = None
    detail: Optional[str] = None


class TtlCache:
    """Monotonic-clock TTL cache. Expired rows stay available as stale fallback."""

    def __init__(self, ttl_seconds: float = DEFAULT_TTL_SECONDS, clock: Optional[Callable[[], float]] = None) -> None:
        self.ttl_seconds = ttl_seconds
        self.clock = clock or time.monotonic
        self._items: Dict[CacheKey, Tuple[float, Observation]] = {}
        self._lock = threading.Lock()

    def get(self, key: CacheKey) -> Optional[Observation]:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            stored_at, value = item
            if self.clock() - stored_at >= self.ttl_seconds:
                return None
            return value

    def get_stale(self, key: CacheKey) -> Optional[Observation]:
        with self._lock:
            item = self._items.get(key)
            return None if item is None else item[1]

    def set(self, key: CacheKey, value: Observation) -> None:
        with self._lock:
            self._items[key] = (self.clock(), value)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


def cache_key(lat: float, lon: float) -> CacheKey:
    return (round(float(lat), 3), round(float(lon), 3))


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def report_from_observation(
    observation: Observation,
    *,
    source: str,
    fallback: bool = False,
    stale: bool = False,
    detail: Optional[str] = None,
) -> WeatherOut:
    wbgt, wet_bulb, globe = wbgt_celsius(
        observation.temperature_c,
        observation.relative_humidity_pct,
        observation.wind_speed_m_s,
        observation.shortwave_radiation_w_m2,
    )
    per_km, total, note = pace_impact(wbgt)
    return WeatherOut(
        available=True,
        fallback=fallback,
        stale=stale,
        source=source,
        temperature_c=_round(observation.temperature_c, 1),
        relative_humidity_pct=_round(observation.relative_humidity_pct, 0),
        wind_speed_m_s=_round(observation.wind_speed_m_s, 2),
        precipitation_mm=_round(observation.precipitation_mm, 2),
        shortwave_radiation_w_m2=_round(observation.shortwave_radiation_w_m2, 1),
        wet_bulb_c=_round(wet_bulb, 2),
        globe_c=_round(globe, 2),
        wbgt_c=_round(wbgt, 2),
        heat_risk=heat_risk(wbgt),
        pace_impact_sec_per_km=per_km,
        pace_impact_marathon_sec=total,
        pace_impact_note=note,
        observed_at=observation.observed_at,
        detail=detail,
    )


def unavailable_report(detail: str) -> WeatherOut:
    return WeatherOut(
        available=False,
        fallback=True,
        stale=False,
        source="unavailable",
        detail=detail,
    )


def parse_open_meteo(payload: dict) -> Observation:
    current = payload.get("current") if isinstance(payload, dict) else None
    if not isinstance(current, dict):
        raise ValueError("Open-Meteo payload has no current block")
    temperature = current.get("temperature_2m")
    humidity = current.get("relative_humidity_2m")
    if temperature is None or humidity is None:
        raise ValueError("Open-Meteo payload is missing temperature or humidity")
    return Observation(
        temperature_c=float(temperature),
        relative_humidity_pct=float(humidity),
        wind_speed_m_s=float(current.get("wind_speed_10m") or 0.0),
        precipitation_mm=float(current.get("precipitation") or 0.0),
        shortwave_radiation_w_m2=float(current.get("shortwave_radiation") or 0.0),
        observed_at=current.get("time"),
    )


def model_wbgt(weather: WeatherOut) -> tuple[float, bool]:
    """WBGT fed to the pace model.

    A live or cached reading is used as-is. When Open-Meteo has nothing, the
    model gets the 16 °C heat baseline and ``assumed`` is true so callers can
    say the figure is not a live measurement.
    """
    if weather.available and weather.wbgt_c is not None:
        return round(float(weather.wbgt_c), 2), False
    return 16.0, True


class OpenMeteoClient:
    def __init__(
        self,
        http: Optional[httpx.Client] = None,
        cache: Optional[TtlCache] = None,
        timeout: float = 5.0,
        base_url: str = OPEN_METEO_URL,
    ) -> None:
        self._http = http
        self.cache = cache or TtlCache()
        self.timeout = timeout
        self.base_url = base_url

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(timeout=self.timeout)
        return self._http

    def _request(self, lat: float, lon: float) -> Observation:
        response = self._client().get(
            self.base_url,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": CURRENT_VARS,
                "wind_speed_unit": "ms",
                "timezone": "UTC",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return parse_open_meteo(response.json())

    def fetch(self, lat: float, lon: float, *, refresh: bool = False) -> WeatherOut:
        key = cache_key(lat, lon)
        if not refresh:
            cached = self.cache.get(key)
            if cached is not None:
                return report_from_observation(cached, source="cache")
        try:
            observation = self._request(lat, lon)
        except Exception as exc:
            stale = self.cache.get_stale(key)
            reason = f"Open-Meteo unavailable ({type(exc).__name__})"
            if stale is not None:
                return report_from_observation(
                    stale,
                    source="stale-cache",
                    fallback=True,
                    stale=True,
                    detail=f"{reason}; serving the last cached reading.",
                )
            return unavailable_report(f"{reason}.")
        self.cache.set(key, observation)
        return report_from_observation(observation, source="open-meteo")

    def fetch_many(
        self,
        points: List[Tuple[float, float]],
        *,
        refresh: bool = False,
    ) -> List[WeatherOut]:
        if len(points) <= 1:
            return [self.fetch(lat, lon, refresh=refresh) for lat, lon in points]
        from concurrent.futures import ThreadPoolExecutor

        workers = min(8, len(points))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(self.fetch, lat, lon, refresh=refresh) for lat, lon in points]
            return [future.result() for future in futures]
