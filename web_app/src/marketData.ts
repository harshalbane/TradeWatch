import type { UTCTimestamp } from 'lightweight-charts'

export type Bar = { date: string; open: number; high: number; low: number; close: number }
export type MinuteBar = Omit<Bar, 'date'> & { time: UTCTimestamp }
export type Instrument = { ticker: string; mic: string | null }
export const instrumentKey = ({ ticker, mic }: Instrument) => mic ? `${ticker}:${mic}` : ticker

export function parseInstrument(value: string): Instrument | null {
  const normalized = value.trim().toUpperCase()
  if (!/^[A-Z0-9][A-Z0-9.-]{0,23}(:[A-Z0-9]{4})?$/.test(normalized)) return null
  const [ticker, mic = null] = normalized.split(':')
  return { ticker, mic }
}

export type Quote = {
  ticker: string; mic: string; name: string | null; exchange: string | null; currency: string
  price: number; change: number | null; changePct: number | null; asOf: string; isMarketOpen: boolean
}
export type Stance = 'bullish' | 'bearish' | 'neutral'
export type Article = { title: string; source: string; url: string; publishedAt: string | null }
export type CompanyStats = Record<
  'marketCap' | 'pe' | 'eps' | 'beta' | 'averageVolume' | 'sma50' | 'sma200' | 'week52High' | 'week52Low', number | null>
export type AgentBoard = {
  source: 'local'; consensus: Stance; bullish: number; bearish: number; neutral: number
  agents: { name: string; horizon: string; stance: Stance; reason: string; playbook: string }[]
}
export type AiAgent = {
  name: string; style: string; stance: Stance | null; reason: string | null
  firstStance: Stance | null; error: string | null
}
export type AgentRun = {
  ticker: string; source: 'debate'; status: 'running' | 'done' | 'failed'; round: number; price: number
  startedAt: string; finishedAt: string | null; consensus: Stance | 'split' | null; agents: AiAgent[]; error: string | null
}
export type CrowdMood = {
  read: number; kept: number; people: number; bullish: number; bearish: number; from: string | null; to: string | null
}
export type DayTraderRun = {
  ticker: string; status: 'running' | 'done' | 'failed'; price: number; isMarketOpen: boolean; startedAt: string; finishedAt: string | null
  crowd: CrowdMood | null; usedPastedPosts: boolean; error: string | null
  plan: {
    decision: 'long' | 'short' | 'none'; crowdSummary: string; chartSummary: string
    agreement: 'agree' | 'conflict' | 'unclear'; entry: number | null; stop: number | null; target: number | null
    rewardToRisk: number | null; reason: string; provesWrong: string
  } | null
}
export type SwarmInvestor = {
  id: number; name: string; kind: string; background: string; openTo: string; position: 'owns' | 'none' | 'short'
  firstStance: Stance | null; stance: Stance | null
}
export type SwarmPost = {
  id: number; investor: number; round: number; text: string; replyTo: number | null; likes: number; convinced: number[]
}
export type SwarmRun = {
  ticker: string; status: 'running' | 'done' | 'failed'; price: number; startedAt: string; finishedAt: string | null
  totalRounds: number; investors: SwarmInvestor[]; posts: SwarmPost[]; error: string | null
  rounds: { number: number; active: number; bullish: number; bearish: number; neutral: number; problem: string | null }[]
}
export type AgentLogEntry = {
  source: 'debate' | 'daytrader' | 'swarm'
  id: number; run: string; at: string; agent: string | null
  kind: 'info' | 'posts' | 'prompt' | 'thinking' | 'answer' | 'error'; text: string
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
