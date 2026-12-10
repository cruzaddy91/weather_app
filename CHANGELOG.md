# Changelog

Versions follow [Semantic Versioning](https://semver.org). The 2025 course build is kept unchanged
in `legacy/` for comparison and is not versioned here.

## 1.1.0 (2026-12-09)

- **Before and after page** at `/before-after`, linked from the forecast footer: the 2025 course
  build next to the rebuild, with every number imported from `make before-after`, which measures
  both builds the same way. One view of the 2025 default location: server time 3,448 ms to
  840 ms on the first view and 3,201 ms to 1 ms on the next; 6 upstream calls on
  every 2025 view against 0 on a repeat rebuild view.
- The live smoke test and the E2E gate cover the new page in Chromium and WebKit.

## 1.0.0 (2026-12-09)

The rebuild of the DATA 360 spring 2025 Streamlit final, live on AWS.

- **Data.** weather.gov JSON instead of HTML scraping, a layered TTL cache, and Nominatim geocoding
  at its one-request-per-second policy.
- **Connections.** One shared upstream client: per-host token bucket, retries with full-jitter
  backoff that honor Retry-After, a sliding-window circuit breaker, and JSON logs traced by request
  ID ([ADR 0002](docs/decisions/0002-connections-layer.md)).
- **Pipeline.** An hourly ETL into a partitioned Parquet lake, idempotent, with a streaming
  scoreboard of NWS against our gradient-boosted model.
- **Performance.** Vectorized features (training 357 ms to 71 ms, serving 32 ms to 2 ms) and an
  incremental scoreboard (860 ms to 86 ms at 14 days) ([benchmarks](docs/BENCHMARKS.md)).
- **Site.** Static Next.js export with a temperature and rain chart, a table view, an accuracy
  panel, dark and light themes, and a hashed CSP, tested in Chromium and WebKit on phone and
  desktop.
- **Cloud.** Two CloudFormation stacks: arm64 Lambda containers pinned by digest, an S3 lake under
  a rotated KMS key, least-privilege roles, a throttled HTTP API, EventBridge Scheduler, and
  CloudFront ([DEPLOY.md](docs/DEPLOY.md)).
- **Controls.** CI, CodeQL, Dependabot with a 14-day cooldown, a protected `main`, and a security
  policy ([SECURITY.md](SECURITY.md)).
