r"""Fetch, combine, and normalize weather for one location query.

Call graph for a cold request (five upstream calls):

    geocode (Nominatim) -> points (weather.gov) -> stations
                                               \-> hourly forecast          } all in parallel
                                                   latest observation        } (need stations)
                                                   8 days of observations    } (4 windows, model input)

A warm request skips geocode, points, and stations (30-day cache), and the rest is fetched together
with asyncio.gather, so wall time is one round trip, not six. The whole combined response is also
cached for 15 minutes. The model is fail-soft: if its history fetch fails, the forecast still serves.
Every call goes through the shared Upstream client (upstream.py): rate limits, retries, breaker, logs.
"""

import asyncio
import time
from dataclasses import replace

import httpx

from . import units as U
from . import upstream as _up
from .cache import FORECAST_TTL, LOCATION_TTL, TTLCache
from .forecast import Forecaster, history_windows, hourly_from_nws, now_utc
from .models import Current, Hour, Location, Weather
from .upstream import USER_AGENT, CircuitOpen, Upstream, UpstreamError

__all__ = ["USER_AGENT", "CircuitOpen", "LocationNotFound", "UpstreamError", "WeatherService", "NWS"]

NOMINATIM = "https://nominatim.openstreetmap.org/search"
NWS = "https://api.weather.gov"
PROBE = f"{NWS}/stations/KBOI"  # small, CDN-cached JSON; proves DNS, TLS, and weather.gov are up
PROBE_TTL = 30.0
HOURS = 48


class LocationNotFound(Exception):
    pass


def _norm(q: str) -> str:
    return " ".join(q.lower().replace(",", " , ").split())


class WeatherService:
    def __init__(
        self,
        client: httpx.AsyncClient,
        cache: TTLCache | None = None,
        nominatim_interval: float = 1.0,
        forecaster: Forecaster | None = None,
        now=now_utc,
        upstream: Upstream | None = None,
    ):
        self.forecaster = forecaster
        self.now = now
        # Not `cache or TTLCache()`: an empty cache has len 0, so `or` would silently replace it.
        self.cache = cache if cache is not None else TTLCache()
        # Nominatim's usage policy is at most one request per second per client: a bucket of one.
        rate = 1.0 / nominatim_interval if nominatim_interval > 0 else 1e9
        nominatim = replace(_up.DEFAULT, rate=rate, burst=1)
        self.up = upstream or Upstream(client, policies={"nominatim.openstreetmap.org": nominatim})

    async def _get(self, url: str, params: dict | None = None, accept: str = "application/geo+json"):
        return await self.up.get_json(url, params, accept=accept, missing_ok=True)

    async def _get_soft(self, url: str, params: dict):
        """Model inputs only: a failure here drops the model, never the whole response."""
        try:
            return await self._get(url, params)
        except UpstreamError:
            return None

    async def probe(self) -> dict:
        """Deep health: one cheap weather.gov call, cached so the endpoint cannot be used to flood it."""
        if (hit := self.cache.get("probe")) is not None:
            return hit | {"cached": True}
        t0 = time.perf_counter()
        try:
            await self.up.get_json(PROBE)
            out = {"ok": True}
        except UpstreamError as e:
            out = {"ok": False, "error": str(e)}
        out |= {"target": PROBE, "ms": round((time.perf_counter() - t0) * 1000, 1), "cached": False}
        self.cache.set("probe", out, PROBE_TTL)
        return out

    def _model(self, hist: list, grid: dict):
        if any(h is None for h in hist):
            return None
        frame = hourly_from_nws([h.get("features", []) for h in hist])
        return self.forecaster.predict(frame, grid["time_zone"], grid["station"])

    async def geocode(self, q: str) -> dict:
        key = "geo:" + _norm(q)
        if (hit := self.cache.get(key)) is not None:
            return hit
        data = await self._get(
            NOMINATIM,
            {"q": q, "format": "jsonv2", "countrycodes": "us", "limit": 1, "addressdetails": 1},
            accept="application/json",
        )
        if not data:
            raise LocationNotFound(q)
        top = data[0]
        addr = top.get("address", {})
        geo = {
            # weather.gov redirects coordinates with more than 4 decimals, so round once here.
            "lat": round(float(top["lat"]), 4),
            "lon": round(float(top["lon"]), 4),
            "name": addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("hamlet")
            or top.get("name")
            or q,
            "state": addr.get("state"),
        }
        self.cache.set(key, geo, LOCATION_TTL)
        return geo

    async def grid(self, lat: float, lon: float) -> dict:
        key = f"grid:{lat},{lon}"
        if (hit := self.cache.get(key)) is not None:
            return hit
        points = await self._get(f"{NWS}/points/{lat},{lon}")
        if not points:
            raise LocationNotFound(f"{lat},{lon} is outside National Weather Service coverage")
        p = points["properties"]
        stations = await self._get(p["observationStations"])
        feats = (stations or {}).get("features") or []
        if not feats:
            raise UpstreamError("no observation stations for this grid")
        st = feats[0]["properties"]
        grid = {
            "hourly": p["forecastHourly"],
            "time_zone": p["timeZone"],
            "grid": f"{p['gridId']}/{p['gridX']},{p['gridY']}",
            "station": st["stationIdentifier"],
            "station_name": st["name"],
        }
        self.cache.set(key, grid, LOCATION_TTL)
        return grid

    async def weather(self, q: str) -> Weather:
        q = q.strip()
        if not q:
            raise LocationNotFound("empty query")
        key = "wx:" + _norm(q)
        if (hit := self.cache.get(key)) is not None:
            return hit.model_copy(update={"cached": True})
        geo = await self.geocode(q)
        grid = await self.grid(geo["lat"], geo["lon"])
        station_url = f"{NWS}/stations/{grid['station']}/observations"
        want_model = self.forecaster is not None and self.forecaster.available
        windows = history_windows(self.now()) if want_model else []
        hourly, obs, *hist = await asyncio.gather(
            self._get(grid["hourly"]),
            self._get(f"{station_url}/latest"),
            *[self._get_soft(station_url, {"start": a, "end": b, "limit": 500}) for a, b in windows],
        )
        if not hourly:
            raise UpstreamError("hourly forecast unavailable")
        wx = Weather(
            location=Location(
                query=q,
                name=geo["name"],
                state=geo["state"],
                lat=geo["lat"],
                lon=geo["lon"],
                time_zone=grid["time_zone"],
                grid=grid["grid"],
            ),
            current=current_from(obs, grid),
            hourly=hours_from(hourly)[:HOURS],
            model=self._model(hist, grid) if want_model else None,
            cached=False,
        )
        self.cache.set(key, wx, FORECAST_TTL)
        return wx


