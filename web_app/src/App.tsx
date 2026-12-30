import { useEffect, useState } from 'react'
import { CandleChart } from './CandleChart'
import { Chat } from './Chat'
import { DayTrader } from './DayTrader'
import { marketTime, plain, signed } from './format'
import { getMarketData, instrumentKey, parseInstrument, type Instrument, type MarketData, type MarketSnapshot, type Quote } from './marketData'
import { AiDebate, News, RuleVotes, Stats } from './Research'
import { Search } from './Search'
import { Swarm } from './Swarm'
import { Panel } from './ui'
import { useMarketFeed } from './useMarketFeed'

type Resource<T> = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; data: T }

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

function ResourceMessage({ result, label }: { result: Resource<unknown>; label: string }) {
  if (result.state === 'ready') return null
  return (
    <p className="mt-3 text-sm text-soft" role="status">
      {result.state === 'loading' ? `Loading ${label.toLowerCase()}...`
        : `${label} unavailable. ${result.message}`}
    </p>
  )
}

function App() {
  const [instrument, setInstrument] = useState(() =>
    parseInstrument(new URLSearchParams(location.search).get('ticker') ?? ''))

  function open(next: Instrument) {
    setInstrument(next)
    history.replaceState(null, '', `?${new URLSearchParams({ ticker: instrumentKey(next) })}`)
  }

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-screen-2xl flex-col px-4 md:px-6 xl:px-8">
      <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-4">
        <div className="flex items-center gap-2 font-medium">
          <picture>
            <source srcSet="/logo.svg" media="(prefers-reduced-motion: reduce)" />
            <img src="/logo-animated.svg" alt="" className="size-8" />
          </picture>
          <span className="font-display text-xl">TradeWatch</span>
        </div>
        {instrument && <div className="w-full sm:w-96"><Search instrument={instrument} onSearch={open} /></div>}
      </header>
      <main className="flex-1">
        {instrument ? <Dashboard key={instrumentKey(instrument)} instrument={instrument} /> : (
          <div className="mx-auto max-w-xl py-24 md:py-40">
            <h1 className="font-display text-4xl font-medium text-balance">Look up a stock before you trade it</h1>
            <p className="mt-3 mb-6 text-soft">See its price, signals and news, then have AI agents argue for and against it.</p>
            <Search instrument={null} onSearch={open} />
          </div>
        )}
      </main>
      <footer className="py-8 text-xs text-muted">
        Not financial advice. AI can be wrong, and Yahoo Finance data may be delayed.
      </footer>
    </div>
  )
}

/** The dotted line is the chart's last-price line, carried up to the price itself. */
function PriceLine({ quote }: { quote: Quote }) {
  const direction = (quote.changePct ?? 0) >= 0 ? 'text-up' : 'text-down'
  return (
    <div aria-label="Latest quote" role="group" className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 tabular-nums">
      <p className="flex flex-wrap items-baseline gap-x-3">
        <strong className="font-display text-4xl font-medium sm:text-5xl">{plain.format(quote.price)}</strong>
        <span className="text-sm text-muted">{quote.currency}</span>
      </p>
      {quote.change !== null && quote.changePct !== null && (
        <p className="text-sm text-muted">
          <span className={direction}>{signed.format(quote.change)} ({signed.format(quote.changePct)}%)</span> vs previous close
        </p>
      )}
      <span aria-hidden="true" className="hidden min-w-8 flex-1 border-t border-dotted border-muted xl:block" />
      <p className="text-sm text-soft">
        {quote.isMarketOpen ? 'Market open' : 'Market closed'} · <time dateTime={quote.asOf}>{marketTime(quote.asOf)}</time>
      </p>
    </div>
  )
}

