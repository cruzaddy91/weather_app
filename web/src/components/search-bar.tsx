'use client'

import { useState, type FormEvent } from 'react'
import type { Unit } from '@/lib/types'

type Props = {
  initial: string
  busy: boolean
  unit: Unit
  onSearch: (q: string) => void
  onUnit: (u: Unit) => void
}

export function SearchBar({ initial, busy, unit, onSearch, onUnit }: Props) {
  const [q, setQ] = useState(initial)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    onSearch(q)
  }
  return (
    <header className="topbar">
      <p className="brand">Weather</p>
      <form className="search" role="search" onSubmit={submit}>
        <label className="sr-only" htmlFor="q">City and state, or ZIP code</label>
        <input
          id="q"
          data-testid="search-input"
          className="search-input"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="City and state, or ZIP"
          autoComplete="off"
          enterKeyHint="search"
          maxLength={100}
        />
        <button type="submit" className="btn btn-primary" data-testid="search-btn" disabled={busy}>
          {busy ? 'Loading' : 'Search'}
        </button>
      </form>
      <div className="units" role="group" aria-label="Units">
        {(['F', 'C'] as const).map((u) => (
          <button key={u} type="button" className="unit-btn" data-testid={`unit-${u}`} aria-pressed={unit === u} onClick={() => onUnit(u)}>
            °{u}
          </button>
        ))}
      </div>
    </header>
  )
}
