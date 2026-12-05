import asyncio

import httpx
import pytest
from conftest import FakeUpstream

from weather_api.cache import FORECAST_TTL, TTLCache
from weather_api.service import LocationNotFound, UpstreamError, WeatherService


def run(coro):
    return asyncio.run(coro)


async def fetch(upstream, clock, *queries):
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        svc = WeatherService(client, TTLCache(clock=clock), nominatim_interval=0)
        return [await svc.weather(q) for q in queries]


def test_cold_request_calls_each_upstream_once(upstream, clock):
    (wx,) = run(fetch(upstream, clock, "Boise, ID"))
    assert sorted(upstream.calls) == ["geocode", "hourly", "observation", "points", "stations"]
    assert wx.cached is False
    assert wx.location.name == "Boise" and wx.location.state == "Idaho"
    assert wx.location.grid == "BOI/133,86" and wx.location.time_zone == "America/Boise"


def test_normalized_values_from_the_recorded_observation(upstream, clock):
    (wx,) = run(fetch(upstream, clock, "Boise, ID"))
    c = wx.current
    assert c.station == "KBOI"
    assert (c.temp_c, c.temp_f) == (7, 45)  # 7 degC observed
    assert (c.wind_mph, c.wind_kmh, c.wind_dir) == (17, 28, "NW")  # 27.792 km/h at 310 degrees
    assert c.feels_like_f == 37  # wind chill 2.86 degC
    assert c.humidity_pct == 57 and c.dewpoint_f == 30


def test_hourly_is_trimmed_and_typed(upstream, clock):
    (wx,) = run(fetch(upstream, clock, "Boise, ID"))
    assert len(wx.hourly) == 48
    h = wx.hourly[0]
    assert (h.temp_f, h.wind_mph, h.wind_dir, h.short) == (39, 10, "NW", "Sunny")
    assert h.temp_c == 4 and h.precip_pct == 0 and h.humidity_pct == 76


def test_repeat_request_is_served_from_cache(upstream, clock):
    a, b = run(fetch(upstream, clock, "Boise, ID", "  boise,   id "))
    assert len(upstream.calls) == 5  # the second query, spelled differently, made no calls
    assert a.cached is False and b.cached is True


def test_after_forecast_ttl_only_forecast_and_observation_refetch(upstream, clock):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            svc = WeatherService(client, TTLCache(clock=clock), nominatim_interval=0)
            await svc.weather("Boise, ID")
            clock.t += FORECAST_TTL
            await svc.weather("Boise, ID")

    run(go())
    # geocode, points, and stations stay cached (30 days); only the 15-minute data refetches
    assert sorted(upstream.calls[5:]) == ["hourly", "observation"]


def test_forecast_and_observation_are_fetched_in_parallel(clock):
    slow = FakeUpstream(delay=0.05)
    run(fetch(slow, clock, "Boise, ID"))
    assert slow.max_in_flight == 2


def test_unknown_location(upstream, clock):
    upstream.overrides["geocode"] = (200, [])
    with pytest.raises(LocationNotFound):
        run(fetch(upstream, clock, "Nowhereville, ZZ"))


def test_outside_nws_coverage(upstream, clock):
    upstream.overrides["points"] = (404, {"title": "Data Unavailable For Requested Point"})
    with pytest.raises(LocationNotFound):
        run(fetch(upstream, clock, "Boise, ID"))


def test_upstream_failure_is_an_upstream_error(upstream, clock):
    upstream.overrides["hourly"] = (500, {"title": "Unexpected Problem"})
    with pytest.raises(UpstreamError):
        run(fetch(upstream, clock, "Boise, ID"))


def test_missing_observation_still_returns_forecast(upstream, clock):
    upstream.overrides["observation"] = (404, {"title": "Not Found"})
    (wx,) = run(fetch(upstream, clock, "Boise, ID"))
    assert wx.current.temp_f is None and len(wx.hourly) == 48
