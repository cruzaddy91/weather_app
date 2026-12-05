import { dayLabel, deg, hourLabel, pct, startsDay, temp } from '@/lib/format'
import type { Unit, Weather } from '@/lib/types'

const COUNT = 12

// The next 12 hours as a strip of cards; scrolls sideways inside the panel on a phone.
export function NextHours({ wx, unit }: { wx: Weather; unit: Unit }) {
  const tz = wx.location.time_zone
  const hours = wx.hourly.slice(0, COUNT)
  return (
    <section className="panel next" data-testid="next-hours" aria-labelledby="next-h">
      <h2 id="next-h" className="panel-kicker">Next {COUNT} hours</h2>
      <ol className="strip" tabIndex={0} aria-label={`Next ${COUNT} hours`}>
        {hours.map((h, i) => (
          <li key={h.start} className={`hour-card${h.is_day ? '' : ' night'}`}>
            <span className="hour-time">{i === 0 ? 'Now' : hourLabel(h.start, tz)}</span>
            {startsDay(hours, i, tz) && <span className="hour-day">{dayLabel(h.start, tz)}</span>}
            <span className="hour-temp">{deg(temp(h, unit))}</span>
            <span className="hour-short">{h.short}</span>
            <span className="hour-rain" aria-label={`Chance of precipitation ${pct(h.precip_pct)}`}>{pct(h.precip_pct)}</span>
          </li>
        ))}
      </ol>
    </section>
  )
}
