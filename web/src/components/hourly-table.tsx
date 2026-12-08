import { dayLabel, deg, hourLabel, modelTemps, pct, temp, wind } from '@/lib/format'
import type { Unit, Weather } from '@/lib/types'

// The table view of the chart: every value is reachable without hovering.
export function HourlyTable({ wx, unit }: { wx: Weather; unit: Unit }) {
  const tz = wx.location.time_zone
  const model = modelTemps(wx, unit)
  const hasModel = model.some((v) => v !== null)
  return (
    <details className="panel table-panel" data-testid="hourly-table">
      <summary className="panel-kicker">All {wx.hourly.length} hours as a table</summary>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Hourly forecast table">
        <table>
          <thead>
            <tr><th scope="col">Time</th><th scope="col">NWS temp</th>{hasModel && <th scope="col">Our model</th>}<th scope="col">Rain</th><th scope="col">Humidity</th><th scope="col">Wind</th><th scope="col">Forecast</th></tr>
          </thead>
          <tbody>
            {wx.hourly.map((h, i) => (
              <tr key={h.start}>
                <th scope="row">{dayLabel(h.start, tz)} {hourLabel(h.start, tz)}</th>
                <td>{deg(temp(h, unit))}</td>
                {hasModel && <td>{model[i] === null ? '' : deg(model[i])}</td>}
                <td>{pct(h.precip_pct)}</td>
                <td>{pct(h.humidity_pct)}</td>
                <td>{wind({ mph: h.wind_mph }, h.wind_dir, unit)}</td>
                <td>{h.short}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}
