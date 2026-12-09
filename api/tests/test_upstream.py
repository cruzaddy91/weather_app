"""Fault injection for the connections layer: every failure path is forced, then checked.

Time is fake (an injected clock and sleep), so backoff, cooldown, and rate limits run instantly
and the waits they asked for can be asserted exactly.
"""

import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from weather_api import log as applog
from weather_api.cache import TTLCache
from weather_api.main import app
from weather_api.service import WeatherService
from weather_api.upstream import Breaker, CircuitOpen, Policy, Upstream, UpstreamError

URL = "https://api.weather.gov/stations/KBOI"


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def __call__(self):
        return self.t

    async def sleep(self, s):
        self.slept.append(s)
        self.t += s


class Script:
    """A transport that answers from a script: ints are statuses, exceptions are raised."""

    def __init__(self, *steps, then=200, headers=None):
        self.steps, self.then, self.headers, self.calls = list(steps), then, headers or {}, 0

    def __call__(self, request):
        self.calls += 1
        step = self.steps.pop(0) if self.steps else self.then
        if isinstance(step, Exception):
            raise step
        return httpx.Response(step, json={"ok": step}, headers=self.headers)


def call(transport, policy=None, n=1, rng=lambda: 1.0, clock=None, url=URL, **kw):
    clock = clock or Clock()

    async def inner():
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            up = Upstream(client, default=policy or Policy(), clock=clock, sleep=clock.sleep, rng=rng)
            out = []
            for _ in range(n):
                try:
                    out.append(await up.get_json(url, **kw))
                except UpstreamError as e:
                    out.append(e)
            return up, out

    up, out = asyncio.run(inner())
    return up, out, clock


# --- retries ----------------------------------------------------------------------------------------


def test_transient_503_is_retried_with_exponential_backoff():
    t = Script(503, 503)
    up, [res], clock = call(t)
    assert res == {"ok": 200} and t.calls == 3
    assert clock.slept == [0.25, 0.5]  # rng pinned at its maximum: base, then base * 2
    assert up.snapshot()["api.weather.gov"]["retries"] == 2


def test_full_jitter_draws_anywhere_from_zero_to_the_ceiling():
    _, _, clock = call(Script(503, 503), rng=lambda: 0.5)
    assert clock.slept == [0.125, 0.25]
    _, _, capped = call(Script(503, 503, 503, 503), Policy(attempts=5, backoff_base=1, backoff_cap=2))
    assert capped.slept == [1, 2, 2, 2]  # the cap bounds the exponential growth


def test_connection_errors_and_timeouts_are_retried():
    t = Script(httpx.ConnectError("refused"), httpx.ReadTimeout("slow"))
    _, [res], _ = call(t)
    assert res == {"ok": 200} and t.calls == 3


def test_retries_give_up_after_the_last_attempt():
    t = Script(then=502)
    up, [err], _ = call(t)
    assert isinstance(err, UpstreamError) and err.status == 502 and t.calls == 3
    assert up.snapshot()["api.weather.gov"]["last_error"] == "HTTP 502"


@pytest.mark.parametrize("status", [400, 403, 404])
def test_client_errors_are_not_retried(status):
    t = Script(then=status)
    _, [err], _ = call(t)
    assert isinstance(err, UpstreamError) and err.status == status and t.calls == 1


def test_404_is_an_answer_when_the_caller_allows_it():
    _, [res], _ = call(Script(then=404), missing_ok=True)
    assert res is None


def test_retry_after_is_honored_and_a_long_one_means_give_up():
    _, [res], clock = call(Script(429, headers={"Retry-After": "2"}))
    assert res == {"ok": 200} and clock.slept == [2.0]
    t = Script(then=429, headers={"Retry-After": "120"})
    _, [err], clock = call(t)
    assert isinstance(err, UpstreamError) and t.calls == 1 and clock.slept == []


# --- circuit breaker ----------------------------------------------------------------------------------


