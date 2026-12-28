import type { UTCTimestamp } from 'lightweight-charts'

export type Bar = { date: string; open: number; high: number; low: number; close: number }
export type MinuteBar = Omit<Bar, 'date'> & { time: UTCTimestamp }
export type Instrument = { ticker: string; mic: string | null }
export type Quote = {
  ticker: string; mic: string; name: string | null; exchange: string | null; currency: string
  price: number; changePct: number | null; asOf: string; isMarketOpen: boolean
}
export type Stance = 'bullish' | 'bearish' | 'neutral'
export type Article = { title: string; source: string; url: string; publishedAt: string | null }
export type CompanyStats = Record<
  'marketCap' | 'pe' | 'eps' | 'beta' | 'averageVolume' | 'sma50' | 'sma200' | 'week52High' | 'week52Low', number | null>
export type AgentBoard = {
  source: 'local' | 'mirofish'; consensus: Stance; bullish: number; bearish: number; neutral: number
  agents: { name: string; horizon: string; stance: Stance; confidence: number; reason: string; playbook: string }[]
}
export type MarketSnapshot = {
  ticker: string; mic: string | null; quote: Quote | null
  intraday: { sessionDate: string; candles: MinuteBar[] } | null
  history: { checked: boolean; through: string | null; error: string | null }
  research: { stats: CompanyStats | null; news: Article[] | null; agents: AgentBoard | null; error: string | null } | null
  error: string | null
}
export type Signals = {
  signals: { type: string; icon: string; bullish: boolean | null; value: string }[]
}

export type MarketData = { bars: Bar[]; signals: Signals }

export async function getMarketData<K extends keyof MarketData>(
  resource: K, ticker: string, mic: string, signal: AbortSignal,
): Promise<MarketData[K]> {
  const query = new URLSearchParams({ mic, period: '3mo' })
  const response = await fetch(`/api/${resource}/${encodeURIComponent(ticker)}?${query}`, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(10_000)]),
    headers: { Accept: 'application/json' },
  })
  if (!response.ok) {
    const type = response.headers.get('content-type') ?? ''
    const body: { detail?: string } | undefined = type.includes('json') ? await response.json() : undefined
    throw new Error(body?.detail ?? `API request failed (${response.status}).`)
  }
  return response.json()
}
