"""One client for every upstream call, shared by the API and the pipeline.

Each call goes through four layers, outermost first:

    circuit breaker   per host. Fails fast while the host is known to be down
    retry loop        up to 3 attempts on a timeout, connection error, 429, or 5xx, with full-jitter
                      exponential backoff, and Retry-After honored
    token bucket      per host, before every attempt, so retries also respect the rate limit
    httpx             one pooled connection per host, explicit connect and read timeouts

Every attempt writes one JSON log line (host, path, status, attempt, ms, outcome) tagged with the
request ID. The path is logged without its query string, because a geocoding query is the user's
location. `snapshot()` gives per-host counters, latency percentiles, and the breaker state for
/v1/health/deep and the pipeline's run report.

Policy, briefly. A 404 is an answer, not a failure: it is never retried and never counts against
the breaker. Other 4xx are our bug, also not retried. Only server-side trouble is retried and
counted. Retries are safe because every call here is a GET.
"""

import asyncio
import logging
import random
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

USER_AGENT = "weather-dashboard/1.0"  # generic client name; never personal contact details
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
TIMEOUT = httpx.Timeout(10.0, connect=3.0)

log = logging.getLogger("weather.upstream")


class UpstreamError(Exception):
    def __init__(self, host: str, reason: str, status: int | None = None):
        super().__init__(f"{host}: {reason}")
        self.host, self.reason, self.status = host, reason, status


class CircuitOpen(UpstreamError):
    def __init__(self, host: str, retry_after: float):
        super().__init__(host, "circuit open")
        self.retry_after = retry_after


@dataclass(frozen=True)
class Policy:
    rate: float = 5.0  # tokens per second
    burst: int = 10
    attempts: int = 3  # first try plus two retries
    backoff_base: float = 0.25  # seconds; attempt n waits up to base * 2**(n-1)
    backoff_cap: float = 4.0  # longest single wait; a longer Retry-After means give up
    window: int = 20  # breaker: the last N calls
    min_calls: int = 10  # breaker: no verdict on fewer calls than this
    failure_rate: float = 0.5  # breaker: open at this share of failures in the window
    cooldown: float = 30.0  # breaker: seconds open before one probe is let through


DEFAULT = Policy()


class TokenBucket:
    """Tokens refill at `rate` per second up to `burst`; each request takes one or waits."""

    def __init__(self, rate: float, burst: int, clock=time.monotonic, sleep=asyncio.sleep):
        self.rate, self.burst = rate, burst
        self.tokens = float(burst)
        self.clock, self.sleep = clock, sleep
        self.last = clock()
        self.lock = asyncio.Lock()  # FIFO: waiters are served in arrival order, so none starves
        self.waited = 0.0  # total seconds spent waiting

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
        self.last = now

    async def acquire(self) -> None:
        async with self.lock:
            self._refill()
            if self.tokens < 1:
                wait = (1 - self.tokens) / self.rate
                self.waited += wait
                await self.sleep(wait)
                self._refill()
            self.tokens -= 1


class Breaker:
    """Count-based sliding-window circuit breaker.

    closed     calls flow; each outcome goes into a window of the last `window` calls. Once the
               window holds `min_calls` and the failure share reaches `failure_rate`, open.
    open       calls fail at once with CircuitOpen, costing the upstream nothing. After
               `cooldown` seconds the next caller becomes the probe.
    half_open  exactly one probe call is in flight; the rest still fail fast. Probe success
               closes the breaker with a clean window; probe failure opens it for another cooldown.

    A failure share over a window, not a run of consecutive failures, so one bad station among
    many healthy ones does not cut off the whole host.
    """

    def __init__(self, policy: Policy, clock=time.monotonic):
        self.p, self.clock = policy, clock
        self.state = "closed"
        self.outcomes: deque[bool] = deque(maxlen=policy.window)  # True means failed
        self.opened_at = 0.0
        self.opens = 0
        self.probing = False

    def retry_after(self) -> float:
        return max(0.0, self.p.cooldown - (self.clock() - self.opened_at))

    def allow(self) -> bool:
        if self.state == "open":
            if self.retry_after() > 0:
                return False
            self.state, self.probing = "half_open", False
        if self.state == "half_open":
            if self.probing:
                return False
            self.probing = True
        return True

    def record(self, failed: bool) -> None:
        if self.state == "half_open":
            self.probing = False
            if failed:
                self._open()
            else:
                self.state = "closed"
                self.outcomes.clear()
            return
        if self.state == "open":
            return  # a call that started before the breaker opened; its verdict is already in
        self.outcomes.append(failed)
        if (
            len(self.outcomes) >= self.p.min_calls
            and sum(self.outcomes) / len(self.outcomes) >= self.p.failure_rate
        ):
            self._open()

    def release(self) -> None:
        """The call ended without a verdict (cancelled): free the probe slot without judging."""
        if self.state == "half_open":
            self.probing = False

    def _open(self) -> None:
        self.state, self.opened_at, self.probing = "open", self.clock(), False
        self.outcomes.clear()
        self.opens += 1


