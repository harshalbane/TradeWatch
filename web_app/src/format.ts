import type { Stance } from './marketData'

export const stanceColor: Record<Stance, string> = { bullish: 'text-up', bearish: 'text-down', neutral: 'text-soft' }
export const plain = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const signed = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' })
export const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 })

const zone = 'America/New_York'
const day = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: zone })
const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: zone })

/** Shows only the time for today, and the date too for anything older. */
export function marketTime(value: string) {
  const date = new Date(value)
  const time = `${clock.format(date)} ET`
  return day.format(date) === day.format(new Date()) ? time : `${day.format(date)}, ${time}`
}
