import { useEffect, useState, type FormEvent } from 'react'
import { CandleChart } from './CandleChart'
import { Chat } from './Chat'
import { getMarketData, type Instrument, type MarketData, type MarketSnapshot } from './marketData'
import { DayTrader } from './DayTrader'
import { Research, StatsStrip } from './Research'
import { useMarketFeed } from './useMarketFeed'

type Resource<T> = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; data: T }

function parseInstrument(value: string): Instrument | null {
  const normalized = value.trim().toUpperCase()
  if (!/^[A-Z0-9][A-Z0-9.-]{0,23}(:[A-Z0-9]{4})?$/.test(normalized)) return null
  const [ticker, mic = null] = normalized.split(':')
  return { ticker, mic }
}

const instrumentKey = ({ ticker, mic }: Instrument) => mic ? `${ticker}:${mic}` : ticker

function useDailyData<K extends keyof MarketData>(resource: K, ticker: string, snapshot: MarketSnapshot | null) {
  const [result, setResult] = useState<Resource<MarketData[K]>>({ state: 'loading' })
  const mic = snapshot?.mic
  const { checked, through, error } = snapshot?.history ?? {}
  useEffect(() => {
    if (!checked || !mic) return
    const controller = new AbortController()

    async function load(mic: string) {
      try {
        const data = await getMarketData(resource, ticker, mic, controller.signal)
        if (!controller.signal.aborted) setResult({ state: 'ready', data })
      } catch (error) {
        if (!controller.signal.aborted) {
          setResult({ state: 'error', message: error instanceof Error ? error.message : 'Request failed.' })
        }
      }
    }

    void load(mic)
    return () => controller.abort()
  }, [resource, ticker, mic, checked, through])

  if (checked && error && result.state !== 'ready') return { state: 'error', message: error } as const
  return result
}

const quoteTime = new Intl.DateTimeFormat('en-US', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/New_York',
})

function ResourceMessage({ result, label }: { result: Resource<unknown>; label: string }) {
  if (result.state === 'ready') return null
  return (
    <p className="mt-3 text-sm text-muted" role="status">
      {result.state === 'loading' ? `Loading ${label}...`
        : `${label} unavailable. ${result.message}`}
    </p>
  )
}

function App() {
  const [instrument, setInstrument] = useState(() =>
    parseInstrument(new URLSearchParams(location.search).get('ticker') ?? ''))
  const [query, setQuery] = useState(instrument ? instrumentKey(instrument) : '')
  const [searchError, setSearchError] = useState('')

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const next = parseInstrument(query)
    if (!next) {
      setSearchError('Enter a ticker symbol, or TICKER:MIC to pick an exchange.')
      return
    }
    setSearchError('')
    setQuery(instrumentKey(next))
    setInstrument(next)
    history.replaceState(null, '', `?${new URLSearchParams({ ticker: instrumentKey(next) })}`)
  }

  return (
    <main className="mx-auto w-full max-w-screen-2xl px-4 pb-8 md:px-6 xl:px-8">
      <header className="grid items-start gap-4 border-b border-line py-5 sm:grid-cols-[auto_minmax(0,28rem)] sm:justify-between">
        <div className="flex items-center gap-3 font-semibold">
          <span aria-hidden="true" className="grid size-8 place-items-center rounded-lg bg-up/15 font-mono text-up">TW</span>
          TradeWatch
        </div>
        <form role="search" onSubmit={search} className="min-w-0">
          <label className="sr-only" htmlFor="ticker-search">Search ticker</label>
          <div className="flex gap-2">
            <input id="ticker-search" type="search" value={query} placeholder="Any US ticker"
              aria-invalid={!!searchError} aria-describedby={searchError ? 'ticker-error' : 'ticker-help'}
              onChange={(event) => { setQuery(event.target.value); setSearchError('') }}
              autoComplete="off" autoCapitalize="characters" spellCheck={false}
              className="min-w-0 flex-1 rounded-lg border border-line bg-panel px-3 py-2 font-mono text-sm focus-visible:outline-2 focus-visible:outline-up" />
            <button type="submit" className="rounded-lg bg-up px-4 py-2 text-sm font-semibold text-page hover:bg-up/85 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-up">
              Search
            </button>
          </div>
          <p id="ticker-help" className="mt-1.5 text-xs text-muted">Stocks and ETFs on US exchanges. The exchange is detected for you.</p>
          {searchError && <p id="ticker-error" role="alert" className="mt-1 text-xs text-down">{searchError}</p>}
        </form>
      </header>
      {instrument ? <Dashboard key={instrumentKey(instrument)} instrument={instrument} />
        : <p className="py-16 text-center text-muted">Search a ticker to see its price, charts and signals.</p>}
    </main>
  )
}