class Host:
    def __init__(self, policy: Policy, clock, sleep):
        self.policy = policy
        self.bucket = TokenBucket(policy.rate, policy.burst, clock, sleep)
        self.breaker = Breaker(policy, clock)
        self.requests = self.attempts = self.retries = self.failures = self.rejected = 0
        self.latency_ms: deque[float] = deque(maxlen=200)
        self.last_error: str | None = None

    def snapshot(self) -> dict:
        lat = sorted(self.latency_ms)

        def pct(q):
            return round(lat[min(len(lat) - 1, int(q * len(lat)))], 1) if lat else None

        return {
            "breaker": self.breaker.state,
            "breaker_opens": self.breaker.opens,
            "requests": self.requests,
            "attempts": self.attempts,
            "retries": self.retries,
            "failures": self.failures,
            "rejected_open": self.rejected,
            "rate_limit_wait_s": round(self.bucket.waited, 3),
            "p50_ms": pct(0.5),
            "p95_ms": pct(0.95),
            "last_error": self.last_error,
        }


class Upstream:
    def __init__(
        self,
        client: httpx.AsyncClient,
        policies: dict[str, Policy] | None = None,
        default: Policy | None = None,
        clock=time.monotonic,
        sleep=asyncio.sleep,
        rng=random.random,
    ):
        self.client = client
        self.policies = policies or {}
        self.default = default or DEFAULT
        self.clock, self.sleep, self.rng = clock, sleep, rng
        self.hosts: dict[str, Host] = {}

    def host(self, name: str) -> Host:
        if name not in self.hosts:
            self.hosts[name] = Host(self.policies.get(name, self.default), self.clock, self.sleep)
        return self.hosts[name]

    def snapshot(self) -> dict:
        return {name: h.snapshot() for name, h in sorted(self.hosts.items())}

    def backoff(self, p: Policy, attempt: int, response: httpx.Response | None) -> float | None:
        """Seconds to wait before the next attempt, or None to give up now."""
        jitter = self.rng() * min(p.backoff_cap, p.backoff_base * 2 ** (attempt - 1))  # full jitter
        ra = response.headers.get("Retry-After") if response is not None else None
        if ra and ra.strip().isdigit():
            if int(ra) > p.backoff_cap:
                return None  # asked to wait longer than we will; fail now and let the caller decide
            return max(float(ra), jitter)
        return jitter

    async def get_json(
        self,
        url: str,
        params: dict | None = None,
        *,
        accept: str = "application/geo+json",
        missing_ok: bool = False,
    ):
        u = urlparse(url)
        h = self.host(u.netloc)
        p = h.policy
        if not h.breaker.allow():
            h.rejected += 1
            wait = h.breaker.retry_after()
            self._log(logging.WARNING, u, outcome="circuit_open", retry_after_s=round(wait, 1))
            raise CircuitOpen(u.netloc, wait)
        h.requests += 1
        failed: bool | None = None
        response, reason = None, ""
        try:
            for attempt in range(1, p.attempts + 1):
                await h.bucket.acquire()
                h.attempts += 1
                t0 = time.perf_counter()
                try:
                    response = await self.client.get(
                        url,
                        params=params,
                        headers={"User-Agent": USER_AGENT, "Accept": accept},
                        timeout=TIMEOUT,
                    )
                    reason = f"HTTP {response.status_code}"
                    retryable = response.status_code in RETRY_STATUS
                except httpx.TransportError as e:  # timeouts, refused or reset connections
                    response, reason, retryable = None, type(e).__name__, True
                ms = (time.perf_counter() - t0) * 1000
                h.latency_ms.append(ms)
                status = response.status_code if response is not None else None
                wait = self.backoff(p, attempt, response) if retryable and attempt < p.attempts else None
                outcome = "ok" if not retryable else ("retry" if wait is not None else "failed")
                self._log(
                    logging.INFO if outcome == "ok" else logging.WARNING,
                    u,
                    status=status,
                    attempt=attempt,
                    ms=round(ms, 1),
                    outcome=outcome,
                    **({"error": reason} if retryable else {}),
                )
                if wait is None:
                    break
                h.retries += 1
                await self.sleep(wait)
            failed = retryable
        finally:
            if failed is None:
                h.breaker.release()
            else:
                h.breaker.record(failed)
        if failed:
            h.failures += 1
            h.last_error = reason
            raise UpstreamError(u.netloc, reason, response.status_code if response is not None else None)
        if response.status_code == 404 and missing_ok:
            return None
        if response.status_code >= 400:
            raise UpstreamError(u.netloc, reason, response.status_code)
        try:
            return response.json()
        except ValueError as e:
            raise UpstreamError(u.netloc, "response was not JSON", response.status_code) from e

    def _log(self, level: int, u, **fields) -> None:
        log.log(level, "upstream", extra={"fields": {"host": u.netloc, "path": u.path, **fields}})
