# TradeWatch
<img width="2816" height="1536" alt="tradewatch-logo" src="https://github.com/user-attachments/assets/2dccbfa9-98d4-4e21-9d32-e841886085aa" />

TradeWatch is a local desktop trading workstation built with PyQt6.
It combines:

- Yahoo Finance market data (price, candles, fundamentals)
- Technical signal detection (20+ indicators/patterns)
- News aggregation and relevance scoring
- AI chat analysis (Anthropic or Ollama)
- Optional TradingView MCP integration
- Optional MiroFish-Offline multi-agent simulation backend

This repository is prepared for open-source distribution with environment-based key management and a non-secret default setup.

## 1. What This Project Does

TradeWatch lets a user enter a ticker and receive:

1. Market snapshot and fundamentals
2. Technical signal breakdown
3. News context
4. Agent-style positioning insights
5. Ongoing chat explanations with optional MCP tool calls

The app runs locally. External services are optional and are controlled via environment variables.

<img width="1920" height="1032" alt="python3 13_9pMdzTSHRP" src="https://github.com/user-attachments/assets/af382b2a-5efd-4e37-b0a8-4344f6285493" />


## 2. Architecture Overview

Data flow (analysis path):

```text
User ticker input
  -> AnalysisWorker (QThread)
      -> data/stocks.py                (yfinance price/fundamentals/SMA/ATR)
      -> analysis/news.py              (yfinance + NewsAPI + Polygon)
      -> analysis/pattern_detector.py  (technical + candlestick signals)
      -> analysis/mirofish_bridge.py   (optional MiroFish backend HTTP)
           OR fallback -> analysis/agent_positions.py
      -> main.py assembles report payload
  -> ui/overlay.py renders tabs/cards/report
```

Data flow (chart path):

```text
Chart tab load
  -> ui/chart_widget.py _ChartWorker   (yfinance OHLCV)
  -> ui/chart_widget.py _PatternWorker (detect_signals)
  -> ui/chart_widget.py _TvWorker      (TradingView MCP enrichment, optional)
  -> HUD + markers update in chart UI
```

### TradeWatch 1.1: historical bar service

The new data service runs independently of the desktop app. From the repository
root with Python 3.13, run:

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r data_service/requirements.txt
TWELVE_DATA_API_KEY=demo python -m data_service.ingest AAPL --mic XNGS
python -m uvicorn data_service.main:app
```

Then try:

```sh
curl -fsS http://127.0.0.1:8000/health
curl -fsS 'http://127.0.0.1:8000/bars/AAPL?mic=XNGS&period=3mo&interval=1d'
```

The endpoint returns stored daily OHLCV bars oldest first; the last bar's `date`
is the latest session in the response, not a live quote. No snapshot or no bars in
the requested period returns `404`. Rerun the import to refresh a snapshot. Set
`TWELVE_DATA_API_KEY` privately in your shell for other symbols, and pass the
instrument's exact MIC (exchange segment) as listed by Twelve Data. Coverage and
delay depend on your plan. The API itself does not need a provider key.

To run the Linux container (it needs write access to store daily bars):

```sh
docker build --platform linux/amd64 -t tradewatch-data -f data_service/Dockerfile .
docker run --rm --platform linux/amd64 -p 127.0.0.1:8000:8000 \
  -v "$PWD/market-bars:/bars" tradewatch-data
