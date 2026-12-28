import { useState } from 'react'
import { DebugLog, DebugToggle } from './DebugLog'
import type { AgentBoard, AgentLogEntry, AgentRun, Article, CompanyStats, MarketSnapshot, Stance } from './marketData'

const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 })
const plain = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const newsTime = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/New_York' })
const stanceColor: Record<Stance, string> = { bullish: 'text-up', bearish: 'text-down', neutral: 'text-muted' }

export function StatsStrip({ stats }: { stats: CompanyStats }) {
  const range = stats.week52Low !== null && stats.week52High !== null
    ? `${plain.format(stats.week52Low)} – ${plain.format(stats.week52High)}` : null
  const items: [string, string | null][] = [
    ['Market cap', stats.marketCap && compact.format(stats.marketCap)],
    ['P/E', stats.pe && plain.format(stats.pe)],
    ['EPS', stats.eps && plain.format(stats.eps)],
    ['Beta', stats.beta && plain.format(stats.beta)],
    ['52-week range', range],
    ['Average volume', stats.averageVolume && compact.format(stats.averageVolume)],
    ['SMA 50', stats.sma50 && plain.format(stats.sma50)],
    ['SMA 200', stats.sma200 && plain.format(stats.sma200)],
  ].map(([label, value]) => [label as string, value ? String(value) : null])
  return (
    <dl aria-label="Key stats" className="mb-4 grid grid-cols-2 gap-x-6 gap-y-3 rounded-xl border border-line bg-panel p-4 tabular-nums sm:grid-cols-4 sm:px-5 xl:mb-6 xl:grid-cols-8">
      {items.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-muted">{label}</dt>
          <dd className="mt-0.5 text-sm font-medium">{value ?? '—'}</dd>
        </div>
      ))}
    </dl>
  )
}

