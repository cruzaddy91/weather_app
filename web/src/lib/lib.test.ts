import { describe, expect, it } from 'vitest'
import { dodge, linePath, linear, nearestIndex, niceDomain, slotX, tickStep, ticks, type Box } from './chart'
import { MOCK_NOT_FOUND, WeatherError, fetchWeather } from './data'
import { hourLabel, placeName, range24, startsDay, wind } from './format'
import mock from './mock.json'
import type { Hour } from './types'

const box: Box = { width: 500, height: 100, top: 0, right: 0, bottom: 0, left: 20 }

describe('chart geometry', () => {
  it('rounds the domain outward to whole steps', () => {
    expect(niceDomain([31, 47])).toEqual([30, 50])
  })
  it('never returns a zero-height domain', () => {
    expect(niceDomain([40, 40])).toEqual([35, 45])
    expect(niceDomain([])).toEqual([0, 5])
  })
  it('picks a step that keeps ticks few', () => {
    expect(tickStep([30, 50])).toBe(5)
    expect(tickStep([0, 100])).toBe(20)
    expect(ticks([30, 50], 10)).toEqual([30, 40, 50])
  })
  it('maps linearly, inverted for screen y', () => {
    const y = linear([0, 100], [100, 0])
    expect(y(0)).toBe(100)
    expect(y(25)).toBe(75)
  })
  it('centers each hour in its slot and finds the nearest one', () => {
    expect(slotX(0, 48, box)).toBeCloseTo(20 + 480 / 48 / 2)
    expect(nearestIndex(25, 48, box)).toBe(0)
    expect(nearestIndex(9999, 48, box)).toBe(47)
    expect(nearestIndex(-5, 48, box)).toBe(0)
  })
  it('breaks the line at missing values', () => {
    const d = linePath([1, 2, null, 4], (i) => i, (v) => v)
    expect(d).toBe('M0.0,1.0L1.0,2.0M3.0,4.0')
  })
  it('slides a label off a day name to the nearer free side, inside the plot', () => {
    // A 50 px label centered at 300 overlaps a day name spanning 290 to 320.
    expect(dodge(300, 50, [[290, 320]], 40, 400)).toBe(261) // left side is nearer
    expect(dodge(315, 50, [[290, 320]], 40, 400)).toBe(349) // right side is nearer
    expect(dodge(200, 50, [[290, 320]], 40, 400)).toBe(200) // already clear
    expect(dodge(30, 50, [], 40, 400)).toBe(65) // kept inside the plot
  })
})

describe('format', () => {
  it('labels hours in the location time zone, not the viewer one', () => {
    expect(hourLabel('2026-12-05T11:00:00-07:00', 'America/Boise')).toBe('11 AM')
    expect(hourLabel('2026-12-05T11:00:00-07:00', 'America/New_York')).toBe('1 PM')
  })
  it('flags the first hour of each new day', () => {
    const hours = mock.hourly as Hour[]
    const firsts = hours.map((_, i) => i).filter((i) => startsDay(hours, i, 'America/Boise'))
    expect(firsts.map((i) => hours[i].start.slice(11, 13))).toEqual(['00', '00'])
  })
  it('formats wind, calm, and missing values', () => {
    expect(wind({ mph: 17, kmh: 28 }, 'NW', 'F')).toBe('NW 17 mph')
    expect(wind({ mph: 17, kmh: 28 }, 'NW', 'C')).toBe('NW 28 km/h')
    expect(wind({ mph: 10 }, 'N', 'C')).toBe('N 16 km/h')
    expect(wind({ mph: 0 }, 'N', 'F')).toBe('Calm')
    expect(wind({ mph: null }, null, 'F')).toBe('n/a')
  })
  it('computes the 24 hour range and place name', () => {
    expect(range24([{ temp_f: 30, temp_c: -1 }, { temp_f: null, temp_c: null }, { temp_f: 44, temp_c: 7 }] as Hour[], 'F')).toEqual({ lo: 30, hi: 44 })
    expect(range24([], 'F')).toBeNull()
    expect(placeName({ name: 'Boise', state: 'Idaho' })).toBe('Boise, Idaho')
  })
})

describe('data (mock mode)', () => {
  it('returns the recorded response with the typed query', async () => {
    const wx = await fetchWeather('  Seattle ')
    expect(wx.location.query).toBe('Seattle')
    expect(wx.hourly).toHaveLength(48)
  })
  it('rejects short queries and reports unknown places in words', async () => {
    await expect(fetchWeather('a')).rejects.toBeInstanceOf(WeatherError)
    await expect(fetchWeather(MOCK_NOT_FOUND)).rejects.toThrow(/No US forecast found/)
  })
})
