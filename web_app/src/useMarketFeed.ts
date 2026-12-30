import { HubConnectionBuilder, type HubConnection } from '@microsoft/signalr'
import { useEffect, useRef, useState } from 'react'
import type { AgentLogEntry, AgentRun, DayTraderRun, Instrument, MarketSnapshot, SwarmRun } from './marketData'

// A newer run replaces the old log, and lines stay in order even if they arrive twice.
function addLine(log: AgentLogEntry[], entry: AgentLogEntry) {
  const others = log.filter(line => line.source !== entry.source)
  const own = log.filter(line => line.source === entry.source)
  if (own.length > 0 && own[0].run !== entry.run) return entry.run > own[0].run ? [...others, entry] : log
  if (own.some(line => line.id === entry.id)) return log
  return [...others, ...[...own, entry].sort((a, b) => a.id - b.id)]
}

export function useMarketFeed({ ticker, mic }: Instrument) {
  const [snapshot, setSnapshot] = useState<MarketSnapshot | null>(null)
  const [connectionError, setConnectionError] = useState('')
  const [agentRun, setAgentRun] = useState<AgentRun | null>(null)
  const [agentLog, setAgentLog] = useState<AgentLogEntry[]>([])
  const [agentError, setAgentError] = useState('')
  const [dayTrader, setDayTrader] = useState<DayTraderRun | null>(null)
  const [dayTraderError, setDayTraderError] = useState('')
  const [swarm, setSwarm] = useState<SwarmRun | null>(null)
  const [swarmError, setSwarmError] = useState('')
  const active = useRef<HubConnection>(null)
  useEffect(() => {
    const connection = new HubConnectionBuilder().withUrl('/hubs/quotes')
      .withAutomaticReconnect({ nextRetryDelayInMilliseconds: ({ previousRetryCount }) => Math.min(1000 * 2 ** previousRetryCount, 10_000) })
      .build()
    active.current = connection
    let disposed = false
    let runEvents = 0
    let dayTraderEvents = 0
    let swarmEvents = 0
    let retry: ReturnType<typeof setTimeout> | undefined
    let events = 0

    async function watch() {
      const before = events
      const current = await connection.invoke<MarketSnapshot>('Watch', ticker, mic)
      if (disposed) return
      setConnectionError('')
      if (before === events) setSnapshot(current)
      const runsBefore = runEvents
      const run = await connection.invoke<AgentRun | null>('GetAgentRun')
      if (!disposed && runsBefore === runEvents) setAgentRun(run)
      const dayTraderBefore = dayTraderEvents
      const latest = await connection.invoke<DayTraderRun | null>('GetDayTraderRun')
      if (!disposed && dayTraderBefore === dayTraderEvents) setDayTrader(latest)
      const swarmBefore = swarmEvents
      const latestSwarm = await connection.invoke<SwarmRun | null>('GetSwarmRun')
      if (!disposed && swarmBefore === swarmEvents) setSwarm(latestSwarm)
      const log = await connection.invoke<AgentLogEntry[]>('GetAgentLog')
      // Lines can arrive while the full log is on its way, so merge instead of replacing.
      if (!disposed) setAgentLog(current => log.reduce(addLine, current))
    }

    async function connect() {
      try {
        await connection.start()
        if (!disposed) await watch()
      } catch {
        if (disposed) return
        setConnectionError('Live service is offline. Retrying...')
        if (connection.state === 'Disconnected') retry = setTimeout(connect, 3000)
      }
    }

    connection.on('SnapshotUpdated', (update: MarketSnapshot) => {
      events++
      if (!disposed) setSnapshot(update)
    })
    connection.on('AgentRunUpdated', (run: AgentRun) => {
      runEvents++
      if (!disposed) setAgentRun(run)
    })
    connection.on('DayTraderUpdated', (run: DayTraderRun) => {
      dayTraderEvents++
      if (!disposed) setDayTrader(run)
    })
    connection.on('SwarmUpdated', (run: SwarmRun) => {
      swarmEvents++
      if (!disposed) setSwarm(run)
    })
    connection.on('AgentLogAdded', (entry: AgentLogEntry) => {
      if (!disposed) setAgentLog(current => addLine(current, entry))
    })
    connection.onreconnecting(() => {
      if (!disposed) setConnectionError('Live service is offline. Retrying...')
    })
    connection.onreconnected(() => {
      watch().catch(() => {
        if (!disposed) setConnectionError('Could not resume live updates. Refresh the page.')
      })
    })
    // Deferring lets React's development remount cancel before a connection opens.
    retry = setTimeout(connect)

    return () => {
      disposed = true
      clearTimeout(retry)
      void connection.stop()
    }
  }, [ticker, mic])

  // Progress may arrive before the reply, so the reply only fills in a run we haven't heard about.
  async function start<T extends { startedAt: string }>(
    method: string, args: unknown[], setRun: (update: (current: T | null) => T) => void, setError: (message: string) => void,
  ) {
    setError('')
    try {
      const run = await active.current?.invoke<T>(method, ...args)
      if (run) setRun(current => current?.startedAt === run.startedAt ? current : run)
    } catch (error) {
      const message = error instanceof Error ? error.message.split('HubException: ')[1] : undefined
      setError(message ?? 'Could not start the run. Try again in a moment.')
    }
  }
  const runAgents = () => void start<AgentRun>('RunAgents', [], setAgentRun, setAgentError)
  const runDayTrader = (posts: string) =>
    void start<DayTraderRun>('RunDayTrader', [posts.trim() || null], setDayTrader, setDayTraderError)
  const runSwarm = () => void start<SwarmRun>('RunSwarm', [], setSwarm, setSwarmError)

  return {
    snapshot, connectionError, agentLog, agentRun, agentError, runAgents,
    dayTrader, dayTraderError, runDayTrader, swarm, swarmError, runSwarm,
  }
}