def _q(props: dict, name: str) -> tuple[float | None, str]:
    v = props.get(name) or {}
    return v.get("value"), v.get("unitCode", "")


def current_from(obs: dict | None, grid: dict) -> Current:
    p = (obs or {}).get("properties", {})
    t_c = U.temp_to_c(*_q(p, "temperature"))
    dew_c = U.temp_to_c(*_q(p, "dewpoint"))
    chill_c = U.temp_to_c(*_q(p, "windChill"))
    heat_c = U.temp_to_c(*_q(p, "heatIndex"))
    feels_c = chill_c if chill_c is not None else heat_c
    mph = U.speed_to_mph(*_q(p, "windSpeed"))
    hum, _ = _q(p, "relativeHumidity")
    wdir, _ = _q(p, "windDirection")
    return Current(
        observed_at=p.get("timestamp"),
        station=grid["station"],
        station_name=grid["station_name"],
        conditions=p.get("textDescription") or None,
        temp_f=U.rnd(U.c_to_f(t_c)),
        temp_c=U.rnd(t_c),
        feels_like_f=U.rnd(U.c_to_f(feels_c)),
        feels_like_c=U.rnd(feels_c),
        humidity_pct=U.rnd(hum),
        dewpoint_f=U.rnd(U.c_to_f(dew_c)),
        dewpoint_c=U.rnd(dew_c),
        wind_mph=U.rnd(mph),
        wind_kmh=U.rnd(None if mph is None else mph * 1.609344),
        wind_dir=U.degrees_to_compass(wdir),
    )


def hours_from(hourly: dict) -> list[Hour]:
    out = []
    for h in hourly["properties"]["periods"]:
        t = h.get("temperature")
        t_f = t if h.get("temperatureUnit") == "F" else U.c_to_f(t)
        out.append(
            Hour(
                start=h["startTime"],
                is_day=bool(h.get("isDaytime")),
                temp_f=U.rnd(t_f),
                temp_c=U.rnd(U.f_to_c(t_f)),
                precip_pct=U.rnd((h.get("probabilityOfPrecipitation") or {}).get("value")),
                humidity_pct=U.rnd((h.get("relativeHumidity") or {}).get("value")),
                wind_mph=U.rnd(U.parse_mph(h.get("windSpeed"))),
                wind_dir=h.get("windDirection") or None,
                short=h.get("shortForecast") or "",
            )
        )
    return out
