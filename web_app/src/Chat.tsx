import { HubConnectionBuilder, type HubConnection, type ISubscription } from '@microsoft/signalr'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Panel } from './ui'

type Turn = { role: 'user' | 'assistant'; text: string }
type Chunk = { text: string | null; error: string | null }

const maxTurns = 16
const suggestions = ['Summarize this chart', 'What are the key levels?', 'What could be moving it?']

export function Chat({ ticker, mic }: { ticker: string; mic: string | null }) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const connection = useRef<HubConnection>(null)
  const answer = useRef<ISubscription<Chunk>>(null)
  const log = useRef<HTMLDivElement>(null)

  useEffect(() => () => {
    answer.current?.dispose()
    void connection.current?.stop()
    connection.current = null
  }, [])

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight })
  }, [turns, error])

  function finish(message = '') {
    answer.current = null
    setBusy(false)
    setError(message)
  }

  async function ask(question: string) {
    const text = question.trim()
    if (!text || busy) return
    // A question that failed has no answer after it, so leave it out of the next request.
    const answered = turns.filter((turn, i) => turn.role === 'assistant' || turns[i + 1]?.role === 'assistant')
    const next: Turn[] = [...answered, { role: 'user', text }]
    setTurns(next)
    setDraft('')
    setError('')
    setBusy(true)

    const hub = connection.current ??= new HubConnectionBuilder().withUrl('/hubs/chat').build()
    try {
      if (hub.state === 'Disconnected') await hub.start()
    } catch {
      if (connection.current === hub) finish('The chat service is offline. Try again in a moment.')
      return
    }
    if (connection.current !== hub) return

    let reply = ''
    answer.current = hub.stream<Chunk>('Ask', ticker, mic, next.slice(-maxTurns)).subscribe({
      next: chunk => {
        if (chunk.error) return finish(chunk.error)
        reply += chunk.text ?? ''
        setTurns([...next, { role: 'assistant', text: reply }])
      },
      complete: () => {
        if (answer.current) finish()
      },
      error: () => {
        if (answer.current) finish('The answer was interrupted. Try again.')
      },
    })
  }

  function stop() {
    answer.current?.dispose()
    finish()
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void ask(draft)
  }

  const waiting = busy && turns.at(-1)?.role === 'user'

  return (
    <Panel id="chat" title={`Ask about ${ticker}`} note="Answers use this page's price, charts, signals, stats and headlines">
      {turns.length === 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {suggestions.map(suggestion => <Button key={suggestion} onClick={() => void ask(suggestion)}>{suggestion}</Button>)}
        </div>
      )}
      <div ref={log} role="log" aria-busy={busy} className="mt-4 max-h-96 space-y-4 overflow-y-auto empty:hidden">
        {turns.map((turn, index) => (
          <div key={index} className={turn.role === 'user' ? 'flex justify-end' : ''}>
            <p className={`text-sm leading-relaxed break-words whitespace-pre-wrap ${turn.role === 'user' ? 'max-w-[85%] rounded-lg bg-raised px-3 py-2' : 'max-w-prose'}`}>
              <span className="sr-only">{turn.role === 'user' ? 'You: ' : 'Assistant: '}</span>{turn.text}
            </p>
          </div>
        ))}
        {waiting && <p className="text-sm text-soft">Thinking...</p>}
        {error && <p role="alert" className="text-sm text-down">{error}</p>}
      </div>
      <form onSubmit={submit} className="mt-4 flex gap-2">
        <label className="sr-only" htmlFor="chat-question">Your question</label>
        <input id="chat-question" value={draft} maxLength={2000} autoComplete="off" placeholder="Your question"
          onChange={event => setDraft(event.target.value)}
          className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-page px-3 text-sm placeholder:text-muted" />
        {busy ? <Button onClick={stop}>Stop</Button> : <Button type="submit" disabled={!draft.trim()}>Ask</Button>}
      </form>
    </Panel>
  )
}
