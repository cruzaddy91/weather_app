import { deg, dewpoint, feelsLike, pct, placeName, range24, timeLabel, wind } from '@/lib/format'
import type { Unit, Weather } from '@/lib/types'

export function CurrentPanel({ wx, unit }: { wx: Weather; unit: Unit }) {
  const c = wx.current
  const tz = wx.location.time_zone
  const now = unit === 'F' ? c.temp_f : c.temp_c
  const feels = feelsLike(c, unit)
  const r = range24(wx.hourly, unit)
  return (
    <section className="panel current" data-testid="current" aria-labelledby="place">
      <h1 id="place" className="place">{placeName(wx.location)}</h1>
      <div className="now">
        <span className="now-temp" data-testid="now-temp">{deg(now)}</span>
        <span className="now-side">
          <span className="now-cond">{c.conditions ?? 'Conditions unavailable'}</span>
          {feels !== null && feels !== now && <span className="muted">Feels like {deg(feels)}</span>}
          {r && <span className="muted">Next 24 h {deg(r.lo)} to {deg(r.hi)}</span>}
        </span>
      </div>
      <dl className="stats">
        <div><dt className="label">Wind</dt><dd>{wind({ mph: c.wind_mph, kmh: c.wind_kmh }, c.wind_dir, unit)}</dd></div>
        <div><dt className="label">Humidity</dt><dd>{pct(c.humidity_pct)}</dd></div>
        <div><dt className="label">Dew point</dt><dd>{deg(dewpoint(c, unit))}</dd></div>
        <div><dt className="label">Station</dt><dd title={c.station_name}>{c.station}</dd></div>
      </dl>
      <p className="observed muted">
        {c.observed_at ? `Observed ${timeLabel(c.observed_at, tz)} at ${c.station_name}` : 'No recent observation from this station'}
      </p>
    </section>
  )
}
