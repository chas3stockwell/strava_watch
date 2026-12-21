"""Wet-bulb globe temperature from temperature, humidity, wind, and sun.

Wet-bulb temperature uses the Stull (2011) approximation. Globe temperature,
and a small bump on the natural wet bulb, add a solar load that wind strips
away. Outdoor WBGT then uses the ISO 7243 weights:

    0.7 * natural wet bulb + 0.2 * globe + 0.1 * dry bulb

Heat-risk bands follow the ACSM road-race scale:
    < 18 °C LOW, 18–23 MODERATE, 23–28 HIGH, >= 28 EXTREME.
"""

from __future__ import annotations

import math

# Full-sun globe rise is capped so a dead-calm reading cannot run away.
_MAX_SOLAR_LIFT_C = 18.0
_MAX_WET_BULB_BUMP_C = 3.0


def wet_bulb_stull(temp_c: float, relative_humidity_pct: float) -> float:
    """Psychrometric wet-bulb temperature (°C), Stull 2011.

    ``relative_humidity_pct`` is percent (0–100), not a fraction.
    The result is clamped so wet bulb never exceeds dry bulb.
    """
    temperature = float(temp_c)
    humidity = min(100.0, max(0.0, float(relative_humidity_pct)))
    wet_bulb = (
        temperature * math.atan(0.151977 * math.sqrt(humidity + 8.313659))
        + math.atan(temperature + humidity)
        - math.atan(humidity - 1.676331)
        + 0.00391838 * (humidity ** 1.5) * math.atan(0.023101 * humidity)
        - 4.686035
    )
    return min(temperature, wet_bulb)


def globe_temperature_c(
    temp_c: float,
    wind_m_s: float,
    shortwave_w_m2: float,
) -> float:
    """Approximate black-globe temperature (°C).

    About 12 °C of globe rise in 1000 W/m² sun at 1 m/s of wind, falling with
    the square root of wind speed. At night (no shortwave) the globe matches
    air temperature.
    """
    wind = max(0.3, float(wind_m_s))
    solar = max(0.0, float(shortwave_w_m2))
    solar_lift = min(_MAX_SOLAR_LIFT_C, (solar / 1000.0) * 12.0 / math.sqrt(wind))
    return float(temp_c) + solar_lift


def natural_wet_bulb_c(
    temp_c: float,
    relative_humidity_pct: float,
    wind_m_s: float,
    shortwave_w_m2: float,
) -> float:
    """Natural wet bulb: Stull wet bulb plus a wind-scaled solar bump."""
    wet_bulb = wet_bulb_stull(temp_c, relative_humidity_pct)
    wind = max(0.3, float(wind_m_s))
    solar = max(0.0, float(shortwave_w_m2))
    bump = min(_MAX_WET_BULB_BUMP_C, (solar / 1000.0) * 1.8 / (wind ** 0.4))
    return min(float(temp_c), wet_bulb + bump)


def wbgt_celsius(
    temp_c: float,
    relative_humidity_pct: float,
    wind_m_s: float = 1.0,
    shortwave_w_m2: float = 0.0,
) -> tuple[float, float, float]:
    """Return ``(wbgt, natural_wet_bulb, globe)`` in °C."""
    dry_bulb = float(temp_c)
    wet_bulb = natural_wet_bulb_c(dry_bulb, relative_humidity_pct, wind_m_s, shortwave_w_m2)
    globe = globe_temperature_c(dry_bulb, wind_m_s, shortwave_w_m2)
    wbgt = 0.7 * wet_bulb + 0.2 * globe + 0.1 * dry_bulb
    return wbgt, wet_bulb, globe


def heat_risk(wbgt: float) -> str:
    """ACSM-style road-race heat risk for an outdoor WBGT in °C."""
    if wbgt < 18.0:
        return "LOW"
    if wbgt < 23.0:
        return "MODERATE"
    if wbgt < 28.0:
        return "HIGH"
    return "EXTREME"


def pace_impact(wbgt: float) -> tuple[float, int, str]:
    """Estimated marathon slowdown versus a 15 °C WBGT day.

    Returns seconds per kilometre, total seconds over 42.195 km, and a short
    note. The slope steepens once WBGT enters the high and extreme bands.
    """
    excess = max(0.0, float(wbgt) - 15.0)
    per_km = excess * 1.15
    if wbgt > 23.0:
        per_km += (float(wbgt) - 23.0) * 1.8
    if wbgt >= 28.0:
        per_km += (float(wbgt) - 28.0) * 2.2
    per_km = round(per_km, 2)
    total = int(round(per_km * 42.195))
    return per_km, total, pace_impact_note(per_km, total)


def pace_impact_note(per_km: float, total_seconds: int) -> str:
    if total_seconds <= 0:
        return "No expected heat slowdown below a 15 °C WBGT baseline."
    minutes, seconds = divmod(total_seconds, 60)
    if minutes:
        clock = f"{minutes}:{seconds:02d}"
    else:
        clock = f"{seconds}s"
    return (
        f"+{per_km:.2f} s/km · about +{clock} over 42.195 km "
        "versus a 15 °C WBGT day."
    )
