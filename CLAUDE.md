# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the App

```bat
run.bat
```

`run.bat` auto-starts Ollama (if installed), launches the MiroFish-Offline backend in a new terminal window (if `MiroFish-Offline/backend/run.py` exists), then runs `main.py` using `.venv/Scripts/python.exe` if present, otherwise falls back to `python`.

To run directly without the launcher:

```bash
.venv/Scripts/python.exe main.py   # Windows venv
python main.py                      # system Python
```

## Environment Setup

Copy `.env.example` to `.env` and fill in:

- `ANTHROPIC_API_KEY` — required when `AI_PROVIDER=anthropic` (default)
- `AI_PROVIDER` — `anthropic` or `ollama`
- `OLLAMA_HOST`, `OLLAMA_TEXT_MODEL`, `OLLAMA_VISION_MODEL` — required when using Ollama
- `NEWS_API_KEY`, `POLYGON_API_KEY` — optional, for richer news
- `MIROFISH_ENABLED` — `1` to use the real MiroFish backend (default on); `0` to always use the local swarm fallback
- `MIROFISH_API_BASE` — defaults to `http://127.0.0.1:5001`
- `TRADINGVIEW_MCP_ENABLED` — `1` to enable TradingView MCP (default off)
- `TRADINGVIEW_MCP_AUTO` — `1` to auto-route natural-language chat messages to MCP
- `TRADINGVIEW_MCP_COMMAND` — MCP launcher, defaults to `uvx`
- `TRADINGVIEW_MCP_ARGS` — MCP server package and args; no default because the original package was unpublished

All config values are centralized in `config.py` and sourced from environment variables via `python-dotenv`.

## Architecture

### Data Flow

```
User enters ticker
    → AnalysisWorker (QThread)
        → data/stocks.py          (yfinance: price, SMAs, ATR, fundamentals)
        → analysis/news.py        (yfinance + NewsAPI + Polygon)
        → analysis/pattern_detector.py  (ta library signals on OHLCV data)
        → analysis/mirofish_bridge.py   (optional: HTTP calls to MiroFish backend)
              OR
          analysis/agent_positions.py   (local swarm fallback)
        → main.py builds report text
    → TradeWatchOverlay.set_*() calls update UI

Chart tab (independent of analysis):
    → ChartWidget._fetch()        (yfinance OHLCV in _ChartWorker)
    → ChartWidget._fetch_tv_data() (_TvWorker: TradingView MCP combined_analysis)
    → ChartWidget._on_detect_patterns() (_PatternWorker: detect_signals())
```

### Key Modules

| File | Purpose |
|---|---|
| `main.py` | App entry point; `TradeWatch` controller; `AnalysisWorker`, `ChatWorker`, `PriceWorker` QThread workers |
| `config.py` | All typed config values read from `.env` |
| `ui/overlay.py` | `TradeWatchOverlay` — main PyQt6 frameless window, 7 tabs |
| `ui/chart_widget.py` | `ChartWidget` — candlestick chart; `_TvWorker` fetches TV MCP data; `_HudOverlay` shows summary |
| `analysis/ai_analyzer.py` | Claude Vision API calls for `chat_response()`; TradingView MCP slash-command routing |
| `analysis/tradingview_mcp.py` | `TradingViewMCPClient` (stdio JSON-RPC); `call_tradingview_tool()`; `_parse_tv_command()`; `_infer_tv_intent()` |
| `analysis/mirofish_bridge.py` | HTTP client for MiroFish-Offline API (5-step setup: ontology → graph → simulation → prepare → start → interview) |
| `analysis/agent_positions.py` | Local multi-agent swarm fallback (10 strategy personas, no external deps) |
| `analysis/pattern_detector.py` | Technical signal detection — 20+ signals across RSI, MACD, EMA, Stochastic, ADX, OBV, ATR, Bollinger, pivots, candlestick patterns |
| `analysis/news.py` | Multi-source news aggregation with relevance scoring |
| `analysis/scratchpad.py` | JSONL session logger → `scratchpad/` folder |
| `data/stocks.py` | yfinance stock data: price, SMAs, ATR, fundamentals |
| `time_utils.py` | Market clock helpers used by the UI |

### UI Tabs (stack indices in `overlay.py`)

