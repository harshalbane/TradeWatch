import { useState, type FormEvent } from 'react'
import { instrumentKey, parseInstrument, type Instrument } from './marketData'
import { Button } from './ui'

export function Search({ instrument, onSearch }: { instrument: Instrument | null; onSearch: (instrument: Instrument) => void }) {
  const [query, setQuery] = useState(instrument ? instrumentKey(instrument) : '')
  const [error, setError] = useState('')

  function submit(event: FormEvent) {
    event.preventDefault()
    const next = parseInstrument(query)
    if (!next) {
      setError('Enter a ticker symbol, or TICKER:MIC to pick an exchange.')
      return
    }
    setError('')
    setQuery(instrumentKey(next))
    onSearch(next)
  }

  return (
    <form role="search" onSubmit={submit} className="w-full min-w-0">
      <label className="sr-only" htmlFor="ticker-search">Search ticker</label>
      <div className="flex gap-2">
        <input id="ticker-search" type="search" value={query} placeholder="US stock or ETF ticker"
          aria-invalid={!!error} aria-describedby={error ? 'ticker-error' : undefined}
          onChange={event => { setQuery(event.target.value); setError('') }}
          autoComplete="off" autoCapitalize="characters" spellCheck={false}
          className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-raised px-3 text-sm placeholder:text-muted" />
        <Button type="submit" primary={!instrument}>Search</Button>
      </div>
      {error && <p id="ticker-error" role="alert" className="mt-2 text-xs text-down">{error}</p>}
    </form>
  )
}
