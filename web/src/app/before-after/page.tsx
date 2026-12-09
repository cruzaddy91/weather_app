import type { Metadata } from 'next'
import m from '@/lib/before-after.json'

// The portfolio page: the 2025 course build next to the rebuild. Every number is imported from
// before-after.json, which `make before-after` writes by measuring both builds the same way, so
// the page cannot claim anything the tool did not measure.

export const metadata: Metadata = {
  title: 'Before and after · Weather',
  description: 'The DATA 360 spring 2025 Streamlit final next to its 2026 rebuild, with every difference measured.',
}

const REPO = 'https://github.com/cruzaddy91/weather_app'
const blob = (p: string) => `${REPO}/blob/main/${p}`
const n = (v: number) => v.toLocaleString('en-US')
const times = (a: number, b: number) => `${n(Math.round(a / Math.max(b, 1)))}x`

const b = m.view.before
const a = m.view.after
const f = m.features
const s = m.shape

const VIEW: [string, string, string][] = [
  ['Server time, first view', `${n(b.cold.ms)} ms`, `${n(a.cold.ms)} ms`],
  ['Server time, next view', `${n(b.warm.ms)} ms`, `${n(a.warm.ms)} ms`],
  ['Upstream calls, first view', n(b.cold.calls), n(a.cold.calls)],
  ['Upstream calls, next view', n(b.warm.calls), n(a.warm.calls)],
  ['Geocoder calls per view', n(b.cold.hosts['nominatim.openstreetmap.org'] ?? 0), `${n(a.cold.hosts['nominatim.openstreetmap.org'] ?? 0)}, then cached`],
  ['Transferred, first view', `${b.cold.wire_kb} KB`, `${a.cold.wire_kb} KB`],
]

const AREAS: [string, string, string, string, string][] = [
  ['Data', 'Scrapes forecast.weather.gov HTML on every view', 'weather.gov JSON API with an in-memory cache (forecasts for 15 minutes, places for up to 30 days)', 'Benchmarks', blob('docs/BEFORE_AFTER.md')],
  ['Connections', 'Inline requests.get, no timeout on most calls, no retry', 'One client per host: token bucket, retries with jittered backoff, circuit breaker, request IDs in JSON logs', 'Decision record 0002', blob('docs/decisions/0002-connections-layer.md')],
  ['Forecast', 'NWS only', 'A gradient-boosted model scored hour by hour against NWS', 'Decision record 0001', blob('docs/decisions/0001-forecast-model.md')],
  ['Pipeline', 'None', 'Hourly extract, transform, load (ETL) into a partitioned Parquet lake, idempotent, with a streaming scoreboard', 'Benchmarks', blob('docs/BENCHMARKS.md')],
  ['Security', 'Public app, no headers policy', 'HTTPS only (TLS), encryption at rest under a rotated AWS Key Management Service (KMS) key, least-privilege roles, private buckets, a hashed Content Security Policy (CSP)', 'Deploy runbook', blob('docs/DEPLOY.md')],
  ['Delivery', 'No tests, no CI', 'CloudFormation, continuous integration (CI), CodeQL scanning, Dependabot, protected main, tagged releases', 'v1.0.0', `${REPO}/releases/tag/v1.0.0`],
]

