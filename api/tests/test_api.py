import httpx
from fastapi.testclient import TestClient

from weather_api.cache import TTLCache
from weather_api.main import app
from weather_api.service import WeatherService


def client_with(upstream):
    tc = TestClient(app)
    tc.__enter__()  # runs the lifespan, then the service is swapped for one on the fake upstream
    app.state.service = WeatherService(
        httpx.AsyncClient(transport=httpx.MockTransport(upstream)), TTLCache(), nominatim_interval=0
    )
    return tc


def test_health(upstream):
    tc = client_with(upstream)
    assert tc.get("/v1/health").json() == {"ok": True}
    tc.__exit__(None, None, None)


def test_weather_contract(upstream):
    tc = client_with(upstream)
    r = tc.get("/v1/weather", params={"q": "Boise, ID"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"location", "current", "hourly", "model", "cached", "source"}
    assert body["current"]["station"] == "KBOI" and len(body["hourly"]) == 48
    assert body["model"] is None  # this service was built without a forecaster
    tc.__exit__(None, None, None)


def test_status_codes(upstream):
    tc = client_with(upstream)
    assert tc.get("/v1/weather").status_code == 422  # q is required
    assert tc.get("/v1/weather", params={"q": "x"}).status_code == 422  # too short
    upstream.overrides["geocode"] = (200, [])
    assert tc.get("/v1/weather", params={"q": "Nowhere, ZZ"}).status_code == 404
    upstream.overrides["geocode"] = (503, {})
    r = tc.get("/v1/weather", params={"q": "Somewhere, ZZ"})
    assert r.status_code == 502 and "unavailable" in r.json()["detail"]
    tc.__exit__(None, None, None)


def test_cors_allows_only_configured_origin(upstream):
    tc = client_with(upstream)
    ok = tc.get("/v1/health", headers={"Origin": "http://localhost:3000"})
    bad = tc.get("/v1/health", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "access-control-allow-origin" not in bad.headers
    tc.__exit__(None, None, None)