function AiAgents({ run, log, error, ready, onRun }: {
  run: AgentRun | null; log: AgentLogEntry[]; error: string; ready: boolean; onRun: () => void
}) {
  const [debug, setDebug] = useState(false)
  const running = run?.status === 'running'
  const votes = (stance: Stance) => run?.agents.filter(agent => agent.stance === stance).length ?? 0
  return (
    <div className="mt-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">AI debate</h3>
        <div className="flex items-center gap-4">
          <DebugToggle checked={debug} onChange={setDebug} />
          <button type="button" onClick={onRun} disabled={!ready || running}
            className="rounded-lg bg-up px-3 py-1.5 text-sm font-semibold text-page hover:bg-up/85 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-up disabled:opacity-50">
            {running ? 'Running...' : run ? 'Run again' : 'Run AI agents'}
          </button>
        </div>
      </div>
      {debug && <DebugLog log={log} />}
      {!run && !error && (
        <p className="mt-2 text-sm text-muted">Six AI traders take a position, read each other's arguments, then vote. Uses up to 12 AI requests.</p>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-down">{error}</p>}
      {run && (
        <>
          <p role="status" className="mt-2 text-sm">
            {running ? (
              <span className="text-muted">{run.round === 0 ? 'Waiting to start...' : run.round === 1 ? 'Round 1: taking positions...' : 'Round 2: answering each other...'}</span>
            ) : run.status === 'failed' ? (
              <span className="text-down">{run.error}</span>
            ) : run.consensus && (
              <>
                <strong className={`capitalize ${run.consensus === 'split' ? '' : stanceColor[run.consensus]}`}>{run.consensus}</strong>
                <span className="text-muted"> · {votes('bullish')} bullish, {votes('bearish')} bearish, {votes('neutral')} neutral</span>
              </>
            )}
          </p>
          {run.agents.length > 0 && (
            <ul className="mt-2 divide-y divide-line">
              {run.agents.map(agent => (
                <li key={agent.name} className="py-2.5">
                  <div className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="font-medium">{agent.name} <span className="text-xs font-normal text-muted">{agent.style}</span></span>
                    {agent.stance ? (
                      <span className={`shrink-0 ${stanceColor[agent.stance]}`}>
                        <span className="capitalize">{agent.stance}</span> <span className="tabular-nums">{agent.confidence}%</span>
                      </span>
                    ) : <span className="shrink-0 text-muted">{agent.error ? 'Failed' : running ? 'Thinking...' : 'No vote'}</span>}
                  </div>
                  {agent.stance && agent.firstStance !== agent.stance && (
                    <p className="mt-1 text-xs text-ink">Changed from {agent.firstStance} after hearing the others</p>
                  )}
                  {agent.reason && <p className="mt-1 text-xs leading-relaxed break-words text-muted">{agent.reason}</p>}
                  {agent.error && <p className="mt-1 text-xs text-down">{agent.error}</p>}
                </li>
              ))}
            </ul>
          )}
          {run.finishedAt && (
            <p className="mt-1 text-xs text-muted">
              Ran <time dateTime={run.finishedAt}>{newsTime.format(new Date(run.finishedAt))} ET</time> at a price of {plain.format(run.price)}
            </p>
          )}
        </>
      )}
    </div>
  )
}

function RuleAgents({ board }: { board: AgentBoard }) {
  return (
    <>
      <p className="mt-2 text-sm">
        <strong className={`capitalize ${stanceColor[board.consensus]}`}>{board.consensus}</strong>
        <span className="text-muted"> overall · {board.bullish} bullish, {board.bearish} bearish, {board.neutral} neutral</span>
      </p>
      <ul className="mt-2 divide-y divide-line">
        {board.agents.map(agent => (
          <li key={agent.name}>
            <details className="group py-2.5">
              <summary className="flex cursor-pointer items-baseline justify-between gap-3 text-sm focus-visible:outline-2 focus-visible:outline-up">
                <span className="flex items-baseline gap-2 font-medium">
                  <span aria-hidden="true" className="text-muted transition-transform group-open:rotate-90">›</span>{agent.name}
                </span>
                <span className={`shrink-0 ${stanceColor[agent.stance]}`}>
                  <span className="capitalize">{agent.stance}</span> <span className="tabular-nums">{agent.confidence}%</span>
                </span>
              </summary>
              <div className="mt-2 space-y-2 text-xs leading-relaxed break-words text-muted">
                <p>{agent.reason}</p>
                <p className="text-ink">{agent.playbook}</p>
                <p>{agent.horizon}</p>
              </div>
            </details>
          </li>
        ))}
      </ul>
    </>
  )
}

function News({ articles }: { articles: Article[] }) {
  if (articles.length === 0) return <p className="mt-4 text-sm text-muted">No recent stories found.</p>
  return (
    <ul className="mt-2 divide-y divide-line">
      {articles.map(article => (
        <li key={article.url} className="py-2.5">
          <a href={article.url} target="_blank" rel="noopener noreferrer"
            className="text-sm font-medium break-words hover:underline focus-visible:outline-2 focus-visible:outline-up">{article.title}</a>
          <p className="mt-1 text-xs text-muted">
            {article.source}
            {article.publishedAt && <> · <time dateTime={article.publishedAt}>{newsTime.format(new Date(article.publishedAt))} ET</time></>}
          </p>
        </li>
      ))}
    </ul>
  )
}

export function Research({ snapshot, offline, agentRun, agentLog, agentError, onRunAgents }: {
  snapshot: MarketSnapshot | null; offline: boolean; agentRun: AgentRun | null; agentLog: AgentLogEntry[]
  agentError: string; onRunAgents: () => void
}) {
  const research = snapshot?.research
  const pending = research ? research.error ?? 'Unavailable right now.'
    : snapshot?.error && !snapshot.quote ? snapshot.error : 'Loading...'
  return (
    <div className="mt-4 grid items-start gap-4 md:grid-cols-2 xl:mt-6 xl:gap-6">
      <section aria-labelledby="agents" className="min-w-0 rounded-xl border border-line bg-panel p-4 sm:p-5">
        <h2 id="agents" className="font-semibold">Agent positions</h2>
        <p className="mt-1 text-xs text-muted">Not financial advice.</p>
        <AiAgents run={agentRun} log={agentLog} error={agentError} ready={!!research && !offline} onRun={onRunAgents} />
        <div className="mt-5 border-t border-line pt-4">
          <h3 className="text-sm font-semibold">Rule-based votes</h3>
          <p className="mt-1 text-xs text-muted">Ten trading styles scored by fixed formulas, not AI.</p>
          {research?.agents ? <RuleAgents board={research.agents} />
            : <p role="status" className="mt-2 text-sm text-muted">{pending}</p>}
        </div>
      </section>
      <section aria-labelledby="news" className="min-w-0 rounded-xl border border-line bg-panel p-4 sm:p-5">
        <h2 id="news" className="font-semibold">News</h2>
        <p className="mt-1 text-xs text-muted">Checked about every 15 minutes.</p>
        {research?.news ? <News articles={research.news} />
          : <p role="status" className="mt-4 text-sm text-muted">{pending}</p>}
      </section>
    </div>
  )
}
