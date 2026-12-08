"""Offline weather.gov for the pipeline: recorded responses served for any station."""

import asyncio
import json
import pathlib

import httpx
import pytest

FIX = pathlib.Path(__file__).resolve().parents[2] / "api" / "tests" / "fixtures"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text())


class FakeNWS:
    def __init__(self, delay: float = 0.0):
        self.calls: list[tuple[str, str]] = []  # (route, station)
        self.delay = delay
        self.in_flight = self.peak = 0
        self.fail: dict[tuple[str, str], int] = {}  # (route, station) -> HTTP status
        self.hourly_url = load("points")["properties"]["forecastHourly"]
        self.cache = {n: load(n) for n in ("station", "points", "hourly", "history")}

    def route(self, url: str) -> tuple[str, str]:
        if "/observations" in url:
            return "obs", url.split("/stations/K")[1].split("/")[0]
        if "/stations/K" in url:
            return "station", url.split("/stations/K")[1].split("?")[0]
        if "/points/" in url:
            return "points", ""
        if url.startswith(self.hourly_url):
            return "hourly", ""
        raise AssertionError(f"unexpected call {url}")

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        route, st = self.route(str(request.url))
        self.calls.append((route, st))
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            status = self.fail.get((route, st)) or self.fail.get((route, "*"))
            if status:
                return httpx.Response(status, json={"title": "failure injected by test"})
            body = {"station": "station", "points": "points", "hourly": "hourly", "obs": "history"}[route]
            return httpx.Response(200, json=self.cache[body])
        finally:
            self.in_flight -= 1


@pytest.fixture
def nws():
    return FakeNWS()
