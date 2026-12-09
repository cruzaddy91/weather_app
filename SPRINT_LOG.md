# Weather dashboard: Sprint Log

Append-only record of what each sprint did, how it was verified, and how to undo it.
Rollback for every sprint is stated before the sprint starts. Errors live in
[ERROR_LOG.md](ERROR_LOG.md); the retrospective is in [DEBRIEF_LOG.md](DEBRIEF_LOG.md).

AWS and GitHub commands are run by Addy and read back from the TFR folder; local build and test
commands are run by Claude.

```mermaid
flowchart LR
  classDef done fill:#152a1d,stroke:#5fd98d,color:#ece9df
  classDef next fill:#2a2718,stroke:#e0b155,color:#ece9df

  s0[S0<br/>Before preserved]:::done --> s1[S1<br/>Gold repo shell]:::done
  s1 --> s2[S2<br/>FastAPI service]:::done
  s2 --> s3[S3<br/>Next.js front end]:::done
  s3 --> s4[S4<br/>Model selection]:::done
  s4 --> s5a[S5a<br/>Serve the model]:::done
  s5a --> s5b[S5b<br/>Ingestion pipeline]:::next
  s5b --> s5c[S5c<br/>Connections layer]
  s5c --> s5d[S5d<br/>Performance]
  s5d --> s6[S6<br/>AWS and security]
  s6 --> s7[S7<br/>Gold controls]
  s7 --> s8[S8<br/>Before and after page]
```

## S0: Before preserved (2026-12-05)

- **Did.** Fixed the two bugs that stopped the course build running (ERROR_LOG E1, E2). Tagged
  `v0.1.0-course` (as presented) and `v0.1.1` (with the fixes). Moved the app to `legacy/`, saved
  the before screenshot, wrote `docs/PLAN.md`.
- **Verified.** Streamlit's test harness ran `legacy/weather_app.py` for Salt Lake City, Boise, and
  Seattle with no error boxes or exceptions; a browser render in Chromium and WebKit showed the
  forecast table and the real wind speed.
- **Rollback.** `git reset --hard v0.1.1`.

## S1: Gold repo shell (2026-12-05)

- **Did.** README from the workspace template, portable Makefile (`venv`, `legacy`,
  `legacy-check`, `verify`), `.python-version` 3.12.11, `.nvmrc` 22, a stack-matched
  `.gitignore`, and these three logs.
- **Verified.** `make help` and `make verify`.
- **Rollback.** `git revert` the S1 commit; nothing outside the repo changed.

## S2: FastAPI service (2026-12-05)

- **Did.** `api/weather_api`: Nominatim geocoding, weather.gov points, stations, hourly forecast,
  and latest observation; Pydantic response models; unit normalization in one place; a TTL cache
  (30 days for location lookups, 15 minutes for weather); hourly and observation fetched in
  parallel; 404 for unknown or uncovered places, 502 for upstream failures; CORS limited to
  configured origins; Mangum handler for Lambda. `tools/record_fixtures.py` records real responses.
- **Verified.** 21 offline tests on recorded responses prove the call counts (5 cold, 0 warm, 2
  after the 15-minute expiry), the parallel fetch (two calls in flight), unit conversions, and every
  error path. Ruff lint and format clean. Live: Boise, Seattle, Missoula, and ZIP 83702 returned
  real data in 0.8 to 1.8 s cold, and a repeat request in 1.5 ms from cache.
- **Rollback.** `git revert` the S2 commit; `api/` and `tools/` are new and nothing else depends
  on them yet.

## S3: Next.js front end (2026-12-05)

- **Did.** `web/`: Next.js static export with the Focus Dashboard tokens, panels, and CSP hashing,
  made responsive (one column on a phone, two from 900 px) and following the system light or dark
  setting. Search with the query kept in the URL, a °F and °C switch that persists, current
  conditions, the next 12 hours, a 48-hour temperature line and precipitation bar chart on one
  shared time axis with a crosshair readout (mouse, touch, and arrow keys), and the full table view.
  Mock mode reads `web/src/lib/mock.json`, exported from the API itself (`make mock`); a contract
  test fails if it drifts. The API gained `feels_like_c` and `dewpoint_c` so the UI never converts.
- **Verified.** ESLint, TypeScript, 12 Vitest tests, 22 API tests. Browser gate in Chromium and
  WebKit, phone and desktop, dark and light (8 cases): render, no sideways scroll, chart hover and
  tap, keyboard readout, unit switch surviving a reload, search updating the URL, rain bars, the
  not-found message, and the table, with zero page errors and zero CSP violations. Chart colors pass
  the palette validator on both theme surfaces. Live: the production build against the local API
  loaded Boise, Seattle, and ZIP 83702 with real data in both engines.
