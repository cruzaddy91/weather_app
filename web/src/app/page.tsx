'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { CurrentPanel } from '@/components/current'
import { HourlyChart } from '@/components/hourly-chart'
import { HourlyTable } from '@/components/hourly-table'
import { NextHours } from '@/components/next-hours'
import { ScoresPanel } from '@/components/scores'
import { SearchBar } from '@/components/search-bar'
import { WeatherError, fetchScores, fetchWeather } from '@/lib/data'
import { DEFAULT_QUERY } from '@/lib/format'
import type { Scoreboard, Unit, Weather } from '@/lib/types'

const UNIT_KEY = 'weather.unit'

// The query lives in the URL (?q=), so a forecast link can be shared. The unit is a per-viewer
// preference in localStorage; storage can be blocked, so every access is guarded.
function readUnit(): Unit {
  try {
    return localStorage.getItem(UNIT_KEY) === 'C' ? 'C' : 'F'
  } catch {
    return 'F'
  }
}

export default function Page() {
  const [query, setQuery] = useState<string | null>(null)
  const [unit, setUnit] = useState<Unit>('F')
  const [wx, setWx] = useState<Weather | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // undefined while loading; the board is the same for every search, so it loads once.
  const [board, setBoard] = useState<Scoreboard | null | undefined>(undefined)
  const [boardFailed, setBoardFailed] = useState(false)
  const inflight = useRef<AbortController | null>(null)

  const load = useCallback((q: string) => {
    inflight.current?.abort() // a newer search wins; the older response is dropped
    const ac = new AbortController()
    inflight.current = ac
    setBusy(true)
    setError(null)
    fetchWeather(q, ac.signal)
      .then((d) => {
        if (ac.signal.aborted) return
        setWx(d)
        const url = new URL(window.location.href)
        url.searchParams.set('q', q.trim())
        window.history.replaceState(null, '', url)
      })
      .catch((e: unknown) => {
        if (ac.signal.aborted) return
        setError(e instanceof WeatherError ? e.message : 'Something went wrong loading the forecast')
      })
      .finally(() => {
        if (!ac.signal.aborted) setBusy(false)
      })
  }, [])

  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get('q')?.trim() || DEFAULT_QUERY
    // Read once on mount: the URL and storage only exist in the browser, not in the static prerender.
    setQuery(q)
    setUnit(readUnit())
    load(q)
    const sc = new AbortController()
    fetchScores(sc.signal)
      .then(setBoard)
      .catch(() => {
        if (!sc.signal.aborted) setBoardFailed(true)
      })
    return () => {
      inflight.current?.abort()
      sc.abort()
    }
  }, [load])

  const chooseUnit = (u: Unit) => {
    setUnit(u)
    try {
      localStorage.setItem(UNIT_KEY, u)
    } catch {
      // storage blocked; the choice still applies for this visit
    }
  }

  if (query === null) return null
  return (
    <main className="page" data-testid="page" data-busy={busy || undefined}>
      <SearchBar initial={query} busy={busy} unit={unit} onSearch={load} onUnit={chooseUnit} />
      {error && <p className="alert" role="alert" data-testid="error">{error}</p>}
      {wx ? (
        <div className="grid" data-testid="ready">
          <CurrentPanel wx={wx} unit={unit} />
          <NextHours wx={wx} unit={unit} />
          <HourlyChart wx={wx} unit={unit} />
          {(board !== undefined || boardFailed) && <ScoresPanel board={board ?? null} failed={boardFailed} unit={unit} />}
          <HourlyTable wx={wx} unit={unit} />
        </div>
      ) : (
        !error && <p className="loading muted">Loading the forecast</p>
      )}
      <footer className="foot muted">
        <span>{wx?.source ?? 'National Weather Service (api.weather.gov)'} · <a href="/before-after" data-testid="before-after-link">How this was rebuilt</a></span>
        {wx && <span>Grid {wx.location.grid} · {wx.location.lat.toFixed(2)}, {wx.location.lon.toFixed(2)}{wx.cached ? ' · served from cache' : ''}</span>}
      </footer>
    </main>
  )
}
