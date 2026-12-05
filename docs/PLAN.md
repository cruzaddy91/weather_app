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

The NWS forecast is the reference. A small model of our own is fit and scored against it, and the
page shows both with their error.

| Candidate | Role |
| :-- | :-- |
| Persistence (the next hour equals now) | floor every model must beat |
| Climatology from recent observations | second baseline |
| Gradient-boosted regressor on recent observations | candidate, kept only if it beats both baselines |
| NWS hourly forecast | reference |

Scoring is mean absolute error on a time-split holdout (train on earlier hours, test on later ones,
never shuffled). The chosen model and its score are recorded in `docs/decisions/`.

## Sprints

Each step is one deliverable, one check that proves it, and one local commit. Never start the next step on a red check.

| Sprint | Deliverable | Check |
| :-- | :-- | :-- |
| S0 | Course build tagged, moved to `legacy/`, before screenshot, this plan | `legacy/` runs with Streamlit |
| S1 | Gold repo shell: README from template, Makefile with `verify`, `.python-version`, `.nvmrc`, logs | `make help` |
| S2 | FastAPI service: geocode, points, hourly, observation, caching, Pydantic models | pytest with recorded responses, no network |
| S3 | Next.js front end in Focus Dashboard style, mock data mode | Playwright, Chromium and WebKit, phone and desktop |
| S4 | Model: baselines, candidate, time-split scoring, decision note | pytest plus the scoring report |
| S5 | AWS: CloudFormation for S3, CloudFront, API Gateway, Lambda | live smoke test in both engines |
| S6 | Gold controls: CI, Dependabot, secret scan, CodeQL, branch protection, `v1.0.0` release | green CI on `main` |
| S7 | Portfolio before and after page: the 2025 build next to the rebuild | site smoke tests |

## Before and after

| | 2025 course build | Rebuild |
| :-- | :-- | :-- |
| Data | scraped weather.gov HTML | weather.gov JSON API |
| Shape | one 1,355-line Streamlit file | FastAPI service plus Next.js site |
| Tests | none | unit, contract, and browser tests in CI |
| Hosting | Streamlit Community Cloud | AWS, declared in CloudFormation |