- **Rollback.** `git revert` the S3 commit; `web/` is new, and the two added API fields are
  additive.

## S4: Model selection (2026-12-08)

- **Did.** `model/`: IEM archive loader for 12 airports (2016 to 2026), lookahead-free features
  limited to what weather.gov serves for any station, four baselines, ridge and gradient-boosting
  candidates, a time split with a 24-hour embargo (train before 2023, choose on 2023, test 2024
  onward once), four stations held out entirely, and a paired bootstrap over station-days. Wrote
  the generated report and [ADR 0001](docs/decisions/0001-forecast-model.md).
- **Verified.** 7 offline tests, including one that rewrites every observation after the origin and
  proves no feature moves. Result: gradient boosting 3.43 °F MAE against 4.01 °F for the best
  baseline (bootstrap gain 0.56 to 0.60 °F), and 3.70 °F against 4.23 °F on unseen stations.
- **Rollback.** `git revert` the S4 commit; `model/` is new and nothing serves it yet.

## S5a: Serve the model (2026-12-08)

- **Did.** The API fetches the station's last 8 days of observations in four parallel 48-hour
  windows (weather.gov caps a response at 500), keeps the routine hourly report like the training
  archive, fills hours weather.gov dropped from the nearest reading within 10 minutes, and runs the
  S4 model through the same feature function training used. The response gains `model`; it is
  fail-soft, so a history failure drops only the model. The chart shows our model as a dashed line
  beside the NWS forecast, with a legend, tooltip row, and table column. The 2 MB model file is now
  committed, pinned with the libraries that load it. All fixtures were re-recorded together, and
  tests now read expected values from the recording instead of hard-coding them.
- **Verified.** Parity test: on routine hours weather.gov and IEM agree within 0.2 °F, 0.6 mph, and
  0.005 inHg, and the model inputs match. 30 API tests, 7 model tests, 12 Vitest tests, and the
  browser gate in all 8 cases.
- **Rollback.** `git revert` the S5a commit; `model` is an optional field, so older clients ignore it.

## S5b: Ingestion pipeline (2026-12-08)

- **Did.** `pipeline/`: one ETL run per hour for 12 stations. Scheduling borrows from operating
  systems. A token bucket per upstream host paces requests (burst 10, then 5 per second). A
  priority queue runs the stalest station first. A bounded async worker pool with a bounded queue
  provides backpressure. One station's failure is isolated and keeps its old checkpoint. The load
  side is a partitioned Parquet lake (`obs/station=/date=`, `forecasts/station=/issued=`). Every
  write is a temp file plus an atomic rename. Observations upsert on the hour, so a rerun is
  idempotent. `state.json` holds checkpoints and cached station metadata, and each run writes a
  report to `runs/`. Extraction is incremental: a warm run reads only observations since the
  checkpoint (with a 2-hour overlap for late reports), and the model's 8 days of input come from
  the lake. A scoreboard compares the NWS forecast and our model on the same hours only, by lead
  and station.
- **Verified.** 9 offline tests cover token bucket timing, staleness order, the pool bound,
  failure isolation, a cold backfill, a warm run with 2 calls per station, a byte-identical rerun,
  checkpoint retention after a 503, and the paired scoreboard. Live run on 12 stations: cold took
  84 calls in 15.4 s (12.5 s of it rate-limit wait), and the warm rerun took 24 calls in 3.3 s.
  The lake is 872 KB. The scoreboard reads "collecting" until forecast hours come due.
- **Rollback.** `git revert` the S5b commit; `pipeline/` is new, and the API does not read the lake
  yet.

## S5c: Connections layer (2026-12-08)

- **Did.** One upstream client (`api/weather_api/upstream.py`) now serves the API and the pipeline,
  replacing the API's Nominatim lock and the pipeline's own client. Per host it has a token bucket,
  three attempts with full-jitter exponential backoff on timeouts, 429, and 5xx (`Retry-After`
  honored), and a circuit breaker on the failure share of the last 20 calls. Every attempt writes
  one JSON log line with the request ID. The ID comes from `X-Request-ID` or is created, is returned
  on every response, and follows parallel calls through a context variable. Query strings are
  never logged. `GET /v1/health/deep` reports breakers, retries, latency percentiles, the model, and
  a cached live probe. An open breaker answers 503 with `Retry-After`. Wrote
  [ADR 0002](docs/decisions/0002-connections-layer.md) and the
  [debugging runbook](docs/DEBUGGING.md).
