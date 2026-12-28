import { useEffect, useRef } from 'react'
import type { AgentLogEntry } from './marketData'
import { Chevron } from './ui'

export function DebugToggle({ checked, onChange }: { checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-sm text-soft">
      <input type="checkbox" checked={checked} onChange={event => onChange(event.target.checked)} className="size-4 accent-ink" />
      Debug
    </label>
  )
}

const clock = new Intl.DateTimeFormat('en-US', { timeStyle: 'medium', hour12: false })
const lineColor: Record<AgentLogEntry['kind'], string> = {
  info: 'text-ink', posts: 'text-muted', prompt: 'text-muted', thinking: 'text-thinking', answer: 'text-up', error: 'text-down',
}

// Matches "- 3 min ago [Bullish]: text", the way the C# service lists posts.
const taggedPost = /^(- \d+ min ago )\[(Bullish|Bearish)\](.*)$/

function Posts({ text }: { text: string }) {
  return (
    <ul className="mt-1 border-l border-line pl-3 text-ink">
      {text.split('\n').map((line, index) => {
        const [, age, tag, rest] = taggedPost.exec(line) ?? []
        return <li key={index} className="break-words">
          {tag ? <>{age}<span className={tag === 'Bullish' ? 'text-up' : 'text-down'}>[{tag}]</span>{rest}</> : line}
        </li>
      })}
    </ul>
  )
}

export function DebugLog({ log }: { log: AgentLogEntry[] }) {
  const box = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const lastTop = useRef(0)
  useEffect(() => {
    if (follow.current) box.current?.scrollTo({ top: box.current.scrollHeight })
  }, [log])
  return (
    <div ref={box} role="log" aria-label="Debug log" tabIndex={0}
      onScroll={({ currentTarget: view }) => {
        // Only scrolling up stops following. Being far from the bottom may just mean new lines arrived.
        if (view.scrollTop < lastTop.current) follow.current = false
        if (view.scrollHeight - view.scrollTop - view.clientHeight < 40) follow.current = true
        lastTop.current = view.scrollTop
      }}
      className="mt-3 h-96 overflow-y-auto rounded-lg border border-line bg-page p-3 font-mono text-xs leading-relaxed">
      {log.length === 0 && <p className="text-muted">$ Waiting for a run...</p>}
      {log.map(line => {
        const label = <>
          <span className="text-muted">{clock.format(new Date(line.at))}</span>{' '}
          <span className="font-medium text-ink">[{line.agent ?? 'System'}]</span>{' '}
          {line.kind !== 'info' && <span className={lineColor[line.kind]}>{line.kind}</span>}
        </>
        if (line.kind === 'posts') return <div key={line.id} className="mb-2">{label}<Posts text={line.text} /></div>
        return line.kind === 'prompt' ? (
          <details key={line.id} className="group mb-2">
            <summary><span className="flex items-center gap-1"><Chevron /><span>{label} <span className="text-muted">({line.text.length.toLocaleString('en-US')} characters)</span></span></span></summary>
            <p className="mt-1 ml-2 border-l border-line pl-3 break-words whitespace-pre-wrap text-muted">{line.text}</p>
          </details>
        ) : (
          <p key={line.id} className="mb-2 break-words whitespace-pre-wrap">{label} <span className={lineColor[line.kind]}>{line.text}</span></p>
        )
      })}
    </div>
  )
}
