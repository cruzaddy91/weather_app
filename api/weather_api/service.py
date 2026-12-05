r"""Fetch, combine, and normalize weather for one location query.

Call graph for a cold request (five upstream calls):

    geocode (Nominatim) -> points (weather.gov) -> stations
                                               \-> hourly forecast   } in parallel
                                                   latest observation } (needs stations)

A warm request skips geocode, points, and stations (30-day cache), and the hourly forecast and
observation are fetched together with asyncio.gather, so wall time is one round trip, not two.
The whole combined response is also cached for 15 minutes.
"""

import asyncio
import time

import httpx

from . import units as U
from .cache import FORECAST_TTL, LOCATION_TTL, TTLCache
from .models import Current, Hour, Location, Weather

USER_AGENT = "weather-dashboard/1.0"  # generic client name; never personal contact details
NOMINATIM = "https://nominatim.openstreetmap.org/search"
NWS = "https://api.weather.gov"
HOURS = 48


class LocationNotFound(Exception):
    pass


class UpstreamError(Exception):
    pass


def _norm(q: str) -> str:
    return " ".join(q.lower().replace(",", " , ").split())


class WeatherService:
    def __init__(
        self, client: httpx.AsyncClient, cache: TTLCache | None = None, nominatim_interval: float = 1.0
    ):
        self.client = client
        # Not `cache or TTLCache()`: an empty cache has len 0, so `or` would silently replace it.
        self.cache = cache if cache is not None else TTLCache()
        # Nominatim's usage policy is at most one request per second per client.
        self._geo_lock = asyncio.Lock()
        self._geo_last = 0.0
        self._geo_interval = nominatim_interval

    async def _get(self, url: str, params: dict | None = None, accept: str = "application/geo+json"):
        try:
            r = await self.client.get(
                url, params=params, headers={"User-Agent": USER_AGENT, "Accept": accept}
            )
        except httpx.HTTPError as e:
            raise UpstreamError(f"{url}: {e.__class__.__name__}") from e
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise UpstreamError(f"{url}: HTTP {r.status_code}")
        return r.json()

    async def geocode(self, q: str) -> dict:
        key = "geo:" + _norm(q)
        if (hit := self.cache.get(key)) is not None:
            return hit
        async with self._geo_lock:
            wait = self._geo_interval - (time.monotonic() - self._geo_last)
            if wait > 0:
                await asyncio.sleep(wait)
            data = await self._get(
                NOMINATIM,
                {"q": q, "format": "jsonv2", "countrycodes": "us", "limit": 1, "addressdetails": 1},
                accept="application/json",
            )
            self._geo_last = time.monotonic()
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
        hourly, obs = await asyncio.gather(
            self._get(grid["hourly"]),
            self._get(f"{NWS}/stations/{grid['station']}/observations/latest"),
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
