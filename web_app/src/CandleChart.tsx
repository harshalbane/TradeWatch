import { useEffect, useRef } from 'react'
import { CandlestickSeries, ColorType, createChart, type IChartApi, type ISeriesApi } from 'lightweight-charts'
import type { Bar, MinuteBar } from './marketData'

export function CandleChart({ bars, ticker, intraday = false }: {
  bars: (Bar | MinuteBar)[]; ticker: string; intraday?: boolean
}) {
  const container = useRef<HTMLDivElement>(null)
  const chartState = useRef<{ chart: IChartApi; candles: ISeriesApi<'Candlestick'>; initialized: boolean }>(null)

  useEffect(() => {
    const element = container.current
    if (!element) return

    const theme = getComputedStyle(element)
    const color = (name: string) => theme.getPropertyValue(`--color-${name}`).trim()
    const chart = createChart(element, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: color('panel') },
        textColor: color('muted'),
      },
      grid: { vertLines: { color: color('line') }, horzLines: { color: color('line') } },
      rightPriceScale: { borderColor: color('line') },
      timeScale: { borderColor: color('line'), timeVisible: intraday },
    })
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: color('up'),
      downColor: color('down'),
      wickUpColor: color('up'),
      wickDownColor: color('down'),
      borderVisible: false,
    })
    chartState.current = { chart, candles, initialized: false }
    return () => {
      chartState.current = null
      chart.remove()
    }
  }, [intraday])

  useEffect(() => {
    const state = chartState.current
    if (!state) return
    state.candles.setData(bars.map(bar => 'time' in bar ? bar : { ...bar, time: bar.date }))
    if (!state.initialized) {
      state.chart.timeScale().fitContent()
      state.initialized = true
    }
  }, [bars, intraday])

  return (
    <div ref={container} role="img" aria-label={`${ticker} ${intraday ? '1-minute' : 'daily'} candlestick price chart`}
      className="h-80 w-full md:h-[clamp(24rem,56vh,42rem)]" />
  )
}
