import { useState } from 'react'
import { DebugLog, DebugToggle } from './DebugLog'
import { compact, marketTime, plain } from './format'
import type { AgentBoard, AgentLogEntry, AgentRun, Article, CompanyStats, Stance } from './marketData'
import { Button, Chevron, Panel } from './ui'

const stanceColor: Record<Stance, string> = { bullish: 'text-up', bearish: 'text-down', neutral: 'text-soft' }

export function Stats({ stats }: { stats: CompanyStats }) {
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
    <dl aria-label="Key stats" className="grid grid-cols-2 gap-x-6 gap-y-4 border-t border-line p-4 tabular-nums sm:grid-cols-4 sm:p-5">
      {items.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-muted">{label}</dt>
          <dd className="mt-1 text-sm">{value ?? '—'}</dd>
        </div>
      ))}
    </dl>
  )
}

export function AiDebate({ run, log, error, ready, onRun }: {
  run: AgentRun | null; log: AgentLogEntry[]; error: string; ready: boolean; onRun: () => void
}) {
  const [debug, setDebug] = useState(false)
  const running = run?.status === 'running'
  const votes = (stance: Stance) => run?.agents.filter(agent => agent.stance === stance).length ?? 0
  return (
    <Panel id="agents" title="AI debate" note="Six AI traders take a position, read each other, then vote. Up to 12 AI requests"
      actions={<>
        <DebugToggle checked={debug} onChange={setDebug} />
        <Button primary onClick={onRun} disabled={!ready || running}>{running ? 'Running...' : run ? 'Run again' : 'Run debate'}</Button>
      </>}>
      {debug && <DebugLog log={log} />}
      {error && <p role="alert" className="mt-3 text-sm text-down">{error}</p>}
      {run && (
        <>
          <p role="status" className="mt-4 text-sm text-soft">
            {running ? (
              run.round === 0 ? 'Waiting to start...' : run.round === 1 ? 'Round 1: taking positions...' : 'Round 2: answering each other...'
            ) : run.status === 'failed' ? (
              <span className="text-down">{run.error}</span>
            ) : run.consensus && (
              <>
                <strong className={`mr-3 text-2xl font-medium capitalize ${run.consensus === 'split' ? 'text-ink' : stanceColor[run.consensus]}`}>{run.consensus}</strong>
                {votes('bullish')} bullish, {votes('bearish')} bearish, {votes('neutral')} neutral
              </>
            )}
          </p>
          {run.agents.length > 0 && (
            <ul className="mt-4 grid gap-x-8 gap-y-5 md:grid-cols-2">
              {run.agents.map(agent => (
                <li key={agent.name} className="min-w-0 border-t border-line pt-3 text-sm">
                  <div className="flex items-baseline justify-between gap-3">
                    <h3 className="font-medium">{agent.name}</h3>
                    {agent.stance ? <span className={`shrink-0 capitalize ${stanceColor[agent.stance]}`}>{agent.stance}</span>
                      : <span className="shrink-0 text-muted">{agent.error ? 'Failed' : running ? 'Thinking...' : 'No vote'}</span>}
                  </div>
                  <p className="text-xs text-muted">{agent.style}</p>
                  {agent.stance && agent.firstStance !== agent.stance && (
                    <p className="mt-2">Changed from {agent.firstStance} after hearing the others</p>
                  )}
                  {agent.reason && <p className="mt-2 leading-relaxed break-words text-soft">{agent.reason}</p>}
                  {agent.error && <p className="mt-2 text-down">{agent.error}</p>}
                </li>
              ))}
            </ul>
          )}
          {run.finishedAt && (
            <p className="mt-4 text-xs text-muted">
              Ran <time dateTime={run.finishedAt}>{marketTime(run.finishedAt)}</time> at a price of {plain.format(run.price)}
            </p>
          )}
        </>
      )}
    </Panel>
  )
}

export function RuleVotes({ board, pending }: { board: AgentBoard | null; pending: string }) {
  return (
    <Panel id="votes" title="Rule-based votes" note="Ten trading styles scored by fixed formulas, not AI">
      {!board ? <p role="status" className="mt-3 text-sm text-soft">{pending}</p> : (
        <>
          <p className="mt-3 text-sm text-soft">
            <strong className={`font-medium capitalize ${stanceColor[board.consensus]}`}>{board.consensus}</strong> overall
            {' · '}{board.bullish} bullish, {board.bearish} bearish, {board.neutral} neutral
          </p>
          <ul className="mt-2 -mb-2 divide-y divide-line text-sm">
            {board.agents.map(agent => (
              <li key={agent.name}>
                <details className="group">
                  <summary className="flex h-10 items-center gap-2">
                    <Chevron />
                    <span className="min-w-0 flex-1 truncate">{agent.name}</span>
                    <span className={`shrink-0 capitalize ${stanceColor[agent.stance]}`}>{agent.stance}</span>
                  </summary>
                  <div className="space-y-2 pb-3 pl-6 text-xs leading-relaxed break-words text-soft">
                    <p>{agent.reason}</p>
                    <p className="text-ink">{agent.playbook}</p>
                    <p className="text-muted">{agent.horizon}</p>
                  </div>
                </details>
              </li>
            ))}
          </ul>
        </>
      )}
    </Panel>
  )
}

export function News({ articles, pending }: { articles: Article[] | null; pending: string }) {
  return (
    <Panel id="news" title="News" note="Checked about every 15 minutes">
      {!articles ? <p role="status" className="mt-3 text-sm text-soft">{pending}</p>
        : articles.length === 0 ? <p className="mt-3 text-sm text-soft">No recent stories found.</p> : (
          <ul className="mt-2 -mb-2 divide-y divide-line">
            {articles.map(article => (
              <li key={article.url} className="py-3">
                <a href={article.url} target="_blank" rel="noopener noreferrer" className="block text-sm break-words hover:underline">{article.title}</a>
                <p className="mt-1 text-xs text-muted">
                  {article.source}
                  {article.publishedAt && <> · <time dateTime={article.publishedAt}>{marketTime(article.publishedAt)}</time></>}
                </p>
              </li>
            ))}
          </ul>
        )}
    </Panel>
  )
}