```

### TradeWatch 1.1: ASP.NET Core service tier

With the Python service running on port `8000`, open a second terminal in the
repository root and run with .NET 10:

```sh
dotnet run --project service_tier -- --urls http://127.0.0.1:5080
```

From another terminal:

```sh
curl -fsS http://127.0.0.1:5080/health
curl -fsS 'http://127.0.0.1:5080/bars/AAPL?mic=XNGS&period=3mo&interval=1d'
curl -fsS 'http://127.0.0.1:5080/signals/AAPL?mic=XNGS&period=3mo&interval=1d'
```

Set `DataService__BaseUrl` if Python is listening elsewhere. The C# service
caches successful bar and signal responses separately for one minute per ticker,
exchange, and period. Signals reuse the desktop indicator calculations on stored
bars; `currentPrice` is the latest stored close, not a live quote. At least 20
bars in the requested period are required for signals.
Bars and signals never contact a market-data provider or need an API key; they only
read stored bars. To see the OpenAPI
document, start with `ASPNETCORE_ENVIRONMENT=Development` and open `/openapi/v1.json`.

The dashboard does not require an API key. Twelve Data is only used by the
optional manual importer above.

One C# background worker fetches data for whichever tickers open dashboards are
watching. Each browser tab can watch a different ticker, and there is no default
one. For each ticker the worker:

- detects the exchange from Yahoo Finance;
- fetches the price and one-minute candles about once a minute while the market
  is open, then stops asking once the closing candles have settled;
- downloads two years of daily bars once per completed session, which Python
  writes to `market-bars/` for the 3-month chart and signals. This replaces any
  manually imported file for the same ticker and exchange;
- checks news and company stats about every 15 minutes, then scores the agent
  positions from them.

News comes from Yahoo. Set `NEWS_API_KEY` or `POLYGON_API_KEY` for the Python
service to add those sources. The agent positions are the desktop app's ten
rule-based personas, not AI; MiroFish isn't connected yet.

While a dashboard is watching a ticker, you can inspect its latest quote:

```sh
curl -fsS 'http://127.0.0.1:5080/quote/MSFT'
```

`asOf` is the latest Yahoo candle's timestamp; `checkedAt` is the service's check
time. The endpoint returns `404` if nobody is watching the ticker and `503` if
there is no successful check in the last six minutes. It never calls Yahoo on
demand. Prices are polled and may be delayed; this isn't a trade-by-trade stream.

### TradeWatch 1.1: browser dashboard

From the repository root, with `uv`, the .NET 10 SDK or newer, and Node.js
22.12+ (or a newer supported release), install the frontend dependencies once:

```sh
(cd web_app && npm ci)
```

Stop any manually started TradeWatch services on ports `8000`, `5080`, and
`5173` in their original terminals. Then start Python, C#, and Vite together:

```sh
bash dev.sh
```

To restart the website, press `Ctrl+C` in that terminal and rerun the command.
The script does not stop services it did not start.

Open <http://localhost:5173>. Search any stock or ETF
listed on a US exchange to see its latest price, 3-month daily chart, one-minute
**Today** chart, and technical signals. Add an exchange (`TICKER:MIC`) only if you
want to insist on one. The ticker is kept in the page address, so refreshing or
bookmarking keeps it. Outside market hours, **Today** shows the last session with
its date. OTC, crypto, and non-US listings aren't supported for live data.
Updates arrive over SignalR, and the page reconnects by itself after a restart.
Run `npm run build` in the web app directory for a production bundle.

### TradeWatch 1.1: AI chat (optional)

The dashboard's **Ask about** panel answers questions about the current ticker from
its latest price, stored daily candles, technical signals, company stats, and recent
headlines. The C# service works with Google Gemini and any OpenAI-compatible API, such as
Azure OpenAI or a local Ollama server. Everything else works without it.

Save the settings once with .NET User Secrets, which keeps them outside the
repository. On macOS with zsh, from the repository root:

```zsh
dotnet user-secrets set Ai:Endpoint "https://generativelanguage.googleapis.com/v1beta/openai" --project service_tier
dotnet user-secrets set Ai:Model "gemini-3.5-flash-lite" --project service_tier
read -rs 'key?Paste your API key: ' && printf '{"Ai:ApiKey":"%s"}' "$key" | dotnet user-secrets set --project service_tier; unset key
```

| Provider | `Ai:Endpoint` | `Ai:Model` |
|---|---|---|
| Google Gemini | as above | a Gemini model name |
| Azure OpenAI | `https://YOUR-RESOURCE.openai.azure.com` | your deployment name |
| Ollama | `http://localhost:11434/v1` | a pulled model that supports tools; no key needed |

Restart `dev.sh` after changing settings.

Hosted providers may charge per question or limit free use. Each question sends the ticker, its data, and
up to 16 messages of the conversation to the provider. Stopping an answer cancels the
request. Only pages on `localhost:5173` can open live connections; set
`AllowedOrigins__0` if you serve the dashboard elsewhere.

### TradeWatch 1.1: tests

```sh
dotnet test service_tier.Tests
uv run --no-project --python 3.13 --with-requirements data_service/requirements.txt \
  python -m unittest data_service.test_bars
uv run --no-project --python 3.13 --with requests --with python-dotenv \
  python -m unittest analysis.test_mirofish_bridge
(cd web_app && npm run build && npm run lint)
```

## 3. Core Integrations

### 3.1 Yahoo Finance (primary market source)

Used by:

- `data/stocks.py` for price, moving averages, ATR, and fundamentals
- `ui/chart_widget.py` for OHLCV candlestick data
- `analysis/news.py` as one of the news sources

No API key required.

<img width="1920" height="1032" alt="python3 13_noKUHa9iIj" src="https://github.com/user-attachments/assets/d9e514f3-645c-47d3-9936-607c52d47743" />


