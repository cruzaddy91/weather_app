# ADR 0002: One shared upstream client with retries, a circuit breaker, and traced logs

- **Status:** Accepted
- **Date:** 2026-12-08
- **Evidence:** [api/tests/test_upstream.py](../../api/tests/test_upstream.py), 21 fault-injection tests

## Context

The API and the pipeline both call weather.gov, and the API also calls OpenStreetMap Nominatim
(the geocoder). Before this change each had its own HTTP code. The API had a hand-built lock for
Nominatim's one-request-per-second rule, and the pipeline had its own rate limiter. Neither retried,
and neither left a trace that tied the five to ten upstream calls behind one page load together.

Public weather.gov answers most calls in 100 to 400 ms, but it has short spells of 5xx errors and
timeouts. A user should not see an error for a blip, and a real outage should not be hammered by
retries.

## Decision

Every upstream call goes through `weather_api.upstream.Upstream`, used by both the API and the
pipeline. Per host it holds a token bucket, a circuit breaker, counters, and recent latencies.

```mermaid
flowchart LR
    caller["API request or pipeline station"] --> breaker{"Breaker allows?"}
    breaker -- "no (open)" --> fast["CircuitOpen, no network call"]
    breaker -- yes --> bucket["Token bucket: wait for a token"]
    bucket --> http["httpx GET, 3 s connect and 10 s read timeout"]
    http --> verdict{"Timeout, 429, or 5xx?"}
    verdict -- no --> done["Return JSON, record success"]
    verdict -- "yes, attempts left" --> backoff["Sleep: full jitter or Retry-After"]
    backoff --> bucket
    verdict -- "yes, last attempt" --> fail["UpstreamError, record failure"]
```

- **Retry only what can recover.** Timeouts, connection errors, 429, and 5xx are retried, three
  attempts in all. A 404 is an answer ("no observation"), and other 4xx errors are our bug, so
  neither is retried. Every call is a GET, so a retry cannot double an effect.
- **Full-jitter backoff.** Attempt n waits a random time between 0 and `min(4 s, 0.25 s * 2^(n-1))`.
  Random spread keeps many clients that failed together from retrying together. A `Retry-After`
  header is honored, and one longer than 4 seconds means fail now rather than hold a user's request.
- **Retries pass through the token bucket**, so they never break the rate limit.
- **Circuit breaker on a failure share, not a failure streak.** The breaker watches each host's last
  20 calls, and once it has at least 10, it opens when half failed. While open, calls fail at once
  (the API answers 503 with `Retry-After`). After 30 seconds one probe call is allowed: success
  closes the breaker, failure opens it again. A share was chosen over "5 failures in a row" because
  the pipeline calls one host for 12 stations. One station's broken endpoint should not cut off the
  other 11.

```mermaid
stateDiagram-v2
    [*] --> closed
    closed --> open: half of the last 20 calls failed (at least 10 calls)
    open --> half_open: 30 s cooldown passed
    half_open --> closed: probe succeeded
    half_open --> open: probe failed
```

- **One JSON log line per attempt**, carrying host, path, status, attempt, latency, and outcome,
  plus the request ID. The API takes the caller's `X-Request-ID` header (if it is a short safe token),
  or creates one, and returns it on every response. The pipeline uses `run-<hour>-<station>`. The
  ID lives in a context variable, which asyncio copies into every parallel task, and it is stamped
  on each log record when the record is created.
- **Privacy.** Paths are logged without query strings, because a geocoding query is the user's
  location. A test asserts the search text never reaches a log line.
- **`GET /v1/health/deep`** reports each host's breaker state, retries, and p50 and p95 latency,
  whether the model loaded, and a live probe of weather.gov. It returns 503 when weather.gov cannot
  be reached. The probe is cached for 30 seconds, so the public endpoint cannot be used to flood
  weather.gov.

## Options considered

| Option | Why not |
| :-- | :-- |
| A retry library (tenacity, httpx-retries) | Adds a dependency for about 40 lines, and none of them include a breaker or the per-host counters the health endpoint needs |
| Retries without a breaker | During an outage every request costs three attempts and the backoff wait, both for the user and for weather.gov |
| Consecutive-failure breaker | One station's broken endpoint would open the breaker for all 12 stations in a pipeline run |
| An outbound proxy or service mesh | Right for many services; for one API and one batch job it is more infrastructure than code |

## Consequences

- A blip on weather.gov is invisible to users, and the logs show it as a `retry` line.
- During an outage, users get a quick 503 instead of waiting through timeouts.
- Debugging starts from one ID. The [debugging runbook](../DEBUGGING.md) lists the steps.
- Retries can make a slow response slower, by up to about 0.75 seconds of backoff, before it fails.
  The 10-second read timeout still bounds each attempt.
- Breaker state is per process. On Lambda (S6) each warm instance learns on its own. That is
  acceptable at this traffic, and the structured logs make every instance's view visible.
