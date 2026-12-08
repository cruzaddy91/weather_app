"""Offline upstream: every request is answered from tests/fixtures (recorded real responses).

The fake transport counts calls and tracks how many were in flight at once, which is how the
tests prove caching and parallel fetching instead of assuming them.
"""

import asyncio
import json
import pathlib

import httpx
import pytest

FIX = pathlib.Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text())


class FakeUpstream:
    def __init__(self, delay: float = 0.0):
        self.calls: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.delay = delay
        self.overrides: dict[str, tuple[int, object]] = {}  # route -> (status, body)
        self.points = load("points")["properties"]

    def route(self, request: httpx.Request) -> str:
        url = str(request.url)
        if "nominatim" in url:
            return "geocode"
        if "/points/" in url:
            return "points"
        if url.startswith(self.points["forecastHourly"]):
            return "hourly"
        if url.startswith(self.points["observationStations"]):
            return "stations"
        if "/observations/latest" in url:
            return "observation"
        if "/observations?" in url:
            return "history"
        raise AssertionError(f"unexpected upstream call {url}")

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        name = self.route(request)
        self.calls.append(name)
        assert request.headers["User-Agent"] == "weather-dashboard/1.0"
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            status, body = self.overrides.get(name, (200, None))
            return httpx.Response(status, json=load(name) if body is None else body)
        finally:
            self.in_flight -= 1


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def upstream():
    return FakeUpstream()


@pytest.fixture
def clock():
    return Clock()