### 3.2 Technical Analysis Engine

Implemented in `analysis/pattern_detector.py`.

Signals include momentum, trend, volume, volatility, and candlestick structures (RSI/MACD/Stochastic/ADX/OBV/Bollinger/ATR/etc.).

### 3.3 TradingView MCP (optional)

Implemented through `analysis/tradingview_mcp.py` and chat routing in `analysis/ai_analyzer.py`.

Capabilities include:

- Tool discovery (`/tv-tools`)
- MCP health checks (`/tv-status`)
- Price helper (`/tv-price AAPL`)
- Full combined analysis via `combined_analysis`
- Strategy backtests and comparisons

This is off by default because the `tradingview-mcp-server` package it launched is no
longer published. Don't point it at a similarly named package without checking the
author. To use another server, set `TRADINGVIEW_MCP_ENABLED=1` and
`TRADINGVIEW_MCP_ARGS`.

### 3.4 MiroFish-Offline Backend (optional)

Bridge implemented in `analysis/mirofish_bridge.py`.

When enabled:

1. TradeWatch calls the local MiroFish API
2. Runs setup/simulation/interview flow
3. Returns structured agent stances

If unavailable/timeouts occur, TradeWatch falls back automatically to local agent logic in `analysis/agent_positions.py`.

<img width="1920" height="1032" alt="python3 13_L45VjPBnUo" src="https://github.com/user-attachments/assets/78802a38-8638-4f48-8f51-916d4e64e665" />


### 3.5 AI Provider Layer

Configured in `config.py` via `AI_PROVIDER`:

- `anthropic`: uses Anthropic API key
- `ollama`: local model serving, no cloud key required

## 4. Requirements

- Windows/macOS/Linux
- Python 3.11+ recommended
- Optional: Ollama for local LLM mode
- Optional: `uvx` for TradingView MCP launcher
- Optional: Docker + Neo4j for full MiroFish-Offline setup

Install Python dependencies:

```bash
pip install -r requirements.txt
```

## 5. Open-Source Safe Setup (Keys + Secrets)

### 5.1 Create local environment file

```bash
cp .env.example .env
```

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

### 5.2 Fill only your own keys in `.env`

- `ANTHROPIC_API_KEY` (required only if `AI_PROVIDER=anthropic`)
- `NEWS_API_KEY` (optional)
- `POLYGON_API_KEY` (optional)

Never commit `.env`.

### 5.3 .gitignore policy

This repo includes a root `.gitignore` that excludes:

- `.env` and local env variants
- virtual environments
- runtime data (`capture/`, `scratchpad/`, history caches)
- local tool folders (`.claude/`, temp folders)
- nested MiroFish runtime folders and logs

## 6. Full Environment Variable Reference

All values are loaded in `config.py` using `python-dotenv`.

### 6.1 AI and provider settings

- `AI_PROVIDER`: `anthropic` or `ollama`
- `ANTHROPIC_API_KEY`: required for Anthropic mode
- `CLAUDE_MODEL`: Anthropic model name
- `OLLAMA_HOST`: Ollama host URL
- `OLLAMA_VISION_MODEL`: vision-capable local model
- `OLLAMA_TEXT_MODEL`: text model
- `OLLAMA_TIMEOUT_SEC`: Ollama request timeout

### 6.2 News and market keys

- `NEWS_API_KEY`: optional NewsAPI key
- `POLYGON_API_KEY`: optional Polygon key
  <img width="1920" height="1032" alt="python3 13_weC585m6p8" src="https://github.com/user-attachments/assets/95a4bb13-50dc-4c31-b2f2-c6613ef8103e" />


### 6.3 App and capture behavior

- `CAPTURE_INTERVAL`
- `WINDOW_TITLE`
- `MAX_SCREENSHOT_WIDTH`
- `SCREENSHOT_QUALITY`

### 6.4 Live refresh tuning

- `LIVE_PATTERN_REFRESH_SEC`
- `LIVE_AGENT_REFRESH_SEC`

### 6.5 MiroFish bridge

- `MIROFISH_ENABLED`
- `MIROFISH_API_BASE`
- `MIROFISH_REQUEST_TIMEOUT_SEC`
- `MIROFISH_MAX_SETUP_WAIT_SEC`
- `MIROFISH_MAX_INTERVIEW_WAIT_SEC`
- `MIROFISH_ANALYSIS_MAX_WAIT_SEC`
- `MIROFISH_SETUP_INLINE_WAIT_SEC`

### 6.6 TradingView MCP