FAST_TRIP = Policy(attempts=1, window=4, min_calls=4, failure_rate=0.5, cooldown=30)


def test_breaker_opens_on_failure_share_then_fails_fast_without_calling_upstream():
    t = Script(then=503)
    up, out, _ = call(t, FAST_TRIP, n=6)
    assert t.calls == 4  # the 5th and 6th never left the process
    assert all(isinstance(e, CircuitOpen) for e in out[4:])
    s = up.snapshot()["api.weather.gov"]
    assert s["breaker"] == "open" and s["rejected_open"] == 2 and s["breaker_opens"] == 1


def test_breaker_tolerates_a_minority_of_failures():
    t = Script(503, 200, 200, 200, 503, then=200)  # never 2 failures in any 4 calls
    up, out, _ = call(t, FAST_TRIP, n=8)
    assert t.calls == 8 and up.snapshot()["api.weather.gov"]["breaker"] == "closed"


def test_client_errors_do_not_trip_the_breaker():
    up, _, _ = call(Script(then=404), FAST_TRIP, n=10, missing_ok=True)
    assert up.snapshot()["api.weather.gov"]["breaker"] == "closed"


def test_half_open_lets_one_probe_through_and_its_result_decides():
    clock = Clock()
    b = Breaker(FAST_TRIP, clock)
    for _ in range(4):
        b.record(True)
    assert b.state == "open" and not b.allow()
    clock.t = 29.9
    assert not b.allow()
    clock.t = 30
    assert b.allow() and b.state == "half_open"
    assert not b.allow()  # a second caller during the probe still fails fast
    b.record(True)
    assert b.state == "open" and b.opens == 2  # failed probe: another full cooldown
    clock.t = 60
    assert b.allow()
    b.record(False)
    assert b.state == "closed" and b.allow()


def test_a_cancelled_probe_frees_the_slot():
    b = Breaker(FAST_TRIP, Clock())
    b.state = "half_open"
    assert b.allow()
    b.release()
    assert b.allow()


def test_breakers_are_per_host():
    t = Script(then=503)
    clock = Clock()

    async def inner():
        async with httpx.AsyncClient(transport=httpx.MockTransport(t)) as client:
            up = Upstream(client, default=FAST_TRIP, clock=clock, sleep=clock.sleep)
            for _ in range(4):
                with pytest.raises(UpstreamError):
                    await up.get_json(URL)
            with pytest.raises(UpstreamError) as other:
                await up.get_json("https://nominatim.openstreetmap.org/search")
            return up, other.value

    up, other = asyncio.run(inner())
    assert not isinstance(other, CircuitOpen)  # weather.gov's breaker is open; Nominatim's is not
    assert up.snapshot()["api.weather.gov"]["breaker"] == "open"


# --- logs ---------------------------------------------------------------------------------------------


def test_every_attempt_logs_one_json_line_with_the_request_id_and_no_query():
    # Our own handler, because setup() stops the app's loggers propagating to pytest's capture.
    lines: list[dict] = []
    handler = logging.Handler()
    handler.emit = lambda r: lines.append(json.loads(applog.JsonFormatter().format(r)))
    logger = logging.getLogger("weather.upstream")
    logger.addHandler(handler)
    level = logger.level
    logger.setLevel(logging.INFO)
    token = applog.request_id.set("abc123")
    try:
        call(Script(503), url="https://nominatim.openstreetmap.org/search", params={"q": "Boise, ID"})
    finally:
        applog.request_id.reset(token)
        logger.removeHandler(handler)
        logger.setLevel(level)
    assert [(x["outcome"], x["attempt"]) for x in lines] == [("retry", 1), ("ok", 2)]
    assert all(x["request_id"] == "abc123" and x["path"] == "/search" for x in lines)
    assert "Boise" not in json.dumps(lines)  # the user's search never reaches the logs


# --- through the API ------------------------------------------------------------------------------