export default function BeforeAfter() {
  return (
    <main className="page story" data-testid="before-after">
      <header className="topbar">
        <a className="brand" href="/">Weather</a>
        <a className="back" href="/">Back to the forecast</a>
      </header>

      <section className="panel story-hero">
        <p className="panel-kicker">Before and after</p>
        <h1>The same weather app, built twice</h1>
        <p className="lede">
          In spring 2025 this was my final project for DATA 360: a Streamlit dashboard that scraped the National Weather
          Service (NWS) site. In December 2026 I rebuilt it from the ground up to show what I can do now. Both builds answer the
          same question from the same source, and every number on this page was measured the same way on both.
        </p>
        <div className="tiles">
          <div className="tile"><span className="tile-v" data-testid="tile-first">{times(b.cold.ms, a.cold.ms)}</span><span className="tile-k">faster first view</span></div>
          <div className="tile"><span className="tile-v" data-testid="tile-next">{n(a.warm.calls)}</span><span className="tile-k">upstream calls on the next view, down from {n(b.warm.calls)}</span></div>
          <div className="tile"><span className="tile-v">{n(s.tests.python + s.tests.web_unit + s.tests.browser_cases)}</span><span className="tile-k">automated tests, up from none</span></div>
        </div>
      </section>

      <section className="panel" aria-labelledby="shots-h">
        <h2 id="shots-h" className="panel-kicker">What a visitor sees</h2>
        <div className="shots">
          <figure>
            <img src="/before-after/2025.webp" width={1440} height={1200} alt="The 2025 Streamlit dashboard: a sidebar search, four condition cards, and an 8 hour forecast table" loading="lazy" />
            <figcaption>2025: Streamlit, {n(s.before.files)} files and {n(s.before.lines)} lines</figcaption>
          </figure>
          <figure>
            <img src="/before-after/2026.webp" width={1440} height={1200} alt="The rebuild: current conditions, a 12 hour strip, and a 48 hour chart with the model line beside the NWS forecast" loading="lazy" />
            <figcaption>2026: Next.js on CloudFront, FastAPI on Lambda</figcaption>
          </figure>
        </div>
      </section>

      <section className="panel" aria-labelledby="view-h">
        <h2 id="view-h" className="panel-kicker">One page view, measured</h2>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="One page view, 2025 against the rebuild">
          <table className="compare">
            <thead><tr><th scope="col">Measure</th><th scope="col">2025</th><th scope="col">Rebuild</th></tr></thead>
            <tbody>
              {VIEW.map(([k, x, y]) => (
                <tr key={k}><th scope="row">{k}</th><td>{x}</td><td>{y}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="note muted">
          One view of &quot;{m.meta.query}&quot;, the 2025 default, median of {m.meta.runs} live runs on {m.meta.date}. Calls and bytes
          are counted at the HTTP client in both builds. The rebuild&apos;s first view makes more calls and moves more data
          because it also fetches 8 days of observations to run its own forecast model, which 2025 did not have. Repeat views
          within 15 minutes are served from cache. 2025 repeats all {n(b.warm.calls)} calls on every interaction, including{' '}
          {n(b.cold.hosts['nominatim.openstreetmap.org'] ?? 0)} to a free geocoder whose policy allows one request per second.
        </p>
      </section>

      <section className="panel" aria-labelledby="areas-h">
        <h2 id="areas-h" className="panel-kicker">What changed underneath</h2>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="What changed underneath">
          <table className="compare wrap">
            <thead><tr><th scope="col">Area</th><th scope="col">2025</th><th scope="col">Rebuild</th><th scope="col">Proof</th></tr></thead>
            <tbody>
              {AREAS.map(([k, x, y, label, href]) => (
                <tr key={k}><th scope="row">{k}</th><td data-label="2025">{x}</td><td data-label="Rebuild">{y}</td><td data-label="Proof"><a href={href}>{label}</a></td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" aria-labelledby="speed-h">
        <h2 id="speed-h" className="panel-kicker">Inside the rebuild: first version against optimized</h2>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Rebuild optimizations">
          <table className="compare wrap">
            <thead><tr><th scope="col">Work</th><th scope="col">First version</th><th scope="col">Optimized</th><th scope="col">How</th></tr></thead>
            <tbody>
              <tr><th scope="row">Training features ({n(f.training.rows)} rows)</th><td data-label="First version">{n(Math.round(f.training.before_s * 1000))} ms</td><td data-label="Optimized">{n(Math.round(f.training.after_s * 1000))} ms</td><td data-label="How">row loops to NumPy gathers</td></tr>
              <tr><th scope="row">Serving features</th><td data-label="First version">{n(Math.round(f.serving.before_s * 1000))} ms</td><td data-label="Optimized">{n(Math.round(f.serving.after_s * 1000))} ms</td><td data-label="How">build one origin, not all</td></tr>
              <tr><th scope="row">Scoreboard, {m.scoring.history_days} days of history</th><td data-label="First version">{n(Math.round(m.scoring.full_s * 1000))} ms</td><td data-label="Optimized">{n(Math.round(m.scoring.update_s * 1000))} ms</td><td data-label="How">running sums and a watermark instead of a full recompute</td></tr>
            </tbody>
          </table>
        </div>
        <p className="note muted">Best of several repeats on the same recorded data. <a href={blob('docs/BENCHMARKS.md')}>Method and full results</a>.</p>
      </section>

      <section className="panel" aria-labelledby="shape-h">
        <h2 id="shape-h" className="panel-kicker">Shape of the code</h2>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Shape of the code">
          <table className="compare">
            <thead><tr><th scope="col">Measure</th><th scope="col">2025</th><th scope="col">Rebuild</th></tr></thead>
            <tbody>
              <tr><th scope="row">Source files</th><td>{n(s.before.files)}</td><td>{n(s.after.files)}</td></tr>
              <tr><th scope="row">Source lines</th><td>{n(s.before.lines)}</td><td>{n(s.after.lines)}</td></tr>
              <tr><th scope="row">Python tests</th><td>0</td><td>{n(s.tests.python)}</td></tr>
              <tr><th scope="row">Web unit tests</th><td>0</td><td>{n(s.tests.web_unit)}</td></tr>
              <tr><th scope="row">Browser cases (2 engines, phone and desktop, dark and light)</th><td>0</td><td>{n(s.tests.browser_cases)}</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel links" aria-labelledby="links-h">
        <h2 id="links-h" className="panel-kicker">See both</h2>
        <ul>
          <li><a href="/">The rebuild, live</a></li>
          <li>
            <a href="https://addycruz-weather-legacy.streamlit.app">The 2025 build, live</a>
            <span className="muted"> (the free geocoder now refuses Streamlit Cloud&apos;s shared addresses, so its first lookup fails there, which is the single point of failure the rebuild removed)</span>
          </li>
          <li><a href={REPO}>Source</a> · <a href={blob('legacy/weather_app.py')}>the 2025 code, unchanged</a> · <a href={blob('ERROR_LOG.md')}>every mistake along the way</a></li>
        </ul>
      </section>
    </main>
  )
}