- `TRADINGVIEW_MCP_ENABLED`
- `TRADINGVIEW_MCP_AUTO`
- `TRADINGVIEW_MCP_COMMAND`
- `TRADINGVIEW_MCP_ARGS`
- `TRADINGVIEW_MCP_TIMEOUT_SEC`
- `TRADINGVIEW_MCP_RUN_ON_ANALYSIS`
- `TRADINGVIEW_MCP_RUN_COMMANDS`

### 6.7 Optional OpenCLAW handoff

- `OPENCLAW_ENABLED`
- `OPENCLAW_CMD`
- `OPENCLAW_THINKING`

## 7. Running the Application

### 7.1 Recommended launcher

```bat
run.bat
```

`run.bat` performs startup orchestration:

1. Checks/starts Ollama if installed
2. Checks optional TradingView MCP launcher availability
3. Checks optional MiroFish backend health and starts it if possible
4. Runs `main.py` using `.venv\Scripts\python.exe` if present, else `python`

### 7.2 Direct run

```bash
python main.py
```

## 8. TradingView MCP Usage

In chat, supported command patterns include:

```text
/tv-tools
/tv-status
/tv-price AAPL
/tv market_snapshot {}
/tv combined_analysis {"symbol":"TSLA"}
/tv backtest_strategy {"symbol":"AAPL","strategy":"rsi","period":"1y"}
/tv compare_strategies {"symbol":"AAPL","period":"1y"}
```

Natural language auto-routing (when `TRADINGVIEW_MCP_AUTO=1`) recognizes prompts like:

- "market snapshot"
- "price of TSLA"
- "combined analysis NVDA"
- "backtest rsi for BTC-USD"

## 9. MiroFish-Offline Integration Details

TradeWatch can use the bundled `MiroFish-Offline` project as a local simulation engine.

### 9.1 Backend location

- `MiroFish-Offline/backend/run.py`

### 9.2 Required services

- Neo4j 5.15 (graph memory)
- Ollama with compatible LLM and embedding models

### 9.3 MiroFish environment

Copy and configure:

```bash
cp MiroFish-Offline/.env.example MiroFish-Offline/.env
```

Fill:

- `LLM_BASE_URL`, `LLM_MODEL_NAME`
- `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`
- `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL`
- `OPENAI_API_BASE_URL` / `OPENAI_API_KEY` for CAMEL/OASIS compatibility

### 9.4 Fallback behavior

If MiroFish is disabled or unavailable, TradeWatch still works by falling back to local agent positioning.

## 10. UI Tabs

`ui/overlay.py` tab stack:

1. Analysis
2. Chat
3. News
4. Agents
5. History
6. Settings
7. Chart

## 11. Open-Source Publishing Checklist

Before publishing:

1. Rotate any previously exposed API keys/passwords
2. Ensure `.env` files are not tracked
3. Remove local artifacts (`capture/`, `scratchpad/`, temp folders)
4. Use a non-personal Git identity if desired
5. Validate setup from a clean clone using only `.env.example`

Recommended pre-push scan:

```bash
rg -n --hidden -S "(API_KEY|sk-|BEGIN RSA PRIVATE KEY|BEGIN OPENSSH PRIVATE KEY|C:\\Users\\)" -g '!**/.git/**'
```

## 12. Privacy and Attribution Notes

- Do not publish real credentials or local absolute paths.
- MiroFish-Offline is a bundled upstream project with its own license and attribution in `MiroFish-Offline/`.
- Preserve upstream license terms when distributing combined work.

## 13. Troubleshooting

### 13.1 App starts but no AI output

- Check `AI_PROVIDER` mode
- Ensure matching key/service is configured (`ANTHROPIC_API_KEY` or Ollama running)

### 13.2 TradingView MCP commands fail

- Verify `TRADINGVIEW_MCP_COMMAND` and `TRADINGVIEW_MCP_ARGS`
- Confirm `uvx` is installed if using defaults

### 13.3 MiroFish data unavailable

- Confirm Neo4j and MiroFish backend health endpoints
- Verify MiroFish `.env` settings and model availability
- App should still run in local fallback mode

## 14. Developer Notes

Primary files to inspect:

- `main.py`
- `config.py`
- `analysis/ai_analyzer.py`
- `analysis/tradingview_mcp.py`
- `analysis/mirofish_bridge.py`
- `analysis/news.py`
- `analysis/pattern_detector.py`
- `data/stocks.py`
- `ui/overlay.py`
- `ui/chart_widget.py`

This provides the complete implementation map for contributors and reviewers.

<img width="2816" height="1536" alt="Adobe Express - file" src="https://github.com/user-attachments/assets/d302d11b-37f2-4556-a4d2-6f768ac95b2e" />

