import type { Current, Hour, Unit, Weather } from './types'

// Display helpers. Units are converted by the API; these only pick a field and format it.

export const DEFAULT_QUERY = 'Boise, ID'

export function temp(h: Pick<Hour, 'temp_f' | 'temp_c'>, unit: Unit): number | null {
  return unit === 'F' ? h.temp_f : h.temp_c
}

export function deg(v: number | null, unit?: Unit): string {
  return v === null ? 'n/a' : `${v}°${unit ?? ''}`
}

export function feelsLike(c: Current, unit: Unit): number | null {
  return unit === 'F' ? c.feels_like_f : c.feels_like_c
}

export function dewpoint(c: Current, unit: Unit): number | null {
  return unit === 'F' ? c.dewpoint_f : c.dewpoint_c
}

export function wind(speed: { mph: number | null; kmh?: number | null }, dir: string | null, unit: Unit): string {
  const v = unit === 'F' ? speed.mph : (speed.kmh ?? (speed.mph === null ? null : Math.round(speed.mph * 1.609344)))
  if (v === null) return 'n/a'
  if (v === 0) return 'Calm'
  return `${dir ? `${dir} ` : ''}${v} ${unit === 'F' ? 'mph' : 'km/h'}`
}

export function pct(v: number | null): string {
  return v === null ? 'n/a' : `${v}%`
}

// Every time is shown in the location's own time zone, not the viewer's.
export function hourLabel(iso: string, tz: string): string {
  return new Intl.DateTimeFormat('en-US', { hour: 'numeric', timeZone: tz }).format(new Date(iso))
}

export function dayLabel(iso: string, tz: string): string {
  return new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: tz }).format(new Date(iso))
}

export function timeLabel(iso: string, tz: string): string {
  return new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: tz, timeZoneName: 'short' }).format(new Date(iso))
}

// True when this hour starts a new calendar day in the location's time zone.
export function startsDay(hours: Hour[], i: number, tz: string): boolean {
  return i > 0 && dayLabel(hours[i].start, tz) !== dayLabel(hours[i - 1].start, tz)
}

export function placeName(l: { name: string; state: string | null }): string {
  return l.state ? `${l.name}, ${l.state}` : l.name
}

// Our model's temperature for each forecast hour, matched by instant (null where it has none).
export function modelTemps(wx: Weather, unit: Unit): (number | null)[] {
  const byTime = new Map((wx.model?.hours ?? []).map((m) => [Date.parse(m.start), unit === 'F' ? m.temp_f : m.temp_c]))
  return wx.hourly.map((h) => byTime.get(Date.parse(h.start)) ?? null)
}

// High and low over the next 24 hours, skipping missing values.
export function range24(hours: Hour[], unit: Unit): { lo: number; hi: number } | null {
  const vals = hours.slice(0, 24).map((h) => temp(h, unit)).filter((v): v is number => v !== null)
  return vals.length ? { lo: Math.min(...vals), hi: Math.max(...vals) } : null
}
