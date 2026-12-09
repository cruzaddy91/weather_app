# Weather dashboard rebuild, plan

Rebuild of the DATA 360 (spring 2025) Streamlit final project to the workspace Gold standard, styled
and structured like `projects/focus-dashboard`. The course build is kept runnable in `legacy/` and
tagged, so the portfolio can show the same product about 19 months apart.

## Decisions

| Area | Decision | Why |
| :-- | :-- | :-- |
| Front end | Next.js and TypeScript static export, Focus Dashboard tokens and panel layout | Same look, gates, and deploy path as Focus Dashboard |
| API | Python, FastAPI; local `uvicorn`, AWS Lambda through Mangum | APIs are always Python (industry standard); one codebase runs in both places |
| Weather data | api.weather.gov JSON (points, hourly forecast, latest station observation) | The course build scraped HTML pages, which broke when the markup changed |
| Geocoding | OpenStreetMap Nominatim, throttled to one request per second, cached 30 days | The US Census geocoder was the first pick but only matches street addresses; it returned nothing for "Boise, ID" (ERROR_LOG E3) |
| Hosting | CloudFront plus private S3 for the site, API Gateway plus Lambda for the API | Matches Focus Dashboard and Yellowstone |
| Before | `v0.1.0-course` (as presented) and `v0.1.1` (same app, dependency and wind fixes) | Honest before state, still runnable |

## Architecture

```mermaid
flowchart LR
  UI[Next.js site on CloudFront]:::edge -->|GET /v1/weather?q=| API[FastAPI on Lambda]:::api
  API --> GEO[Nominatim geocoder]:::ext
  API --> PTS[weather.gov points]:::ext
  PTS --> HR[hourly forecast]:::ext
  PTS --> OBS[latest observation]:::ext
  API --> C[(Cache: geocode 30 d, forecast 15 min)]:::data
  API --> M[Model: NWS forecast vs own baseline]:::api
  classDef edge fill:#17242a,stroke:#98c1cf,color:#ece9df
  classDef api fill:#2a2718,stroke:#e0b155,color:#ece9df
  classDef ext fill:#1e2a3a,stroke:#60a5fa,color:#ece9df
  classDef data fill:#152a1d,stroke:#5fd98d,color:#ece9df
```

## Algorithm and performance

- Geocode and the weather.gov points lookup change rarely, so they cache for 30 days. Forecasts cache for 15 minutes.
- Hourly forecast and latest observation are fetched in parallel (`httpx.AsyncClient`, `asyncio.gather`) after one points lookup.
- Units are normalized once in the API (SI in, imperial and metric out), never in the UI.
- One response shape for the UI, validated by Pydantic models, so a weather.gov change fails a test instead of the page.

## Model selection

Done in S4. Gradient boosting on the last 7 days of station observations won, at 3.43 °F mean
absolute error (MAE) over 1 to 24 hours against 4.01 °F for the best baseline, and 3.70 °F on four
stations it never trained on. The decision, the options, and the consequences are in
[ADR 0001](decisions/0001-forecast-model.md); the full scoring is in
[model/reports/SELECTION.md](../model/reports/SELECTION.md).

The NWS forecast is the reference on the page. weather.gov keeps no archive of past forecasts, so
its error is collected from S5 onward rather than scored historically.

## Sprints

Each step is one deliverable, one check that proves it, and one local commit. Never start the next step on a red check.

| Sprint | Deliverable | Check |
| :-- | :-- | :-- |
| S0 | Course build tagged, moved to `legacy/`, before screenshot, this plan | `legacy/` runs with Streamlit |
| S1 | Gold repo shell: README from template, Makefile with `verify`, `.python-version`, `.nvmrc`, logs | `make help` |
| S2 | FastAPI service: geocode, points, hourly, observation, caching, Pydantic models | pytest with recorded responses, no network |
| S3 | Next.js front end in Focus Dashboard style, mock data mode | Playwright, Chromium and WebKit, phone and desktop |
| S4 | Model: baselines, candidate, time-split scoring, decision note | pytest plus the scoring report |
| S5a | Serve the model: 8 days of observations, same feature code as training, model line on the chart | parity test (weather.gov vs IEM), 30 API tests, browser gate |
| S5b | Ingestion pipeline (ETL), local first: scheduled extract, transform, load, and NWS scoring | idempotent rerun test, scoreboard numbers |
| S5c | Connections layer: one upstream client, retries with backoff and jitter, circuit breaker, structured logs, deep health | fault-injection tests |
| S5d | Performance: vectorized features, bounded parallel fetch, measured before and after | benchmark report |
| S6a | Cloud-ready locally: lake on a folder or S3, Lambda handlers, one arm64 container image, `/v1/scores` | S3 lake tests (moto), image smoke under the Lambda emulator |
| S6b | AWS and security: CloudFormation for ECR, KMS, S3 lake, Lambda, API Gateway, EventBridge Scheduler, CloudFront; least-privilege IAM; deploy runbook | cfn-lint, Addy deploys |
| S6c | Live on AWS: scheduled pipeline, scores in the UI | live smoke test in both engines |
| S7 | Gold controls: CI, Dependabot, secret scan, CodeQL, branch protection, `v1.0.0` release | green CI on `main` |
| S8 | Portfolio before and after page: the 2025 build next to the rebuild, with measured numbers | site smoke tests |

## Engineering depth (the point of the before and after)

The new look is the visible part. The case the portfolio page makes is that the system underneath
changed, and every claim carries a number measured the same way before and after.

| Area | 2025 course build | Rebuild deliverable | Proof |
| :-- | :-- | :-- | :-- |
| Data acquisition | Scrapes HTML on every page view, no cache | JSON API, layered TTL cache, conditional requests, routine-report selection | upstream calls per view, cold and warm latency |
| Pipeline (ETL) | None | Scheduled extract of forecasts and observations, transform with the parity-tested code, load as partitioned Parquet; idempotent and checkpointed | rerun produces identical output; row counts reconcile |
| Parallelism | Sequential requests | asyncio with a semaphore per upstream host; process pool for CPU-bound feature builds | wall time at 1, 4, 16 workers |
| Scheduling | None | EventBridge Scheduler for the pipeline; inside a run, a priority queue ordered by staleness, a token bucket per host (the weather.gov and Nominatim limits), backpressure | queue and rate-limit tests with a fake clock |
| Algorithms | Row loops | Vectorized NumPy: rolling means from cumulative sums (O(1) per window), sliding-window lags, streaming MAE for the scoreboard | benchmark before and after on the same data |
| Connections | Inline `requests.get` calls | One typed client per upstream: timeouts, retries with backoff and jitter, circuit breaker, request IDs, structured JSON logs, `/v1/health/deep` | fault injection: timeouts, 5xx, malformed bodies |
| Transfer security | Plain fetches, no headers policy | TLS only, private S3 with origin access control, encryption at rest, least-privilege IAM per function, CSP and security headers, input validation, artifact checksums | template lint plus a header scan of the live site |
| Testing | None | unit, contract, parity, fault-injection, and browser tests in CI | CI history |

The look stays on the Focus Dashboard and Yellowstone tokens (the same palette and panels).

## Before and after

| | 2025 course build | Rebuild |
| :-- | :-- | :-- |
| Data | scraped weather.gov HTML | weather.gov JSON API |
| Shape | one 1,355-line Streamlit file | FastAPI service plus Next.js site |
| Tests | none | unit, contract, and browser tests in CI |
| Hosting | Streamlit Community Cloud | AWS, declared in CloudFormation |