- **Verified.** 21 fault-injection tests (backoff values, jitter bounds, connection errors,
  Retry-After, no retry on 4xx, breaker opening, fail-fast, half-open probe, per-host isolation,
  the log fields, request ID echo, 503 mapping, deep health) and 1 pipeline test for a retried
  failure. 51 API tests and 10 pipeline tests in all. Live: one request ID traced all 10 log lines
  of a Boise search, the search text appeared in no log line, deep health reported p50 395 ms, and
  a warm pipeline run made 24 calls with no retries. First scoreboard, 94 pairs over 7 hours: NWS
  1.94 °F MAE, our model 2.91 °F (still collecting).
- **Rollback.** `git revert` the S5c commit; the API contract is unchanged except the new endpoint
  and header.

## S5d: Performance, measured (2026-12-09)

- **Did.** Rewrote the feature function as numpy gathers by position. The 7-day same-hour mean is
  one O(n) pass with prefix sums (fold the series into rows of 24, cumulative sum per clock hour,
  subtract), and local time is read once per hour instead of once per row. Serving asks for the one
  origin it needs instead of building all of them and keeping one. S4's function is kept as the
  oracle in `model/tests/reference_features.py`. The scoreboard is now streaming: running sums
  per (source, station, lead), a watermark per station, and partition pruning by file name, so each
  run reads a constant 28 files per station. `score --rebuild` recomputes from scratch. `make bench`
  writes [docs/BENCHMARKS.md](docs/BENCHMARKS.md).
- **Verified.** New features equal S4's within 0.0001 °F on synthetic data with gaps, on all
  modes, on a non-hourly index, and on the 10-year Boise archive. The prefix-sum mean matches its
  definition to 1e-12. Streaming scores equal a full recompute over 72 simulated hours, including
  a station that stalled for 6 hours and caught up. Measured: training features 5.1x faster,
  serving 16x, the scoreboard 10x at 14 days of history and growing. The worker sweep shows the
  cold run pinned at the token-bucket floor (15.05 s against 14.8 s) at every worker count.
- **Rollback.** `git revert` the S5d commit; outputs are unchanged, so the model file stays valid.

## S6a: Cloud-ready, locally (2026-12-09)

- **Did.** The lake now sits on a store interface with two backends: a local folder (temp file
  plus atomic rename) and S3 (a PUT is atomic, reads after it are strongly consistent), chosen by
  the root (`s3://bucket/prefix` or a path). An observation partition that did not change is no
  longer rewritten. `weather_pipeline.job` holds the run-then-score job for the CLI and the Lambda
  handler. The API gained `GET /v1/scores`, which reads only `scoreboard.json` (5-minute cache).
  One arm64 container image ([deploy/Dockerfile](deploy/Dockerfile)) carries the API, the model,
  and the pipeline, with the AWS base image pinned by digest and `OMP_NUM_THREADS=1` (24-row
  predictions gain nothing from a thread pool). boto3 1.44.11 and moto 5.2.6 are pinned, both at
  least two weeks old.
- **Verified.** 4 S3 tests on moto: the same pipeline on S3 and on disk gives equal tables, state,
  and scores, and a rerun changes no S3 object. 3 scores tests, including S3 and an unreadable
  bucket (503). `make image-smoke` runs the built image under the Lambda runtime interface
  emulator. On the third run, the API answered with the model line (1.9 s cold), the request ID
  came through, deep health was green, and the pipeline completed a live 12-station run (84 calls,
  15.3 s). The first two runs found E18.
- **Rollback.** `git revert` the S6a commit; nothing is deployed yet.

## S6b: AWS and security, as code (2026-12-09)

- **Did.** Two CloudFormation stacks. [registry.yaml](deploy/aws/registry.yaml) holds ECR with
  immutable tags, scan on push, a 10-image lifecycle, and a pull policy for this account's
  `weather-app-*` functions only. [app.yaml](deploy/aws/app.yaml) holds a customer managed KMS key
  (rotated) for the lake and logs, and a versioned lake bucket with Bucket Keys and TLS-only
  access. It defines one role per function (the API reads one object; the pipeline reads and
  writes `lake/*`; KMS only through S3), both functions from one image pinned by digest, and the
  pipeline at reserved concurrency 1. It also defines a GET-only HTTP API throttled at 10 per
  second with query-free access logs, an hourly EventBridge schedule, and CloudFront serving the
  private site bucket through OAC, with `/v1/*` sent to the API. [deploy.sh](deploy/aws/deploy.sh)
  runs one step per call, and [docs/DEPLOY.md](docs/DEPLOY.md) explains each command, with its
  Azure counterpart, rollback, and teardown.
