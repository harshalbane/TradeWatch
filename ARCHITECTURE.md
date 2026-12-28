# TradeWatch — architecture and build context

Context file for AI coding assistants. States decisions, constraints and rationale.
Read this before proposing changes. Where a decision has a rationale below, do not
re-litigate it or suggest the rejected alternative.

---

## What this project is

A trading assistant. Pulls market data, computes technical signals, aggregates news,
and puts an LLM harness on top with tool access so the user can ask questions in plain
language. A multi-agent simulation (MiroFish) produces differentiated positions on a
ticker, which is the distinguishing feature of the project.

---

## Current state

Working Python desktop app, ~9,350 LOC:

| Area | Files | Status |
|---|---|---|
| UI | `ui/overlay.py` (2,486), `ui/chart_widget.py` (1,869) | **Being replaced** |
| AI harness | `analysis/ai_analyzer.py` (879) | Logic ports to C# |
| Signals | `analysis/pattern_detector.py` (878) | **Keep as-is** |
| MiroFish bridge | `analysis/mirofish_bridge.py` (765) | Client ports to C# |
| Orchestration | `main.py` (608) | Replaced by C# tier |
| MCP client | `analysis/tradingview_mcp.py` (534) | Replaced by official C# SDK |
| Agent scoring | `analysis/agent_positions.py` (430) | **Keep as-is** |
| News | `analysis/news.py` (357) | **Keep as-is** |
| Market data | `data/stocks.py` (192) | **Keep**, rework to read local store |

---

## C4 level 1 — system context

What TradeWatch is and what it talks to. TradeWatch is one box at this level.

```mermaid
flowchart TB
    trader["<b>Trader</b><br/><i>[Person]</i><br/>Researches a ticker before taking a position"]

    tw["<b>TradeWatch</b><br/><i>[Software System]</i><br/>Signals, news and multi-agent<br/>positions for a ticker"]

    md["<b>Market data provider</b><br/><i>[External System]</i><br/>Historical and intraday OHLCV"]
    ai["<b>AI providers</b><br/><i>[External System]</i><br/>Anthropic, Azure OpenAI"]
    inf["<b>Inference provider</b><br/><i>[External System]</i><br/>Hosted qwen2.5:32b"]
    mcp["<b>TradingView MCP</b><br/><i>[External System]</i><br/>Chart and screener tools"]

    trader -->|"Asks about a ticker<br/>[HTTPS]"| tw
    tw -->|"Bulk-loads bars on a schedule<br/>[HTTPS]"| md
    tw -->|"Chat and report generation<br/>[HTTPS]"| ai
    tw -->|"Agent reasoning<br/>[OpenAI-compatible HTTPS]"| inf
    tw -->|"Invokes tools<br/>[MCP over stdio]"| mcp

    classDef person fill:#EEEDFE,stroke:#534AB7,color:#26215C
    classDef system fill:#E6F1FB,stroke:#185FA5,color:#042C53
    classDef ext fill:#EFEFEF,stroke:#878787,color:#2C2C2C,stroke-dasharray:4 3
    class trader person
    class tw system
    class md,ai,inf,mcp ext
```

**Key** — purple: person. Blue: the system we build. Grey dashed: external systems we
do not own. Arrows point from caller to callee and are labelled with intent and protocol.

---

## C4 level 2 — containers

Inside TradeWatch. A container is anything separately runnable — an app, a service, a
data store. Nothing here is a class.

