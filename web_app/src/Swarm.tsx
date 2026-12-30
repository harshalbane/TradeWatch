import { Fragment, useState } from 'react'
import { DebugLog, DebugToggle } from './DebugLog'
import { marketTime, plain, stanceColor } from './format'
import type { AgentLogEntry, SwarmInvestor, SwarmPost, SwarmRun } from './marketData'
import { Button, Chevron, Panel } from './ui'

const positions = { owns: 'Owns it', none: 'No position', short: 'Betting against it' }

function Mood({ round }: { round: SwarmRun['rounds'][number] }) {
  const { bullish, neutral, bearish } = round
  return (
    <li>
      <p className="text-sm text-soft">Round {round.number}</p>
      <svg aria-hidden="true" viewBox={`0 0 ${bullish + neutral + bearish} 1`} preserveAspectRatio="none" className="mt-2 h-2 w-full rounded-full">
        <rect width={bullish} height="1" className="fill-up" />
        <rect x={bullish} width={neutral} height="1" className="fill-muted" />
        <rect x={bullish + neutral} width={bearish} height="1" className="fill-down" />
      </svg>
      <p className="mt-2 text-sm text-muted">
        <span className="text-up">{bullish} bullish</span> · {neutral} neutral · <span className="text-down">{bearish} bearish</span>
      </p>
      {round.problem && <p className="mt-1 text-xs text-down">{round.problem}</p>}
    </li>
  )
}

function ChangedMinds({ investors, posts }: { investors: SwarmInvestor[]; posts: SwarmPost[] }) {
  const changed = investors.filter(investor => investor.stance !== investor.firstStance)
  if (changed.length === 0) return <p className="mt-2 text-sm text-soft">Nobody ended up with a different view.</p>
  return (
    <ul className="mt-2 space-y-2 text-sm">
      {changed.map(({ id, name, firstStance, stance }) => {
        const reason = posts.findLast(post => post.convinced.includes(id))
        return (
          <li key={id}>
            {name} went from {firstStance} to <span className={stance ? stanceColor[stance] : ''}>{stance}</span>
            {reason && <span className="text-soft"> after reading {investors[reason.investor].name}</span>}
          </li>
        )
      })}
    </ul>
  )
}

function Feed({ investors, posts }: { investors: SwarmInvestor[]; posts: SwarmPost[] }) {
  return (
    <ol tabIndex={0} aria-label="Simulated posts" className="max-h-[36rem] overflow-y-auto rounded-lg border border-line bg-page px-4 text-sm">
      {posts.map((post, index) => {
        const author = investors[post.investor]
        const parent = post.replyTo === null ? null : posts[post.replyTo]
        return (
          <Fragment key={post.id}>
            {post.round !== posts[index - 1]?.round && <li className="pt-4 text-xs text-muted">Round {post.round}</li>}
            <li className="border-b border-line py-3 last:border-b-0">
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-medium">{author.name}</span>
                <span className="text-xs text-muted">{author.kind}</span>
              </p>
              {parent && (
                <p className="mt-1 truncate border-l border-line pl-2 text-xs text-muted">{investors[parent.investor].name}: {parent.text}</p>
              )}
              <p className="mt-1 leading-relaxed break-words">{post.text}</p>
              {(post.likes > 0 || post.convinced.length > 0) && (
                <p className="mt-1 text-xs text-muted">
                  {[post.likes > 0 && `${post.likes} ${post.likes === 1 ? 'like' : 'likes'}`,
                    post.convinced.length > 0 && `Changed the mind of ${post.convinced.map(id => investors[id].name).join(', ')}`,
                  ].filter(Boolean).join(' · ')}
                </p>
              )}
            </li>
          </Fragment>
        )
      })}
    </ol>
  )
}

export function Swarm({ run, log, error, ready, onRun }: {
  run: SwarmRun | null; log: AgentLogEntry[]; error: string; ready: boolean; onRun: () => void
}) {
  const [debug, setDebug] = useState(false)
  const running = run?.status === 'running'
  return (
    <Panel id="swarm" title="Crowd simulation" note="Made-up investors, all played by AI, react to the news and to each other"
      actions={<>
        <DebugToggle checked={debug} onChange={setDebug} />
        <Button primary onClick={onRun} disabled={!ready || running}>{running ? 'Simulating...' : run ? 'Run again' : 'Run simulation'}</Button>
      </>}>
      {debug && <DebugLog log={log} />}
      {error && <p role="alert" className="mt-3 text-sm text-down">{error}</p>}
      {running && (
        <p role="status" className="mt-3 text-sm text-soft">
          {run.investors.length === 0 ? 'Making up the investors...'
            : `Round ${Math.min(run.rounds.length + 1, run.totalRounds)} of ${run.totalRounds}: people are reading and posting...`}
        </p>
      )}
      {run?.status === 'failed' && <p role="status" className="mt-3 text-sm text-down">{run.error}</p>}

      {run && run.investors.length > 0 && (
        <div className="mt-4 grid gap-6 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] xl:gap-8">
          <div className="min-w-0 space-y-6">
            {run.rounds.length > 0 && (
              <div>
                <h3 className="text-sm font-medium">How the mood moved</h3>
                <ol className="mt-3 space-y-4">{run.rounds.map(round => <Mood key={round.number} round={round} />)}</ol>
              </div>
            )}
            {run.status === 'done' && (
              <div>
                <h3 className="text-sm font-medium">Who changed their mind</h3>
                <ChangedMinds investors={run.investors} posts={run.posts} />
              </div>
            )}
            <details className="group text-sm">
              <summary className="inline-flex h-8 items-center gap-2 text-soft hover:text-ink"><Chevron />Meet the {run.investors.length} investors</summary>
              <ul className="mt-1 divide-y divide-line">
                {run.investors.map(investor => (
                  <li key={investor.id} className="py-3">
                    <p className="flex items-baseline justify-between gap-3">
                      <span className="min-w-0">{investor.name}, <span className="text-soft">{investor.kind}</span></span>
                      {investor.stance && <span className={`shrink-0 ${stanceColor[investor.stance]}`}>{investor.stance}</span>}
                    </p>
                    <p className="mt-1 text-xs leading-relaxed break-words text-muted">
                      {positions[investor.position]}. {investor.background} Swayed by: {investor.openTo}
                    </p>
                  </li>
                ))}
              </ul>
            </details>
          </div>
          {run.posts.length > 0 && <Feed investors={run.investors} posts={run.posts} />}
        </div>
      )}
      {run && run.investors.length > 0 && (
        <p className="mt-4 text-xs text-muted">
          The people and their posts are fiction and can get facts wrong. Each run makes up new people, so the mood can come out
          differently. It shows how arguments spread, not where the price will go.
          {run.finishedAt && <> Ran {marketTime(run.finishedAt)} with the price at {plain.format(run.price)}.</>}
        </p>
      )}
    </Panel>
  )
}
