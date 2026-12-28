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

| Area | Where | Notes |
|---|---|---|
| Web app | `web_app/` | React dashboard, rendering only |
| Service tier | `service_tier/` | Worker, caching, live updates, AI chat, debate and day trader |
| Data service | `data_service/` | Yahoo adapter and bar store |
| Signals, news, rule-based votes | `analysis/` | **Keep in Python** |
| MiroFish client | `analysis/mirofish_bridge.py` | Tested but not connected yet. Its logic ports to C# |

The project began as a PyQt6 desktop app, which has been removed. It is still in the git history.

---

## C4 level 1 — system context

![TradeWatch and the systems it talks to](docs/architecture-context.svg)

## C4 level 2 — containers

A container is anything separately runnable: an app, a service or a data store.

![The parts inside TradeWatch](docs/architecture-containers.svg)

Dashed orange boxes are planned and don't exist yet.

### Diagram conventions

Applied consistently across both levels, per C4:

- Every box carries a **name**, a **[technology]** and a one-line **responsibility**
- Every arrow is labelled with **what it does** and **[the protocol]**
- Arrows point **caller to callee**, never in the direction data happens to flow
- Grey boxes are systems we do not own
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
- `dev.sh` starts all three services on the Mac.

### Tailscale gotchas

- Bind published ports to all interfaces. `-p 7474:7474`, never `-p 127.0.0.1:7474:7474`
  — the latter is invisible across the tailnet.
- Windows Firewall blocks inbound by default. Allow traffic on the Tailscale interface.
- Set the ThinkPad to never sleep on AC, or the Mac gets connection-refused with no
  obvious cause.

---

## Constraints — do not violate

- **One person per copy.** Everyone runs their own instance with their own keys. There is no login,
  and people sharing a copy would share AI credits, runs and pasted posts. A hosted copy, such as a
  private demo, must sit behind a login that only lets its owner and invited people in, with a
  spending cap set at the AI provider. Only the web tier may be reachable; the data service stays internal.
- **Services answer only to known host names.** Set `AllowedHosts` (C#), `AllowedOrigins__0` (C#) and
  `TRADEWATCH_ALLOWED_HOSTS` (Python) when a service runs under another name.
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
- **All network calls carry timeouts.** A hang without one silently stops every later refresh.
- **No inline styles.** One theme source, Tailwind classes.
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
- `/quote` is separate from `/fundamentals`. When these were one function,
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

## Chart patterns worth following

If the charts grow beyond what `lightweight-charts` handles by itself:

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
8. Schedule and expand the bulk loader without changing the indicator calculations.

Each step should leave something that runs.

---

## Out of scope for now

- **Agent accountability** — logging each agent's position and thesis, then scoring
  against subsequent price action. The most valuable future feature, but it needs
  historical outcomes to score against. Revisit once the bar store exists.
- Backtesting and parameter sweeps. Depends on the local data store.
- Key Vault, cloud history storage. User Secrets and local SQLite are correct at this scale.