```mermaid
flowchart TB
    trader["<b>Trader</b><br/><i>[Person]</i>"]

    subgraph tw[TradeWatch]
        web["<b>Web app</b><br/><i>[React, TypeScript, Vite]</i><br/>Chart, signals, chat.<br/>Renders only"]
        api["<b>Service tier</b><br/><i>[ASP.NET Core]</i><br/>Caching, scheduling, SignalR,<br/>AI harness, MCP client"]
        data["<b>Data service</b><br/><i>[Python, FastAPI]</i><br/>Indicators and news.<br/>Reads the bar store"]
        bars[("<b>Bar store</b><br/><i>[DuckDB over Parquet]</i><br/>OHLCV history")]
        hist[("<b>History store</b><br/><i>[SQLite, EF Core]</i><br/>Reports and agent positions")]
        loader["<b>Bulk loader</b><br/><i>[Python, scheduled]</i><br/>Fills the bar store"]
        mf["<b>Agent simulation</b><br/><i>[MiroFish, Python]</i><br/>Differentiated agent positions"]
        graphStore[("<b>Graph store</b><br/><i>[Neo4j]</i><br/>Agent social graph")]
    end

    md["<b>Market data provider</b><br/><i>[External System]</i>"]
    ai["<b>AI providers</b><br/><i>[External System]</i>"]
    inf["<b>Inference provider</b><br/><i>[External System]</i>"]

    trader -->|"Uses<br/>[HTTPS]"| web
    web -->|"Requests data<br/>[JSON/HTTPS]"| api
    api -->|"Pushes live updates<br/>[SignalR/WebSocket]"| web
    api -->|"Requests indicators and news<br/>[JSON/HTTP]"| data
    api -->|"Reads and writes<br/>[EF Core]"| hist
    api -->|"Requests agent positions<br/>[JSON/HTTP]"| mf
    api -->|"Chat and reports<br/>[HTTPS]"| ai
    data -->|"Reads bars<br/>[SQL]"| bars
    loader -->|"Writes Parquet files"| bars
    loader -->|"Fetches history<br/>[HTTPS]"| md
    mf -->|"Reads and writes<br/>[Bolt]"| graphStore
    mf -->|"Agent reasoning<br/>[OpenAI-compatible HTTPS]"| inf

    classDef person fill:#EEEDFE,stroke:#534AB7,color:#26215C
    classDef container fill:#E6F1FB,stroke:#185FA5,color:#042C53
    classDef store fill:#E1F5EE,stroke:#0F6E56,color:#04342C
    classDef ext fill:#EFEFEF,stroke:#878787,color:#2C2C2C,stroke-dasharray:4 3
    class trader person
    class web,api,data,loader,mf container
    class bars,hist,graphStore store
    class md,ai,inf ext
```

**Key** — purple: person. Blue: application containers. Green: data stores. Grey dashed:
external systems. The box labelled TradeWatch is the system boundary from level 1.

### Diagram conventions

Applied consistently across both levels, per C4:

- Every box carries a **name**, a **[technology]** and a one-line **responsibility**
- Every arrow is labelled with **what it does** and **[the protocol]**
- Arrows point **caller to callee**, never in the direction data happens to flow
- Dashed border means we do not own it
- Levels are never mixed — no classes on a container diagram

A level 3 component diagram would open the service tier alone. Not drawn; add it only
if someone asks to go deeper.

---

## Tier responsibilities

**Web app** — rendering only. React, TypeScript, Vite, Tailwind. Chart is TradingView
`lightweight-charts`. SignalR client for pushed updates. No business logic.

**Service tier** — ASP.NET Core minimal APIs. Owns:
- Caching (`HybridCache`) in front of the data service
- One `BackgroundService` poll loop, not several uncoordinated timers
- SignalR hub pushing updates to clients
- AI provider abstraction (Anthropic, Azure OpenAI) behind one interface, DI-registered
  - The interface is `IChatClient` from `Microsoft.Extensions.AI`. Gemini uses
    Google's client; Azure OpenAI and Ollama share the OpenAI one. Anthropic is not wired up yet
  - Chat streams over SignalR (`/hubs/chat`). Its tools read stored bars and signals only
- MCP client via the official `ModelContextProtocol` SDK
- MiroFish HTTP client
- History and agent positions in SQLite via EF Core

**Data service** — FastAPI. Owns only what has no C# equivalent:
- Indicator computation (`ta`, pandas)
- News aggregation across sources
- Reads from DuckDB; never fetches per request

**Bar store** — DuckDB over Parquet. Columnar, so a query over `close` never reads the
other columns. Filled by the bulk loader on a schedule. The loader owns the market-data
provider adapter; the service reads the same OHLCV schema regardless of provider.

---

## Technology decisions

| Decision | Rationale | Rejected |
|---|---|---|
| Python kept for data and indicators | No credible C# equivalent to yfinance; it is a scraper that breaks when Yahoo changes and is maintained by others. 40 signals with tuned thresholds already work — reimplementing is risk with no user-visible gain | Full C# port |
| C# for the service tier | Where C# is genuinely strongest: async orchestration, caching, SignalR, background services, typed APIs | Node, Python-only |
| React + TypeScript frontend | Best charting ecosystem; `lightweight-charts` is TradingView's own renderer and handles clipping, level-of-detail and pan/zoom | Blazor WASM — weaker charting, JS interop needed anyway |
| SignalR for live updates | Server polls once and pushes; clients stop polling. Fixes the rate-limit problem at the root | Client polling |
| DuckDB + Parquet | Columnar: reads only the columns needed, compresses well. Right shape for scanning millions of bars | SQLite for bars — wrong shape for columnar scans |
| SQLite for history and agent positions | Point lookups and small writes. Different job from DuckDB; both are used | JSON files |
| Hosted LLM endpoint for MiroFish | qwen2.5:32b needs ~20GB at 4-bit. Neither dev machine can serve it usefully. Hosted inference is per-token (~$0.20/1M) against ~$1.42/GPU-hour for a bursty single-user workload | Local Ollama; renting a GPU VM |
| Azure Container Apps | Deployment target. ASP.NET Core serves the built React bundle, so two containers not three | Three separate deployables |

