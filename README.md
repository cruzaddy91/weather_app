# Weather Dashboard

<p align="center">
  <a href="https://github.com/cruzaddy91/weather_app/actions/workflows/ci.yml"><img src="https://github.com/cruzaddy91/weather_app/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" /></a>
  <a href="https://github.com/cruzaddy91/weather_app/actions/workflows/codeql.yml"><img src="https://github.com/cruzaddy91/weather_app/actions/workflows/codeql.yml/badge.svg?branch=main" alt="CodeQL" /></a>
  <a href="./docs/PLAN.md"><img src="https://img.shields.io/badge/status-v1.0.0-555555?style=flat-square" alt="Status" /></a>
  <a href="./docs/PLAN.md"><img src="https://img.shields.io/badge/target-gold-0369a1?style=flat-square" alt="Target tier" /></a>
</p>

<p align="center"><strong>Current conditions, hourly forecast, and a scored forecast model for any US location</strong> · public · <code>weather-app</code></p>

---

## Contents

| Section | Purpose |
| :-- | :-- |
| [Overview](#overview) | One-screen summary |
| [Workflow](#workflow) | Commands and the verify gate |
| [Deep dive](#deep-dive) | Before and after, logs |
| [Architecture](#architecture) | How data reaches the screen |
| [References](#references) | Plan and data sources |

---

## Overview

| Field | Value |
| :-- | :-- |
| **Audience** | Anyone checking the weather, plus portfolio reviewers |
| **Goal** | Rebuild the spring 2025 DATA 360 final project to the workspace Gold standard |
| **Owner** | Addy Cruz |

> [!IMPORTANT]
> The course build is kept unchanged in [`legacy/`](legacy/) and tagged `v0.1.0-course`, so the
> before and after can be compared honestly. `v0.1.1` is the same build with two fixes from
> 2026-12-05 (dependency pins and the wind speed row).

---

## Workflow

| Command | What it does |
| :-- | :-- |
| `make venv` | Create `.venv` from the pinned Python and install the course build and API requirements |
| `make legacy` | Run the 2025 course build at <http://localhost:8501> |
| `make legacy-check` | Run the course build headless and fail on any error (needs network) |
| `make api-dev` | FastAPI with reload at <http://localhost:8000>, interactive docs at `/docs` |
| `make test-py` | API tests, offline against recorded upstream responses |
| `make lint-py` | Ruff lint and format check |
| `make fixtures` | Re-record the upstream responses the tests replay (needs network) |
| `make model-data` | Download ten years of hourly observations for 12 stations (cached) |
| `make model-select` | Fit and score every baseline and candidate, write the selection report |
| `make web-install` | Install the front end's locked dependencies |
| `make dev` | Front end at <http://localhost:3000> on recorded mock data |
| `make dev-live` | API on port 8000 plus the front end on port 3000, real weather |
| `make mock` | Re-export the front end's mock data from the recorded API responses |
| `make e2e` | Browser tests in Chromium and WebKit, phone and desktop, dark and light |
| `make verify` | Every check that exists so far, the gate before any commit |

- [x] S0. Course build tagged and moved to `legacy/`, before screenshot, plan
- [x] S1. Gold repo shell (this README, Makefile, version pins, logs)
- [x] S2. FastAPI service on the weather.gov JSON API, with caching
- [x] S3. Next.js front end in the Focus Dashboard style
- [x] S4. Forecast model selection and scoring ([ADR 0001](docs/decisions/0001-forecast-model.md))
- [x] S5a. Serve the model beside the NWS forecast
- [x] S5b. Ingestion pipeline (ETL) with scheduling and NWS scoring
- [x] S5c. Connections layer: retries, circuit breaker, structured logs, deep health ([ADR 0002](docs/decisions/0002-connections-layer.md))
- [x] S5d. Performance: vectorized features and bounded parallel fetch, benchmarked ([benchmarks](docs/BENCHMARKS.md))
- [x] S6a. Cloud-ready locally: S3 lake, Lambda handlers, container image, `/v1/scores`
- [x] S6b. AWS and security: CloudFormation, KMS, least-privilege IAM, deploy runbook ([DEPLOY.md](docs/DEPLOY.md))
- [x] S6c. Live on AWS with the scheduled pipeline and an accuracy panel, smoke tested in both engines
- [x] S7. Gold controls: CI, CodeQL, Dependabot, secret scanning, protected `main`, [v1.0.0](https://github.com/cruzaddy91/weather_app/releases/tag/v1.0.0)
- [x] S8. Before and after page, every number measured on both builds ([live](https://daoh38hb1t8eu.cloudfront.net/before-after), [numbers](docs/BEFORE_AFTER.md))

---

## Deep dive

<details>
<summary><strong>Expand: before and after</strong></summary>

| | 2025 course build | Rebuild |
| :-- | :-- | :-- |
| Data | scraped weather.gov HTML | weather.gov JSON API |
| Shape | one 1,355-line Streamlit file | FastAPI service plus Next.js site |
| Tests | none | unit, contract, and browser tests in CI |
| Hosting | Streamlit Community Cloud | AWS, declared in CloudFormation |

The 2025 screen is saved at [docs/before/dashboard-2025.png](docs/before/dashboard-2025.png).

</details>

Sprint history is in [SPRINT_LOG.md](SPRINT_LOG.md), every error in [ERROR_LOG.md](ERROR_LOG.md),
and retrospectives in [DEBRIEF_LOG.md](DEBRIEF_LOG.md).

---

## Architecture

```mermaid
flowchart LR
  UI[Next.js site on CloudFront]:::edge -->|GET /v1/weather| API[FastAPI on Lambda]:::api
  API --> GEO[Nominatim geocoder]:::ext
  API --> NWS[weather.gov points, hourly, observation]:::ext
  API --> C[(Cache)]:::data
  API --> M[Forecast model]:::api
  classDef edge fill:#17242a,stroke:#98c1cf,color:#ece9df
  classDef api fill:#2a2718,stroke:#e0b155,color:#ece9df
  classDef ext fill:#1e2a3a,stroke:#60a5fa,color:#ece9df
  classDef data fill:#152a1d,stroke:#5fd98d,color:#ece9df
```

---

## References

- [Rebuild plan](docs/PLAN.md)
- [Debugging runbook](docs/DEBUGGING.md)
- [Benchmarks](docs/BENCHMARKS.md)
- [Before and after, measured](docs/BEFORE_AFTER.md)
- [Deploying to AWS](docs/DEPLOY.md)
- [weather.gov API](https://www.weather.gov/documentation/services-web-api)
- [OpenStreetMap Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/)
- [FastAPI](https://fastapi.tiangolo.com/)
