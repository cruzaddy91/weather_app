// Mirror of api/weather_api/models.py. mock.json is checked against these types at compile time
// (data.ts) and against the live API output in api/tests/test_contract.py, so all three agree.

export type Location = {
  query: string
  name: string
  state: string | null
  lat: number
  lon: number
  time_zone: string
  grid: string
}

export type Current = {
  observed_at: string | null
  station: string
  station_name: string
  conditions: string | null
  temp_f: number | null
  temp_c: number | null
  feels_like_f: number | null
  feels_like_c: number | null
  humidity_pct: number | null
  dewpoint_f: number | null
  dewpoint_c: number | null
  wind_mph: number | null
  wind_kmh: number | null
  wind_dir: string | null
}

export type Hour = {
  start: string
  is_day: boolean
  temp_f: number | null
  temp_c: number | null
  precip_pct: number | null
  humidity_pct: number | null
  wind_mph: number | null
  wind_dir: string | null
  short: string
}

export type ModelHour = { start: string; temp_f: number | null; temp_c: number | null }

export type ModelForecast = {
  name: string
  station: string
  issued: string
  hours: ModelHour[]
}

export type Weather = {
  location: Location
  current: Current
  hourly: Hour[]
  model: ModelForecast | null
  cached: boolean
  source: string
}

export type Unit = 'F' | 'C'