---

## Development environment

Two machines, joined over Tailscale:

| Machine | Spec | Role |
|---|---|---|
| **MacBook Air M4** | 16GB unified, Apple Silicon, fanless | Writing code. IDE, dev servers, browser |
| **ThinkPad L14** | Ryzen 5 5675U, 32GB, Windows | Docker host. Neo4j, MiroFish, long-running services |

Code on the Mac, point services at the ThinkPad's MagicDNS name
(`thinkpad.<tailnet>.ts.net`) rather than a 100.x address.

### Machine constraints

- **Always build images for amd64.** Azure Container Apps runs `linux/amd64`; Docker on
  Apple Silicon defaults to `arm64`. An arm64 image pushes fine and then fails to start
  in Azure with an unhelpful exec format error.
  ```
  docker build --platform linux/amd64 -t <name> .
  ```
- **Nothing heavy runs on the Air.** 16GB does not fit Docker plus Neo4j plus two dev
  servers plus an IDE and a browser. It is fanless, so sustained loads throttle.
- **Neither machine can serve qwen2.5:32b.** The Air lacks the memory; the ThinkPad has
  the RAM but is memory-bandwidth bound at roughly 1–2 tokens/second on CPU, and its
  integrated Vega graphics offer no usable offload.
- `nomic-embed-text` (137M params) runs fine on CPU and stays local.
- `run.bat` is Windows-only and is not used. Start services directly.

### Tailscale gotchas

- Bind published ports to all interfaces. `-p 7474:7474`, never `-p 127.0.0.1:7474:7474`
  — the latter is invisible across the tailnet.
- Windows Firewall blocks inbound by default. Allow traffic on the Tailscale interface.
- Set the ThinkPad to never sleep on AC, or the Mac gets connection-refused with no
  obvious cause.

---

## Constraints — do not violate

- **No market data fetches on the request path.** `/bars`, `/signals` and `/quote` only
  read stored or cached data. The C# background worker does all fetching, for the
  tickers open dashboards are watching, and asks Python to store completed daily
  bars in Parquet for DuckDB to serve.
- **Do not reimplement the indicators.** `pattern_detector.py` stays Python and stays as
  written. If C# ever needs them, validate against golden-master fixtures generated from
  the Python output.
- **Caching lives in the service tier**, as a decorator over the data-service client —
  not scattered through call sites.
- **One poll loop.** A single `BackgroundService`. Do not add per-feature timers.
- **All network calls carry timeouts.** The old code defined `_YFINANCE_TIMEOUT` and never
  applied it; that bug must not survive.
- **No inline styles.** The old UI had 131 `setStyleSheet` calls and two duplicate
  palettes. One theme source, Tailwind classes.
- **MiroFish answers interviews only after its rounds finish.** Poll `env-status` until
  `env_alive` is true. Never count an unreadable answer as a vote. Pick one network in
  `/simulation/start`, not `/create`: preparation waits for both networks' profile files.
- **MiroFish is reached over HTTP only.** The simulation engine is upstream code, not ours.

---

## API contract — data service

Endpoints shape around what the UI needs, not around internal function signatures.
Do not leak pandas structures across the wire.

```
GET /health
GET /quote/{ticker}            -> price, prevClose, change, changePct, asOf
GET /bars/{ticker}             ?period=3mo&interval=1d  -> Bar[]
GET /signals/{ticker}          ?period=3mo&interval=1d  -> Signal[], currentPrice
GET /fundamentals/{ticker}     -> marketCap, pe, beta, sma20/50/200, atr14, week52
GET /news/{ticker}             -> Article[]
GET /agents/{ticker}           -> AgentPosition[], source: "mirofish" | "local"
```

Notes:
- `/quote` is separate from `/fundamentals`. In the old code these were one function,
  which is why a price refresh dragged a year of daily bars with it.
- The initial `/quote` endpoint is in C# and serves the last background-polled quote
  with `asOf`, `checkedAt`, `currency`, and `isMarketOpen`. It reports an unavailable
  quote instead of substituting a historical close.
