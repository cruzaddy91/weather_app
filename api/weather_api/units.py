"""Unit normalization, done once in the API and never in the UI.

weather.gov reports observations in WMO units (degC, km/h, m/s, percent) and hourly forecasts in
US units (degF, a "10 mph" string). Everything leaving the API carries both imperial and metric,
rounded for display, so the front end only picks which one to show.
"""

import re

COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def c_to_f(c: float | None) -> float | None:
    return None if c is None else c * 9 / 5 + 32


def f_to_c(f: float | None) -> float | None:
    return None if f is None else (f - 32) * 5 / 9


def speed_to_mph(value: float | None, unit_code: str) -> float | None:
    """Convert a WMO speed quantity to mph. Unknown units return None rather than a wrong number."""
    if value is None:
        return None
    unit = unit_code.rsplit(":", 1)[-1]
    if unit == "km_h-1":
        return value / 1.609344
    if unit == "m_s-1":
        return value * 2.2369363
    if unit in ("mi_h-1", "mph"):
        return value
    return None


def temp_to_c(value: float | None, unit_code: str) -> float | None:
    unit = unit_code.rsplit(":", 1)[-1]
    if value is None:
        return None
    if unit == "degC":
        return value
    if unit == "degF":
        return f_to_c(value)
    return None


def parse_mph(text: str | None) -> float | None:
    """'10 mph' -> 10, '5 to 15 mph' -> 15 (the upper bound, the one a reader cares about)."""
    if not text:
        return None
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
    return max(nums) if nums else None


def degrees_to_compass(deg: float | None) -> str | None:
    if deg is None:
        return None
    return COMPASS[round((deg % 360) / 22.5) % 16]


def rnd(x: float | None, nd: int = 0) -> float | None:
    if x is None:
        return None
    r = round(x, nd)
    return int(r) if nd == 0 else r
