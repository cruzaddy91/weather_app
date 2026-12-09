# Debugging runbook

How to find out why a forecast failed, was slow, or is missing our model line. The design behind
these tools is in [ADR 0002](decisions/0002-connections-layer.md).

```mermaid
flowchart TD
    start["Something looks wrong"] --> health["GET /v1/health/deep"]
    health -- "503, probe failed" --> down["weather.gov unreachable: check the probe error, wait for the breaker"]
    health -- "200, degraded true" --> model["Model file missing: check MODEL_PATH"]
    health -- "200, ok" --> rid["Take X-Request-ID from the failing response"]
    rid --> logs["Filter the logs by that request ID"]
    logs --> line["Read the outcome of each upstream line"]
```

## 1. Check the dependencies

```bash
curl -s localhost:8000/v1/health/deep | python3 -m json.tool
```

| Field | Meaning |
| :-- | :-- |
| `ok` | weather.gov answered the probe; `false` comes with HTTP 503 |
| `degraded` | forecasts serve, but the model did not load, so there is no model line |
| `probe.cached` | the probe result is up to 30 seconds old |
| `upstreams.<host>.breaker` | `closed` is healthy; `open` fails fast; `half_open` is testing recovery |
| `upstreams.<host>.retries` | attempts repeated after a timeout, 429, or 5xx since the process started |
| `upstreams.<host>.p95_ms` | 95th percentile latency over the last 200 attempts |
| `upstreams.<host>.last_error` | the last failure that survived all retries |

## 2. Trace one request

Every response carries `X-Request-ID`. Send your own ID to make it easy to find. Locally the logs go
to stderr, so start the API with `make api-dev 2> api.log` to keep them.

```bash
curl -s -D - -o /dev/null -H 'X-Request-ID: trace-1' 'localhost:8000/v1/weather?q=Boise,%20ID'
grep '"trace-1"' api.log
```

Each upstream attempt is one JSON line.

```json
{"request_id": "trace-1", "host": "api.weather.gov", "path": "/gridpoints/BOI/133,86/forecast/hourly",
 "status": 503, "attempt": 1, "ms": 212.4, "outcome": "retry", "error": "HTTP 503"}
```

| `outcome` | Meaning |
| :-- | :-- |
| `ok` | answered; 404 counts here, because "no data" is an answer |
| `retry` | failed and will be tried again after a backoff |
| `failed` | failed on the last attempt, or `Retry-After` asked for more than 4 seconds |
| `circuit_open` | not sent; the host's breaker is open, and `retry_after_s` says for how long |

The last line of a request is the access line (`"logger": "weather.access"`) with the final status
and total time.

## 3. Trace a pipeline run

```bash
make pipeline-run                                   # summary on stdout
cd pipeline && PYTHONPATH=.:../api:../model ../.venv/bin/python -m weather_pipeline run --log-level INFO
```

Pipeline lines carry `run-<hour>-<station>` as the request ID, for example `run-20261209T01-BOI`.
Each run also writes `pipeline/lake/runs/<hour>.json`, with per-station results and errors, the
scheduler's start order, and the same per-host counters as the deep health check. A station that
failed keeps its checkpoint in `state.json` and runs first next time.

## Common cases

| Symptom | Likely cause | Where to look |
| :-- | :-- | :-- |
| 503 with `Retry-After` | breaker open after repeated weather.gov failures | `upstreams.api.weather.gov` in deep health |
| 502 | one call failed all three attempts | the `failed` log line for the request ID |
| No model line on the chart | history fetch failed (fail-soft) or model file missing | `degraded`, then `/observations` lines for the request ID |
| Slow first search, fast repeats | cold geocode and grid lookups, then the 30-day cache | `ms` on the Nominatim and `/points` lines |
| Pipeline run took long | rate-limit wait on a cold backfill | `rate_limit_wait_s` in the run report |
| Scoreboard looks wrong after a scoring change | the running sums in `score_state.json` predate the change | `python -m weather_pipeline score --rebuild` |