function Dashboard({ instrument }: { instrument: Instrument }) {
  const { ticker } = instrument
  const { snapshot, connectionError, agentLog, agentRun, agentError, runAgents, dayTrader, dayTraderError, runDayTrader } = useMarketFeed(instrument)
  const quote = snapshot?.quote
  const intraday = snapshot?.intraday
  const problem = connectionError || snapshot?.error
  const bars = useDailyData('bars', ticker, snapshot)
  const signals = useDailyData('signals', ticker, snapshot)
  const [chartMode, setChartMode] = useState<'history' | 'today'>('history')

  return (
    <>
      <section aria-labelledby="instrument" className="flex flex-wrap items-center justify-between gap-5 py-7">
        <div>
          <p className="text-xs font-medium tracking-widest text-muted">{[quote?.exchange, snapshot?.mic].filter(Boolean).join(' · ') || (problem ? 'Exchange unknown' : 'Finding exchange...')}</p>
          <h1 id="instrument" className="mt-1 break-all text-4xl font-semibold tracking-tight">{ticker}</h1>
          {quote?.name && <p className="mt-1 text-sm text-muted">{quote.name}</p>}
        </div>
        <div className="rounded-xl border border-line bg-panel px-5 py-4 tabular-nums" aria-label="Latest quote">
          {quote ? (
            <>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="text-sm font-medium text-muted">Latest reported price</span>
                <span className="rounded-full bg-line px-2 py-0.5 text-xs">
                  {quote.isMarketOpen ? 'Market open' : 'Market closed'}
                </span>
              </div>
              <div className="my-1 flex flex-wrap items-baseline gap-x-3">
                <strong className="text-3xl">{quote.price.toFixed(2)}</strong>
                <span className="text-xs text-muted">{quote.currency}</span>
                {quote.changePct !== null && (
                  <span className={`text-sm ${quote.changePct >= 0 ? 'text-up' : 'text-down'}`}>
                    {quote.changePct > 0 ? '+' : ''}{quote.changePct.toFixed(2)}%
                  </span>
                )}
              </div>
              <p className="text-xs text-muted">
                Yahoo candle: <time dateTime={quote.asOf}>{quoteTime.format(new Date(quote.asOf))} ET</time>
              </p>
            </>
          ) : (
            <p className="text-sm text-muted" role="status">{problem || 'Fetching the latest price...'}</p>
          )}
          {quote && problem && <p className="mt-1 text-xs text-down" role="status">Not updating: {problem}</p>}
        </div>
      </section>

      {snapshot?.research?.stats && <StatsStrip stats={snapshot.research.stats} />}
      <div className="grid items-start gap-4 md:grid-cols-[minmax(0,1fr)_minmax(15rem,30%)] xl:gap-6">
        <section aria-labelledby="history" className="min-w-0 rounded-xl border border-line bg-panel">
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line p-4 sm:px-5">
            <h2 id="history" className="font-semibold">Price history</h2>
            <div className="flex gap-2 text-sm" aria-label="Chart range" role="group">
              <button type="button" aria-pressed={chartMode === 'history'} onClick={() => setChartMode('history')}
                className="rounded-md px-3 py-1 text-muted aria-pressed:bg-line aria-pressed:text-ink">3 months</button>
              <button type="button" aria-pressed={chartMode === 'today'} onClick={() => setChartMode('today')}
                className="rounded-md px-3 py-1 text-muted aria-pressed:bg-line aria-pressed:text-ink">Today</button>
            </div>
          </div>
          {chartMode === 'today' ? (
            <>
              <p className="px-5 pt-3 text-xs text-muted">Yahoo Finance · 1-minute candles · UTC · May be delayed</p>
              {intraday ? (
                <>
                  <p className="px-5 pt-1 text-xs text-muted">
                    Session <time dateTime={intraday.sessionDate}>{intraday.sessionDate}</time>
                    {quote && !quote.isMarketOpen ? ' · Market closed' : ''}
                  </p>
                  <CandleChart bars={intraday.candles} ticker={ticker} intraday />
                </>
              ) : (
                <p role="status" className="p-5 text-sm text-muted">
                  {problem || 'Fetching minute candles...'}
                </p>
              )}
            </>
          ) : bars.state === 'ready' && bars.data.length > 0 ? (
            <>
              {snapshot?.history.error && <p role="status" className="px-5 pt-3 text-xs text-down">{snapshot.history.error}</p>}
              <CandleChart bars={bars.data} ticker={ticker} />
            </>
          ) : (
            <div className="p-5">
              {bars.state === 'ready' ? <p className="text-sm text-muted">No candles in this period.</p>
                : <ResourceMessage result={bars} label="Price history" />}
            </div>
          )}
          <div className="border-t border-line px-5 py-3 text-xs text-muted">
            Chart by <a className="underline underline-offset-4" href="https://www.tradingview.com/">TradingView</a>
          </div>
        </section>

        <section aria-labelledby="signals" className="min-w-0 rounded-xl border border-line bg-panel p-4 sm:p-5">
          <h2 id="signals" className="font-semibold">Technical signals</h2>
          <p className="mt-1 text-xs text-muted">Calculated from completed daily candles, not the live price.</p>
          {signals.state === 'ready' ? (
            signals.data.signals.length ? (
              <ul className="mt-4 divide-y divide-line">
                {signals.data.signals.map((signal, index) => (
                  <li key={`${signal.type}-${signal.value}-${index}`} className="flex gap-3 py-3">
                    <span className={`shrink-0 font-mono ${signal.bullish === null ? 'text-muted' : signal.bullish ? 'text-up' : 'text-down'}`}
                      aria-label={signal.bullish === null ? 'Neutral' : signal.bullish ? 'Bullish' : 'Bearish'}>
                      {signal.icon}
                    </span>
                    <div>
                      <h3 className="text-sm font-medium">{signal.type}</h3>
                      <p className="mt-1 text-xs leading-relaxed text-muted">{signal.value}</p>
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="mt-4 text-sm text-muted">No signals for these candles.</p>
          ) : <ResourceMessage result={signals} label="Signals" />}
        </section>
      </div>
      <Research snapshot={snapshot} offline={!!connectionError} agentRun={agentRun} agentLog={agentLog.filter(line => line.source === 'debate')} agentError={agentError} onRunAgents={runAgents} />
      <DayTrader ticker={ticker} run={dayTrader} log={agentLog.filter(line => line.source === 'daytrader')} error={dayTraderError}
        ready={!!snapshot?.research && !!snapshot.intraday && !connectionError} onRun={runDayTrader} />
      <Chat ticker={ticker} mic={snapshot?.mic ?? instrument.mic} />
    </>
  )
}

export default App
