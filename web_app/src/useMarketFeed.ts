import { HubConnectionBuilder } from '@microsoft/signalr'
import { useEffect, useState } from 'react'
import type { Instrument, MarketSnapshot } from './marketData'

export function useMarketFeed({ ticker, mic }: Instrument) {
  const [snapshot, setSnapshot] = useState<MarketSnapshot | null>(null)
  const [connectionError, setConnectionError] = useState('')
  useEffect(() => {
    const connection = new HubConnectionBuilder().withUrl('/hubs/quotes')
      .withAutomaticReconnect({ nextRetryDelayInMilliseconds: ({ previousRetryCount }) => Math.min(1000 * 2 ** previousRetryCount, 10_000) })
      .build()
    let disposed = false
    let retry: ReturnType<typeof setTimeout> | undefined
    let events = 0

    async function watch() {
      const before = events
      const current = await connection.invoke<MarketSnapshot>('Watch', ticker, mic)
      if (disposed) return
      setConnectionError('')
      if (before === events) setSnapshot(current)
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
  return { snapshot, connectionError }
}
