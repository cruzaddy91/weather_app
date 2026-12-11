'use client'

import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { dodge, linePath, linear, nearestIndex, niceDomain, slotWidth, slotX, tickStep, ticks, type Box } from '@/lib/chart'
import { dayLabel, deg, hourLabel, modelTemps, pct, startsDay, temp } from '@/lib/format'
import type { Unit, Weather } from '@/lib/types'

// Two charts on one shared time axis: temperature as a line, chance of precipitation as bars.
// Separate charts, never one chart with two y scales. One crosshair and one tooltip serve both.
const TEMP_H = 210
const RAIN_H = 96
const AXIS_H = 26 // hour labels under the rain chart

function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return [ref, w] as const
}

export function HourlyChart({ wx, unit }: { wx: Weather; unit: Unit }) {
  const [wrap, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const tz = wx.location.time_zone
  const hours = wx.hourly
  const n = hours.length

  const temps = hours.map((h) => temp(h, unit))
  const model = modelTemps(wx, unit)
  const hasModel = model.some((v) => v !== null)
  const known = temps.filter((v): v is number => v !== null)
  const domain = niceDomain([...known, ...model.filter((v): v is number => v !== null)], unit === 'F' ? 5 : 2)
  const step = tickStep(domain, 4)

  const left = 40
  const right = 8
  const tBox: Box = { width, height: TEMP_H, top: 26, right, bottom: 8, left } // room for the High label
  const rBox: Box = { width, height: RAIN_H + AXIS_H, top: 8, right, bottom: AXIS_H, left }
  const x = (i: number) => slotX(i, n, tBox)
  const yT = linear(domain, [TEMP_H - tBox.bottom, tBox.top])
  const yR = linear([0, 100], [RAIN_H, rBox.top])
  const sw = slotWidth(n, tBox)
  const labelEvery = width >= 900 ? 3 : 6

  // Selective direct labels: only the highest and lowest temperature, first occurrence of each.
  const hiI = known.length ? temps.indexOf(Math.max(...known)) : -1
  const loI = known.length ? temps.indexOf(Math.min(...known)) : -1
  const dry = hours.every((h) => !h.precip_pct)

  // Day names along the bottom of the temperature plot, with their approximate spans (12px bold
  // caps run about 9px a character) so the direct labels can stay off them.
  const dayY = TEMP_H - tBox.bottom - 6
  const days = hours.flatMap((hr, i) => {
    if (i !== 0 && !startsDay(hours, i, tz)) return []
    const text = dayLabel(hr.start, tz)
    return [{ i, text, x: (i === 0 ? left : x(i) - sw / 2) + 5, w: text.length * 9 }]
  })

  const move = (e: PointerEvent<SVGRectElement>) => {
    const r = e.currentTarget.ownerSVGElement!.getBoundingClientRect()
    setHover(nearestIndex(e.clientX - r.left, n, tBox))
  }
  // A finger lifting fires pointerleave right after the tap, so on touch the readout stays until the
  // next tap or a drag along the chart; only a mouse leaving the plot clears it.
  const leave = (e: PointerEvent<SVGRectElement>) => {
    if (e.pointerType === 'mouse') setHover(null)
  }
  const key = (e: KeyboardEvent) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault()
      const d = e.key === 'ArrowRight' ? 1 : -1
      setHover((h) => Math.max(0, Math.min(n - 1, (h ?? (d > 0 ? -1 : n)) + d)))
    } else if (e.key === 'Escape') setHover(null)
  }

  // Night slots and day boundaries, drawn the same way in both charts so they line up.
  const backdrop = (h: number, top: number) => (
    <g aria-hidden="true">
      {hours.map((hr, i) =>
        hr.is_day ? null : <rect key={i} className="night-slot" x={x(i) - sw / 2} y={top} width={sw} height={h - top} />,
      )}
      {hours.map((_, i) =>
        startsDay(hours, i, tz) ? <line key={`d${i}`} className="day-line" x1={x(i) - sw / 2} x2={x(i) - sw / 2} y1={top} y2={h} /> : null,
      )}
    </g>
  )

  const h = hover === null ? null : hours[hover]
  const tipLeft = hover === null ? 0 : Math.max(0, Math.min(width - 168, x(hover) - 84))

  return (
    <section className="panel chart-panel" data-testid="hourly-chart" aria-labelledby="chart-h">
      <h2 id="chart-h" className="panel-kicker">Next {n} hours</h2>
      <div
        ref={wrap}
        className="chart-wrap"
        tabIndex={0}
        role="group"
        aria-label="Hourly temperature and precipitation chart. Use the left and right arrow keys to read each hour; the table below lists every value."
        onKeyDown={key}
        onBlur={() => setHover(null)}
      >
        {width > 0 && (
          <>
            <div className="chart-head">
              <p className="chart-title">Temperature, °{unit}</p>
              {hasModel && (
                <ul className="legend" aria-label="Lines">
                  <li><i className="key key-temp" />NWS forecast</li>
                  <li><i className="key key-model" />Our model, {wx.model!.station}</li>
                </ul>
              )}
            </div>
            <svg width={width} height={TEMP_H} role="img" aria-label={`Temperature from ${deg(known[0] ?? null)} to ${deg(known.at(-1) ?? null)}`}>
              {backdrop(TEMP_H - tBox.bottom, tBox.top)}
              {ticks(domain, step).map((t) => (
                <g key={t}>
                  <line className="gridline" x1={left} x2={width - right} y1={yT(t)} y2={yT(t)} />
                  <text className="tick" x={left - 8} y={yT(t)} dy="0.32em" textAnchor="end">{t}°</text>
                </g>
              ))}
              <path className="temp-line" d={linePath(temps, x, yT)} data-testid="temp-line" />
              {hasModel && <path className="model-line" d={linePath(model, x, yT)} data-testid="model-line" />}
              {days.map((d) => (
                <text key={`day${d.i}`} className="day-label" x={d.x} y={dayY}>{d.text}</text>
              ))}
              {[hiI, loI].filter((i, k, a) => i >= 0 && a.indexOf(i) === k).map((i) => {
                const text = `${i === hiI ? 'High' : 'Low'} ${deg(temps[i])}`
                const y = yT(temps[i]!) + (i === hiI ? -10 : 18)
                // A low near the bottom lands on the day-name row; slide it clear of those names.
                const taken = Math.abs(y - dayY) < 14 ? days.map((d): [number, number] => [d.x, d.x + d.w]) : []
                return (
                  <text key={i} className="direct-label" x={dodge(x(i), text.length * 7, taken, left, width - right)} y={y} textAnchor="middle">
                    {text}
                  </text>
                )
              })}
              {hover !== null && hasModel && model[hover] !== null && <circle className="model-dot" cx={x(hover)} cy={yT(model[hover]!)} r={5} />}
              {hover !== null && (
                <>
                  <line className="crosshair" x1={x(hover)} x2={x(hover)} y1={tBox.top} y2={TEMP_H - tBox.bottom} />
                  {temps[hover] !== null && <circle className="temp-dot" cx={x(hover)} cy={yT(temps[hover]!)} r={5} />}
                </>
              )}
              <rect className="hit" x={left} y={0} width={Math.max(0, width - left - right)} height={TEMP_H} onPointerMove={move} onPointerDown={move} onPointerLeave={leave} />
            </svg>

            <p className="chart-title">Chance of precipitation</p>
            <svg width={width} height={RAIN_H + AXIS_H} role="img" aria-label={dry ? 'No precipitation expected' : 'Chance of precipitation by hour'}>
              {backdrop(RAIN_H, rBox.top)}
              {[0, 50, 100].map((t) => (
                <g key={t}>
                  <line className="gridline" x1={left} x2={width - right} y1={yR(t)} y2={yR(t)} />
                  <text className="tick" x={left - 8} y={yR(t)} dy="0.32em" textAnchor="end">{t}%</text>
                </g>
              ))}
              {hours.map((hr, i) => {
                const p = hr.precip_pct ?? 0
                if (p <= 0) return null
                const bw = Math.max(1, sw - 2) // 2px surface gap between adjacent bars
                const top = yR(p)
                const r = Math.min(4, bw / 2, RAIN_H - top)
                const x0 = x(i) - bw / 2
                // Rounded data end on top, square at the baseline.
                const d = `M${x0},${RAIN_H}V${top + r}Q${x0},${top} ${x0 + r},${top}H${x0 + bw - r}Q${x0 + bw},${top} ${x0 + bw},${top + r}V${RAIN_H}Z`
                return <path key={i} className={`rain-bar${hover === i ? ' on' : ''}`} d={d} data-testid="rain-bar" />
              })}
              {dry && <text className="chart-note" x={(left + width - right) / 2} y={(rBox.top + RAIN_H) / 2} dy="0.32em" textAnchor="middle">No precipitation expected</text>}
              {hover !== null && <line className="crosshair" x1={x(hover)} x2={x(hover)} y1={rBox.top} y2={RAIN_H} />}
              {hours.map((hr, i) =>
                i % labelEvery === 0 ? (
                  <text key={`x${i}`} className="tick" x={x(i)} y={RAIN_H + 18} textAnchor="middle">
                    {hourLabel(hr.start, tz)}
                  </text>
                ) : null,
              )}
              <rect className="hit" x={left} y={0} width={Math.max(0, width - left - right)} height={RAIN_H} onPointerMove={move} onPointerDown={move} onPointerLeave={leave} />
            </svg>

            {h && (
              <div className="tip" data-testid="chart-tip" role="status" style={{ left: tipLeft }}>
                <span className="tip-time">{dayLabel(h.start, tz)} {hourLabel(h.start, tz)}</span>
                <span className="tip-row"><i className="key key-temp" /><strong>{deg(temp(h, unit))}</strong> NWS forecast</span>
                {hasModel && model[hover!] !== null && (
                  <span className="tip-row"><i className="key key-model" /><strong>{deg(model[hover!])}</strong> our model</span>
                )}
                <span className="tip-row"><i className="key key-rain" /><strong>{pct(h.precip_pct)}</strong> precipitation</span>
                <span className="tip-short">{h.short}</span>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  )
}