function Dashboard({ instrument }: { instrument: Instrument }) {
  const { ticker } = instrument
  const {
    snapshot, connectionError, agentLog, agentRun, agentError, runAgents,
    dayTrader, dayTraderError, runDayTrader, swarm, swarmError, runSwarm,
  } = useMarketFeed(instrument)
  const quote = snapshot?.quote
  const intraday = snapshot?.intraday
  const research = snapshot?.research
  const problem = connectionError || snapshot?.error
  const bars = useDailyData('bars', ticker, snapshot)
  const signals = useDailyData('signals', ticker, snapshot)
  const [chartMode, setChartMode] = useState<'history' | 'today'>('history')
  const pending = research ? research.error ?? 'Unavailable right now.'
    : snapshot?.error && !quote ? snapshot.error : 'Loading...'

  return (
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem] xl:grid-cols-[minmax(0,1fr)_26rem] xl:gap-6">
      <div className="grid min-w-0 gap-4 xl:gap-6">
        <section aria-labelledby="instrument" className="min-w-0 rounded-xl border border-line bg-panel">
          <div className="p-4 sm:p-5">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h1 id="instrument" className="font-display text-xl font-medium break-all">{ticker}</h1>
              <p className="text-sm text-soft">
                {[quote?.name, quote?.exchange, snapshot?.mic].filter(Boolean).join(' · ') || (problem ? 'Exchange unknown' : 'Finding the exchange...')}
              </p>
            </div>
            {quote ? <PriceLine quote={quote} />
              : <p className="mt-4 text-sm text-soft" role="status">{problem || 'Fetching the latest price...'}</p>}
            {quote && problem && <p className="mt-2 text-sm text-down" role="status">Not updating: {problem}</p>}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 px-4 pb-3 sm:px-5">
            <div className="flex gap-1 text-sm" aria-label="Chart range" role="group">
              {([['history', '3 months'], ['today', 'Today']] as const).map(([mode, label]) => (
                <button key={mode} type="button" aria-pressed={chartMode === mode} onClick={() => setChartMode(mode)}
                  className="h-8 rounded-lg px-3 text-muted transition-colors duration-150 hover:text-ink aria-pressed:bg-raised aria-pressed:text-ink">{label}</button>
              ))}
            </div>
            <p className="text-xs text-muted">
              {chartMode === 'today' ? <>{intraday && <><time dateTime={intraday.sessionDate}>{intraday.sessionDate}</time> · </>}1-minute candles, UTC</> : 'Daily candles'}
              {' · '}Chart by <a className="underline underline-offset-4 hover:text-ink" href="https://www.tradingview.com/">TradingView</a>
            </p>
          </div>
          {snapshot?.history.error && chartMode === 'history' && bars.state === 'ready' && (
            <p role="status" className="px-4 pb-3 text-xs text-down sm:px-5">{snapshot.history.error}</p>
          )}
          <div className="h-80 md:h-[clamp(24rem,52vh,40rem)]">
            {chartMode === 'today' ? (
              intraday ? <CandleChart bars={intraday.candles} ticker={ticker} intraday />
                : <p role="status" className="px-4 pt-3 text-sm text-soft sm:px-5">{problem || 'Fetching minute candles...'}</p>
            ) : bars.state === 'ready' && bars.data.length > 0 ? <CandleChart bars={bars.data} ticker={ticker} /> : (
              <div className="px-4 sm:px-5">
                {bars.state === 'ready' ? <p className="text-sm text-soft">No candles in this period.</p>
                  : <ResourceMessage result={bars} label="Price history" />}
              </div>
            )}
          </div>
          {research?.stats && <Stats stats={research.stats} />}
        </section>

        <AiDebate run={agentRun} log={agentLog.filter(line => line.source === 'debate')} error={agentError}
          ready={!!research && !connectionError} onRun={runAgents} />
        <Swarm run={swarm} log={agentLog.filter(line => line.source === 'swarm')} error={swarmError}
          ready={!!research && !connectionError} onRun={runSwarm} />
        <DayTrader ticker={ticker} run={dayTrader} log={agentLog.filter(line => line.source === 'daytrader')} error={dayTraderError}
          ready={!!research && !!intraday && !connectionError} onRun={runDayTrader} />
        <Chat ticker={ticker} mic={snapshot?.mic ?? instrument.mic} />
      </div>

      <div className="grid min-w-0 gap-4 xl:gap-6">
        <Panel id="signals" title="Technical signals" note="From completed daily candles, not the live price">
          {signals.state !== 'ready' ? <ResourceMessage result={signals} label="Signals" />
            : signals.data.signals.length === 0 ? <p className="mt-3 text-sm text-soft">No signals for these candles.</p> : (
              <ul className="mt-2 -mb-2 divide-y divide-line">
                {signals.data.signals.map((signal, index) => (
                  <li key={`${signal.type}-${signal.value}-${index}`} className="flex gap-2 py-3 text-sm">
                    <span className={`w-4 shrink-0 text-center ${signal.bullish === null ? 'text-muted' : signal.bullish ? 'text-up' : 'text-down'}`}
                      role="img" aria-label={signal.bullish === null ? 'Neutral' : signal.bullish ? 'Bullish' : 'Bearish'}>
                      {signal.bullish === null ? '–' : signal.bullish ? '↑' : '↓'}
                    </span>
                    <div className="min-w-0">
                      <h3>{signal.type}</h3>
                      <p className="mt-1 text-xs text-muted">{signal.value}</p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
        </Panel>
        <RuleVotes board={research?.agents ?? null} pending={pending} />
        <News articles={research?.news ?? null} pending={pending} />
      </div>
    </div>
  )
}

export default App