- **Verified.** cfn-lint 1.61.0 passes on both templates and is part of `make verify`. Review
  before deploy removed a lake policy statement that would have denied every pipeline write
  (E20), and added the ECR pull policy that a CloudFormation-created image function needs.
- **Rollback.** Nothing is deployed until Addy runs the steps; then `deploy.sh app` with an
  earlier digest, or delete the stacks as the runbook describes.

## S6c: Live on AWS (2026-12-09)

- **Shipped.** Both stacks deployed to us-east-1: the image by digest, the app stack, the static
  site, and a first pipeline run (12 of 12 stations, 24 upstream calls, 5.9 s). The hourly
  schedule runs from there. The page gained a Forecast accuracy panel: NWS against our model by
  hours ahead, mean absolute error in the chosen unit, and "Collecting" until 30 days are scored.
- **Verified.** `deploy.sh smoke` checks the endpoints with curl, then drives the live page in
  Chromium and WebKit on a phone and a desktop ([live.mjs](web/e2e/live.mjs)); all four pass with
  no page errors or CSP violations. The mock E2E gate covers the panel in all 8 cases.
- **Fixed on the way.** The first app stack failed on reserved concurrency against a new
  account's floor of 10 (E21); reservation is now off by default, and scheduled runs still cannot
  overlap. A rollback waiter that would never match was caught while running (E22). The first
  live page loaded no forecast while curl said all was well (E23).
- **Rollback.** `deploy.sh app` with an earlier digest, `deploy.sh site` from an earlier commit,
  or `ScheduleState=DISABLED` to pause the pipeline.

## S7: Gold controls (2026-12-09)

- **Shipped.** CI runs the `make verify` gates as parallel `python` and `web` jobs, with every
  action pinned to a commit SHA and a read-only token. CodeQL runs security-extended queries on
  Python, TypeScript, and the workflows, on every change and weekly. Dependabot groups weekly
  updates for pip, npm, Docker, and Actions with a 14-day cooldown. Secret scanning, push
  protection, private vulnerability reporting, and Dependabot alerts are on. A ruleset makes
  `main` take changes only through pull requests with all five checks green and linear history.
  [SECURITY.md](SECURITY.md) and [CHANGELOG.md](CHANGELOG.md) shipped with the
  [v1.0.0 release](https://github.com/cruzaddy91/weather_app/releases/tag/v1.0.0).
- **Verified.** Both CI jobs were rehearsed from a fresh clone before the push (Python in a Linux
  container), then passed on GitHub with CodeQL on the first run.
- **Fixed on the way.** The first push was declined for a personal commit email (E24). The 2025
  app now runs from `legacy/` at addycruz-weather-legacy.streamlit.app, where Nominatim refuses
  the shared cloud addresses (E25). The course notebook, which carries the instructor's prompt, is
  no longer tracked.
- **Rollback.** Delete the ruleset or the release in GitHub settings; the workflows are files.

## S8: Before and after, measured (2026-12-09)

- **Shipped.** [tools/before_after.py](tools/before_after.py) (`make before-after`) runs one view
  of the 2025 default location through both builds, live: the 2025 Streamlit script under its
  AppTest harness and `GET /v1/weather` on the FastAPI app, each instrumented at its HTTP client so
  calls, wire bytes, and parsed bytes are counted the same way, median of 3 runs. It writes
  [docs/BEFORE_AFTER.md](docs/BEFORE_AFTER.md) and the JSON the new `/before-after` page imports,
  so no number on the page is typed by hand.
- **Result.** First view 3,448 ms to 840 ms; next view 3,201 ms to 1 ms; upstream calls on
  every 2025 view 6, on a repeat rebuild view 0. The rebuild's first view makes more calls
  (9 against 6) and moves more bytes (86.6 KB against 24.1 KB on the wire) because it fetches
  8 days of observations for the model; the page says so beside the table.
- **Verified.** The E2E gate reaches the page from the footer link in all 8 cases (numbers match
  the JSON, both screenshots decode, no sideways scroll); on a phone, four-column tables become
  labeled cards. The live smoke test loads it in both engines on a phone and a desktop.
- **Rollback.** `deploy.sh site` from the previous commit.