0. Analysis — session tabs + `ReportView` (QTextBrowser, markdown + tables)
1. Chat — message bubbles; `ChatInput` sends Enter key; `chat_response()` runs in `ChatWorker`
2. News — article cards with sentiment color, clickable titles via `QDesktopServices.openUrl`
3. Agents — MiroFish / local swarm positions panel
4. History — grouped-by-date card list, persisted to `history.json`
5. Settings — opacity slider, data source info
6. Chart — `ChartWidget` with period buttons (1m/5m/15m/1H/1D) and live auto-refresh

### Signal Architecture

- `AnalysisWorker.finished` → `(ticker, price_info, report, screenshot_b64, extras_dict)`
- `extras_dict` keys: `stock_data`, `chart_analysis`, `news_items`, `pattern_regions`, `signals`, `agent_positions`
- Live price refreshes every 30s via `PriceWorker`; full analysis refreshes every `LIVE_AGENT_REFRESH_SEC` (default 180s)
- Chat uses a conversation history list `{role, content}` reset on each new ticker analysis

### Pattern Detector Signals (`analysis/pattern_detector.py`)

All signals use the `ta` library (gated behind `_TA_AVAILABLE`) or pure pandas/numpy.
Each signal dict has: `type`, `icon`, `bullish` (True/False/None), `value`, `short`, `explanation`, `action`.

**Momentum:**
- RSI Oversold / Overbought / Recovery Cross / Overbought Exit
- Stochastic %K/%D Oversold Cross / Overbought Cross / Oversold / Overbought
- MACD Bullish Cross / Bearish Cross

**Trend:**
- EMA 9/21 Bullish Cross / Bearish Cross (pandas `.ewm()`, no `ta` needed)
- Golden Cross / Death Cross (SMA20/SMA50)
- Uptrend Structure / Downtrend Structure (price vs SMA20/SMA50)
- Below SMA200
- ADX Strong Uptrend / Strong Downtrend / Weak/Ranging

**Volume:**
- Volume Spike (2×+ 20-day average)
- OBV Bullish Divergence / Bearish Divergence / Bullish Confirmation

**Volatility:**
- Bollinger At Upper Band / At Lower Band / Squeeze
- ATR High Volatility / Low Volatility Setup

**Price Structure:**
- Resistance Nearby / Support Nearby (pivot highs/lows)

**Candlestick (last 1–3 bars):**
- Hammer / Shooting Star
- Bullish Engulfing / Bearish Engulfing
- Doji (open ≈ close, indecision)
- Morning Star / Evening Star (3-bar reversals)
- Three White Soldiers / Three Black Crows

### TradingView MCP Integration

#### Chat Slash Commands (`analysis/ai_analyzer.py` → `_run_tv_command`)

| Command | Description |
|---|---|
| `/tv-tools` | List all available MCP tools |
| `/tv-status` | Show MCP server connection status |
| `/tv-price AAPL` | Live price from Yahoo Finance via MCP |
| `/tv combined_analysis {"symbol":"AAPL"}` | Full TA + price combo |
| `/tv market_snapshot` | All major indices/futures |
| `/tv financial_news {"symbol":"AAPL"}` | RSS news headlines |
| `/tv market_sentiment {"symbol":"AAPL"}` | Reddit WSB sentiment |
| `/tv backtest_strategy {"symbol":"AAPL","strategy":"rsi","period":"1y"}` | Backtest |
| `/tv compare_strategies {"symbol":"AAPL","period":"1y"}` | Compare RSI/MACD/BB/EMA |

Natural-language auto-routing (when `TRADINGVIEW_MCP_AUTO=1`): typing "market snapshot", "combined analysis TSLA", "price AAPL", "backtest rsi NVDA", etc. auto-maps to the right MCP tool without slash commands.

#### Chart HUD TV Enrichment (`ui/chart_widget.py`)

When a ticker is loaded in the Chart tab, `_TvWorker` runs in a background thread:

1. Tries `combined_analysis` first (richest: RSI + MACD + Stochastic + ADX + SMA/EMA signals + price)
2. Falls back to `get_technical_analysis`, `technical_analysis`, `get_indicators`, `yahoo_price`
3. `_parse_tv_text(text) → dict` extracts: `recommendation`, `buy_count`/`sell_count`/`neutral_count`, `rsi`/`rsi_signal`, `macd`/`macd_signal`, `stoch_k`/`stoch_signal`, `adx`, `ema_signal`, `sma20_signal`, `sma50_signal`, `bb_signal`, `price`, `change_pct`
4. `_tv_data` dict is stored on `ChartWidget`
5. HUD overlay shows: `TV:STRONG_BUY (12B/4S)  RSI 45.2  ADX 28.3  MACD↑`
6. Each signal card shows a colored badge (`TV:BUY` / `TV:SELL`) and when expanded shows the matching TV indicator value

`_TV_BADGE_MAP` maps local signal type keywords to the relevant TV data key (e.g. `"rsi"` → `"rsi_signal"`, `"macd"` → `"macd_signal"`, `"bollinger"` → `"bb_signal"`).

#### Available MCP Tool Names (discovery)

Run `/tv-tools` in chat to list available tools for the connected server. Typical tools:
- `combined_analysis` — TradingView TA + Yahoo price in one call
- `get_technical_analysis` — TradingView indicators only
- `yahoo_price` — Yahoo Finance live price/change
- `market_snapshot` — All major indices
- `financial_news` — RSS news
- `market_sentiment` — Reddit WSB sentiment
- `backtest_strategy` — Strategy: `rsi`, `bollinger`, `macd`, `ema_cross`, `supertrend`, `donchian`
- `compare_strategies` — Compare all strategies for a symbol

### MiroFish-Offline Integration

MiroFish-Offline (`MiroFish-Offline/`) is a bundled multi-agent simulation engine (separate Flask backend). It requires:
- Neo4j 5.15 (graph memory) — start with Docker: `docker run -d --name neo4j -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/mirofish neo4j:5.15-community`
- Ollama with `qwen3-vl:8b` + `nomic-embed-text` models
- Python 3.11+ backend at `MiroFish-Offline/backend/run.py`, listening on port 5001
- Configure `MiroFish-Offline/.env` (copy from `.env.example`): `LLM_MODEL_NAME`, `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`

`mirofish_bridge.py` calls it via a 5-step HTTP flow with deadlines. If the backend is unreachable or setup times out within `MIROFISH_ANALYSIS_MAX_WAIT_SEC` (default 35s), it returns `None` and `main.py` falls back to `build_agent_positions()` in `agent_positions.py`. A background thread warms up the simulation asynchronously (`_start_setup_job`) and caches `simulation_id` per ticker in `history_mirofish_cache.json`.

The interview prompt asks each agent for `STANCE=X;CONF=Y;REASON=Z` (up to 60 words covering price trend, key technical levels, momentum, and catalyst).

### Chart Widget Architecture (`ui/chart_widget.py`)

- **One `GraphicsLayoutWidget`** — price panel (row 0, 4× stretch) + volume panel (row 1, max 80px)
- **`_CandlestickItem`** — `pg.GraphicsObject` that redraws into a `QPicture`; `update_bars()` never recreates the item
- **`_HudOverlay`** — `QFrame` child of chart area (screen-space, not data-space); pre-allocated 12-label pool; `update_lines()` updates text in-place (no widget churn)
- **Y-range debounce** — `_yrange_timer` (40ms one-shot) defers `setYRange()` out of `sigXRangeChanged` callback to prevent re-entrant render segfault
- **Marker pool** — `_MAX_MARKERS` (5) `InfiniteLine` + `TextItem` pairs pre-created at init; labels positioned at candle high/low with ▲/▼/● arrows
- **`_TvWorker`** — `QObject` moved to `QThread`; emits `finished(object, str)` with parsed dict or None
- **Periods:** 1m, 5m, 15m, 1H, 1D (default 5m for scalping)
- **Real-time refresh:** `_RT_INTERVAL_MS = 5000ms`; suppressed for 12s after any user pan/zoom

## Dependencies

Install via:
```bash
pip install -r requirements.txt
```

Core: `PyQt6`, `anthropic`, `yfinance`, `pandas`, `ta`, `pyqtgraph`, `mplfinance`, `Pillow`, `requests`, `python-dotenv`

Optional MCP: `uvx` (from `uv`) + a TradingView MCP package you trust