- `/signals` reads stored bars for the requested period and MIC; no provider call
  or pandas object crosses the API boundary. It requires at least 20 bars and
  returns the last stored close as `currentPrice`.
- The initial `/bars` slice supports daily bars (`1d`) only. `mic` selects the exchange
  segment (default `XNGS`); daily bar dates are exchange-local session dates.
- `/agents` reports `source` so the UI can show whether MiroFish or the local fallback
  answered.
- Set `Cache-Control` on responses: short on `/quote`, long on `/fundamentals`.

---

## Defects in the existing code — must not be carried forward

1. **Auto-refresh wipes the chat.** `_on_analysis_finished` clears `_conversation`, calls
   `clear_chat()` and re-posts the intro on every refresh, including automatic ones.
2. **Chart polls twice every 5 seconds.** `_RT_INTERVAL_MS = 5000`, realtime on by
   default, and `_ChartWorker` issues a second `yf.download` purely to read a live price.
   ~28 Yahoo requests a minute for one ticker, which gets throttled.
3. **No timeouts on yfinance calls**, so a hang strands `_running = True` and silently
   kills all later refreshes.
4. **`_send_to_openclaw` blocks the UI thread** for up to 30s via `subprocess.run`.
5. **News fetched serially** across three sources, up to 10s each.
6. **Relevance scoring recomputed inside the sort comparator**, and it only breaks
   exact-minute ties so it barely affects order.
7. **Stranded screenshot subsystem.** `screenshot_b64` is always `""`, so the vision
   prompts, PIL composition and four config vars are unreachable. Delete rather than port.

---

## Patterns worth keeping from the old code

`ui/chart_widget.py` solved the hard rendering problems already. Carry the ideas over:

- Debounce resize and range recalculation (40ms)
- Throttle high-frequency pointer events
- Discard stale async responses via a fetch id
- Suppress auto-refresh while the user is interacting
- Clip to the visible range; downsample when zoomed out
- Update plot items in place rather than recreating them

General rule learned the hard way: **decouple what the user is doing from what the data
is doing, and never draw more than the screen can show.**

---

## Build order

1. FastAPI `/health` and `/bars` + Dockerfile. Import daily bars directly to Parquet
   with a one-shot loader; never call the provider from the API. Twelve Data is the
   first adapter to trial, not a required provider.
2. Deploy to Azure Container Apps — early, it is the step most likely to surprise
3. Service tier: typed client to the data service, `HybridCache`. ASP.NET Core
   exposes daily `/bars` and `/signals` with separate one-minute in-process caches.
   Both can be tested against the local Python service before deployment.
4. Web app shell with `lightweight-charts`. The first AAPL screen reads daily bars,
   signals, and the independently polled quote through C#. Local development uses
   a Vite proxy; serving the built bundle from ASP.NET Core is a deployment step.
5. SignalR push for watched tickers. Each connection watches one ticker; one C#
   worker polls every watched ticker and pushes a snapshot to its watchers.
   The worker checks a local US exchange calendar and requests Yahoo data through
   Python's internal adapter, which also detects the listing exchange. Minute
   candles serve the headline price and Today view, stay in memory, and are not
   used for signals or MiroFish. Once the close has settled they are reused.
   Daily bars are refreshed once per completed session and stored in Parquet.
   News, company figures and agent positions refresh about every 15 minutes in the
   same loop. C# loads news and figures in parallel, then passes them to
   `IAgentSource`, which scores Python's rule-based personas.
   AI agents are separate and run only when the user asks. `AgentRuns` queues one run
   at a time, and `IAgentTeam` does the work: `AgentDebate` today, a MiroFish client later.
   MiroFish will be a checkbox that adds its votes next to the debate. Votes from different
   sources are never merged or substituted for each other.
   The day trader is one agent with its own queue, built on the same `BackgroundRuns` and
   `AgentModel` classes. `ICrowdSource` supplies its posts: `StockTwits` today, with X possible
   later. C# filters spam and calculates the time left, VWAP and levels, because models get
   those wrong. `DayTrader.Check` then rejects plans that break the price rules.
6. GitHub Actions CI — C#, Python, frontend
7. Tests
8. Schedule and expand the bulk loader; finish migrating legacy desktop data paths
   without porting or changing the existing indicator calculations.

Each step should leave something that runs.

---

## Out of scope for now

- **Agent accountability** — logging each agent's position and thesis, then scoring
  against subsequent price action. The most valuable future feature, but it needs
  historical outcomes to score against. Revisit once the bar store exists.
- Backtesting and parameter sweeps. Depends on the local data store.
- Key Vault, cloud history storage. `.env` and local SQLite are correct at this scale.