@pytest.fixture
def api(upstream):
    with TestClient(app) as c:
        app.state.service = WeatherService(
            httpx.AsyncClient(transport=httpx.MockTransport(upstream)), TTLCache(), nominatim_interval=0
        )
        yield c


def test_a_transient_weather_gov_failure_never_reaches_the_user(api, upstream):
    upstream.flaky["hourly"] = [503, 502]
    r = api.get("/v1/weather", params={"q": "Boise, ID"})
    assert r.status_code == 200 and upstream.calls.count("hourly") == 3


def test_request_id_is_echoed_or_minted(api):
    r = api.get("/v1/health", headers={"X-Request-ID": "trace-42"})
    assert r.headers["X-Request-ID"] == "trace-42"
    r = api.get("/v1/health", headers={"X-Request-ID": "bad id\nwith newline"})
    assert len(r.headers["X-Request-ID"]) == 32  # unsafe input replaced, never echoed into logs


def test_open_breaker_is_a_503_with_retry_after(api, upstream):
    svc = app.state.service
    svc.up.policies["api.weather.gov"] = Policy(
        attempts=1, window=4, min_calls=4, cooldown=30, backoff_base=0
    )
    upstream.overrides["points"] = (503, {})
    for i in range(5):
        r = api.get("/v1/weather", params={"q": f"place {i}"})
    assert r.status_code == 503 and int(r.headers["Retry-After"]) in range(1, 31)
    assert upstream.calls.count("points") == 4


def test_deep_health_reports_dependencies_and_caches_its_probe(api, upstream):
    r = api.get("/v1/health/deep")
    body = r.json()
    assert r.status_code == 200 and body["ok"] and body["probe"]["ok"]
    assert body["upstreams"]["api.weather.gov"]["breaker"] == "closed"
    assert body["degraded"] is True  # no model in this service, so forecasts serve without our line
    api.get("/v1/health/deep")
    assert upstream.calls.count("probe") == 1  # the second check came from the 30-second cache


def test_deep_health_is_503_when_weather_gov_is_down(api, upstream):
    upstream.overrides["probe"] = (503, {})
    r = api.get("/v1/health/deep")
    assert r.status_code == 503 and not r.json()["ok"] and "503" in r.json()["probe"]["error"]


# --- /v1/scores -----------------------------------------------------------------------------------


def test_scores_read_the_published_board_and_cache_it(api, tmp_path):
    from weather_api.scores import Scores

    clock = Clock()
    (tmp_path / "scoreboard.json").write_text(json.dumps({"pairs": 3, "status": "collecting"}))
    app.state.scores = Scores(str(tmp_path), clock=clock)
    r = api.get("/v1/scores")
    assert r.status_code == 200 and r.json()["pairs"] == 3 and "max-age=300" in r.headers["Cache-Control"]
    (tmp_path / "scoreboard.json").write_text(json.dumps({"pairs": 9}))
    assert api.get("/v1/scores").json()["pairs"] == 3  # cached
    clock.t = 301
    assert api.get("/v1/scores").json()["pairs"] == 9


def test_scores_404_when_unconfigured_or_unpublished(api, tmp_path):
    from weather_api.scores import Scores

    app.state.scores = Scores("")
    assert api.get("/v1/scores").status_code == 404
    app.state.scores = Scores(str(tmp_path))
    assert "not published" in api.get("/v1/scores").json()["detail"]


def test_scores_from_s3(api, monkeypatch):
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    from weather_api.scores import Scores

    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "test")  # moto's fake credentials; never real ones
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="lake")
        s3.put_object(Bucket="lake", Key="lake/scoreboard.json", Body=b'{"pairs": 5}')
        app.state.scores = Scores("s3://lake/lake", client=s3)
        assert api.get("/v1/scores").json() == {"pairs": 5}
        app.state.scores = Scores("s3://missing-bucket/lake", client=s3)
        assert api.get("/v1/scores").status_code == 503
