import { useState } from 'react'
import { DebugLog, DebugToggle } from './DebugLog'
import { marketTime, plain } from './format'
import type { AgentLogEntry, CrowdMood, DayTraderRun } from './marketData'
import { Button, Chevron, Panel } from './ui'

const time = new Intl.DateTimeFormat('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York' })
const decisions = {
  long: { label: 'Long', color: 'text-up' }, short: { label: 'Short', color: 'text-down' }, none: { label: 'No trade', color: 'text-ink' },
}
const agreements = {
  agree: 'The crowd and the chart agree', conflict: 'The crowd and the chart disagree', unclear: 'No clear link between the crowd and the chart',
}

function Crowd({ mood, ticker }: { mood: CrowdMood; ticker: string }) {
  const tagged = mood.bullish + mood.bearish
  return (
    <div>
      {tagged > 0 && (
        <>
          <svg aria-hidden="true" viewBox={`0 0 ${tagged} 1`} preserveAspectRatio="none" className="h-2 w-full rounded-full">
            <rect width={mood.bullish} height="1" className="fill-up" />
            <rect x={mood.bullish} width={mood.bearish} height="1" className="fill-down" />
          </svg>
          <p className="mt-2 text-sm">
            <span className="text-up">{mood.bullish} bullish</span><span className="text-muted"> · </span>
            <span className="text-down">{mood.bearish} bearish</span><span className="text-soft"> people, by their own tags</span>
          </p>
        </>
      )}
      <p className="mt-1 text-xs text-muted">
        {mood.kept === 0 ? 'No usable posts in the last 24 hours.' : (
          <>{mood.kept} posts from {mood.people} people, {mood.from && time.format(new Date(mood.from))} to {mood.to && time.format(new Date(mood.to))} ET. </>
        )}
        {' '}{mood.read - mood.kept} spam, empty or old posts removed.{' '}
        <a className="underline underline-offset-4" href={`https://stocktwits.com/symbol/${encodeURIComponent(ticker)}`} target="_blank" rel="noopener noreferrer">StockTwits</a>
      </p>
    </div>
  )
}

export function DayTrader({ ticker, run, log, error, ready, onRun }: {
  ticker: string; run: DayTraderRun | null; log: AgentLogEntry[]; error: string; ready: boolean; onRun: (posts: string) => void
}) {
  const [debug, setDebug] = useState(false)
  const [posts, setPosts] = useState('')
  const running = run?.status === 'running'
  const plan = run?.plan
  return (
    <Panel id="day-trader" title="Day trader" note="One AI agent that reads what people post, then checks it against today's chart"
      actions={<>
        <DebugToggle checked={debug} onChange={setDebug} />
        <Button primary onClick={() => onRun(posts)} disabled={!ready || running}>{running ? 'Reading...' : run ? 'Run again' : 'Run day trader'}</Button>
      </>}>
      <details className="group mt-3 text-sm">
        <summary className="inline-flex h-8 items-center gap-2 text-soft hover:text-ink"><Chevron />Add posts from X</summary>
        <label htmlFor="pasted-posts" className="sr-only">Posts from X</label>
        <textarea id="pasted-posts" value={posts} onChange={event => setPosts(event.target.value)} maxLength={6000} rows={4}
          placeholder="Paste tweets here. They're used for the next run and aren't saved."
          className="mt-2 w-full rounded-lg border border-line bg-page px-3 py-2 placeholder:text-muted" />
      </details>

      {debug && <DebugLog log={log} />}
      {error && <p role="alert" className="mt-3 text-sm text-down">{error}</p>}
      {running && <p role="status" className="mt-3 text-sm text-soft">{run.crowd ? 'Checking the crowd against the chart...' : 'Reading posts...'}</p>}
      {run?.status === 'failed' && <p role="status" className="mt-3 text-sm text-down">{run.error}</p>}

      {run && (run.crowd || plan) && (
        <div className="mt-4 grid gap-6 md:grid-cols-2 xl:gap-8">
          <div className="min-w-0 space-y-3">
            <h3 className="text-sm font-medium">The crowd</h3>
            {run.crowd && <Crowd mood={run.crowd} ticker={ticker} />}
            {plan && <p className="text-sm leading-relaxed break-words">{plan.crowdSummary}</p>}
            {run.usedPastedPosts && <p className="text-xs text-muted">Includes the posts you pasted.</p>}
          </div>
          {plan && (
            <div className="min-w-0 space-y-3">
              <h3 className="text-sm font-medium">{run.isMarketOpen ? 'The plan' : 'Plan for the next open'}</h3>
              <p className="flex flex-wrap items-baseline gap-x-3">
                <strong className={`text-2xl font-medium ${decisions[plan.decision].color}`}>{decisions[plan.decision].label}</strong>
                <span className="text-sm text-soft">{agreements[plan.agreement]}</span>
              </p>
              {plan.entry !== null && plan.stop !== null && plan.target !== null && (
                <dl className="grid grid-cols-2 gap-x-6 gap-y-2 tabular-nums sm:grid-cols-4">
                  {[['Entry', plain.format(plan.entry)], ['Stop', plain.format(plan.stop)], ['Target', plain.format(plan.target)],
                    ['Reward / risk', `${plan.rewardToRisk?.toFixed(1)}×`]].map(([label, value]) => (
                    <div key={label}>
                      <dt className="text-xs text-muted">{label}</dt>
                      <dd className="mt-1">{value}</dd>
                    </div>
                  ))}
                </dl>
              )}
              <p className="text-sm leading-relaxed break-words">{plan.reason}</p>
              <p className="text-sm leading-relaxed break-words text-soft">{plan.chartSummary}</p>
              <p className="text-sm leading-relaxed break-words text-soft"><span className="text-ink">Wrong if:</span> {plan.provesWrong}</p>
            </div>
          )}
        </div>
      )}
      {run?.finishedAt && (
        <p className="mt-4 text-xs text-muted">Ran {marketTime(run.finishedAt)} with the price at {plain.format(run.price)}. Day-trading plans go stale within minutes.</p>
      )}
    </Panel>
  )
}
