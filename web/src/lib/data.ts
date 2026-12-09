import mock from './mock.json'
import mockScores from './mock-scores.json'
import type { Scoreboard, Weather } from './types'

// One switch decides where data comes from. "mock" is local dev and the browser tests (the recorded
// Boise response, any query); "api" is the deployed build, which calls the FastAPI service.
export const DATA_MODE = process.env.NEXT_PUBLIC_DATA_MODE === 'mock' ? 'mock' : 'api'
// Empty means same origin: on AWS, CloudFront sends /v1/* to the API, so the deployed build sets
// nothing. Local dev:api points it at uvicorn instead.
const API_URL = process.env.NEXT_PUBLIC_API_URL ?? ''

// Compile-time contract: if the API shape changes and mock.json is re-exported, this line fails
// typecheck until types.ts matches.
const MOCK: Weather = mock satisfies Weather
const MOCK_SCORES = mockScores as Scoreboard

// The message a person sees. Never the raw status code alone.
export class WeatherError extends Error {}

// In mock mode this query stands in for a place with no forecast, so the error path is testable.
export const MOCK_NOT_FOUND = 'nowhere'
export const MOCK_WET = 'wet test'

export async function fetchWeather(q: string, signal?: AbortSignal): Promise<Weather> {
  const query = q.trim()
  if (query.length < 2) throw new WeatherError('Type a city and state, or a ZIP code')
  if (DATA_MODE === 'mock') {
    if (query.toLowerCase() === MOCK_NOT_FOUND) throw new WeatherError(notFound(query))
    // The recorded Boise day is dry, so this test-only query adds a rain curve (a smooth bump
    // peaking near hour 20) to exercise the precipitation chart. It never runs in the api build.
    if (query.toLowerCase() === MOCK_WET) {
      const hourly = MOCK.hourly.map((h, i) => ({ ...h, precip_pct: Math.round(80 * Math.exp(-(((i - 20) / 8) ** 2)) / 5) * 5 }))
      return { ...MOCK, hourly, location: { ...MOCK.location, query } }
    }
    return { ...MOCK, location: { ...MOCK.location, query } }
  }
  let res: Response
  try {
    res = await fetch(`${API_URL}/v1/weather?q=${encodeURIComponent(query)}`, { signal })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new WeatherError('Could not reach the weather service, check your connection')
  }
  if (res.status === 404) throw new WeatherError(notFound(query))
  if (!res.ok) throw new WeatherError('Weather service unavailable, try again shortly')
  return (await res.json()) as Weather
}

const notFound = (q: string) => `No US forecast found for "${q}"`

// The scoreboard is secondary to the forecast: null means nothing is published here (404), and any
// other failure throws so the panel can say so without touching the forecast above it.
export async function fetchScores(signal?: AbortSignal): Promise<Scoreboard | null> {
  if (DATA_MODE === 'mock') return MOCK_SCORES
  const res = await fetch(`${API_URL}/v1/scores`, { signal })
  if (res.status === 404) return null
  if (!res.ok) throw new Error(`scores ${res.status}`)
  return (await res.json()) as Scoreboard
}
