<div align="center">

<img width="640" alt="TradeWatch" src="https://github.com/user-attachments/assets/2dccbfa9-98d4-4e21-9d32-e841886085aa" />

**Live prices, technical signals, news and AI chat for any US stock or ETF, running on your own computer.**

![.NET 10](https://img.shields.io/badge/.NET-10-512BD4?logo=dotnet&logoColor=white)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-087EA4?logo=react&logoColor=white)

[Quick start](#quick-start) · [Architecture](#architecture) · [API](#api) · [Contributing](#contributing) · [Roadmap](#roadmap)

</div>

![TradeWatch dashboard showing MSFT with its price, key stats, daily chart and technical signals](docs/dashboard.png)

> [!IMPORTANT]
> TradeWatch is for research and learning. It isn't financial advice. Market data comes
> from Yahoo Finance through an unofficial library, and may be delayed, wrong or unavailable.

## Features

- **Any US ticker.** Search a stock or ETF; its exchange is detected for you.
- **Live price and charts.** Three months of daily candles, plus today's one-minute candles.
  Prices update about once a minute while the market is open.
- **Technical signals.** RSI, MACD, ADX, OBV, Bollinger Bands, support and resistance,
  candlestick patterns and more.
- **News and company stats.** Recent headlines, market cap, P/E, beta and 52-week range.
- **Agent positions.** Ten trading styles vote bullish, bearish or neutral and show their
  reasoning. They follow fixed rules; they aren't AI.
- **AI chat (optional).** Ask about the ticker you're viewing. Answers use the data on the page.
- **No API key needed** for anything except the AI chat.

## Quick start

You need macOS or Linux with:

- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python 3.13 for you
- [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0)
- [Node.js 22.12+](https://nodejs.org/)

```sh
git clone https://github.com/picfire/TradeWatch.git
cd TradeWatch
(cd web_app && npm ci)   # first time only
bash dev.sh
```

When you see **TradeWatch is ready**, open <http://localhost:5173> and search for a ticker.
Press `Ctrl+C` to stop everything.

### Turn on the AI chat

The chat works with Google Gemini or any OpenAI-compatible API. Settings are kept in
[.NET User Secrets](https://learn.microsoft.com/aspnet/core/security/app-secrets), outside the
repository. For Gemini, create a key in [Google AI Studio](https://aistudio.google.com/apikey), then run:

```zsh
dotnet user-secrets set Ai:Endpoint "https://generativelanguage.googleapis.com/v1beta/openai" --project service_tier
dotnet user-secrets set Ai:Model "gemini-3.5-flash-lite" --project service_tier
read -rs 'key?Paste your API key: ' && printf '{"Ai:ApiKey":"%s"}' "$key" | dotnet user-secrets set --project service_tier; unset key
```

The last line is for zsh. In bash, use `read -rsp 'Paste your API key: ' key` for its first part.
Restart `dev.sh` afterwards.

| Provider | `Ai:Endpoint` | `Ai:Model` |
|---|---|---|
| Google Gemini | as above | a Gemini model name |
| Azure OpenAI | `https://YOUR-RESOURCE.openai.azure.com` | your deployment name |
| Ollama (local) | `http://localhost:11434/v1` | a pulled model that supports tools; no key needed |

Each question sends the ticker, its data and up to 16 recent messages to the provider you choose,
which may charge for it.

### Other settings

All optional. Set them in your shell before running `dev.sh`.

| Variable | What it does |
|---|---|
| `NEWS_API_KEY` | Adds headlines from [NewsAPI](https://newsapi.org/) |
| `POLYGON_API_KEY` | Adds headlines and sentiment from [Polygon](https://polygon.io/) |
| `TRADEWATCH_BAR_DIR` | Where daily bars are stored (default `market-bars/`) |
| `AllowedOrigins__0` | The dashboard's address, if it isn't `localhost:5173` |

## Architecture

These diagrams follow the [C4 model](https://c4model.com/): the first shows what TradeWatch talks
to, and the second looks inside it. **Dashed orange boxes are planned and don't exist yet.**

### Level 1: system context

```mermaid
flowchart TB
    trader["<b>Trader</b><br/><i>[Person]</i><br/>Researches a ticker before<br/>taking a position"]

    tw["<b>TradeWatch</b><br/><i>[Software System]</i><br/>Prices, signals, news, agent<br/>positions and chat for a ticker"]

    yahoo["<b>Yahoo Finance</b><br/><i>[External System]</i><br/>Prices, history, company<br/>figures and news"]
    ai["<b>AI provider</b><br/><i>[External System]</i><br/>Gemini, Azure OpenAI or Ollama"]
    inf["<b>Inference provider</b><br/><i>[External System, planned]</i><br/>Hosted model for the simulation"]

    trader -->|"Asks about a ticker<br/>[HTTP]"| tw
    tw -->|"Fetches market data and news<br/>[HTTPS]"| yahoo
    tw -->|"Answers chat questions<br/>[HTTPS]"| ai
    tw -.->|"Agent reasoning<br/>[HTTPS]"| inf

    classDef person fill:#EEEDFE,stroke:#534AB7,color:#26215C
    classDef system fill:#E6F1FB,stroke:#185FA5,color:#042C53
    classDef ext fill:#EFEFEF,stroke:#878787,color:#2C2C2C
    classDef planned fill:#FFF4E5,stroke:#B25E00,color:#5C3000,stroke-dasharray:5 4
    class trader person
    class tw system
    class yahoo,ai ext
    class inf planned
```

### Level 2: containers

The grey outline is TradeWatch itself; everything outside it belongs to someone else.

```mermaid
flowchart TB
    trader["<b>Trader</b><br/><i>[Person]</i>"]

    subgraph tw[" "]
        name["<b>TradeWatch</b><br/><i>[Software System]</i>"]
        web["<b>Web app</b><br/><i>[React, TypeScript, Vite]</i><br/>Charts, panels and chat"]
        api["<b>Service tier</b><br/><i>[ASP.NET Core]</i><br/>Worker, caching, live<br/>updates and AI chat"]
        data["<b>Data service</b><br/><i>[Python, FastAPI]</i><br/>Yahoo adapter, indicators,<br/>news and agent rules"]
        hist[("<b>History store</b><br/><i>[SQLite, planned]</i><br/>Past agent positions")]
        mf["<b>Agent simulation</b><br/><i>[MiroFish, planned]</i><br/>AI agents that<br/>debate a ticker"]
        bars[("<b>Bar store</b><br/><i>[DuckDB, Parquet]</i><br/>Daily price history")]
    end

    yahoo["<b>Yahoo Finance</b><br/><i>[External System]</i>"]
    ai["<b>AI provider</b><br/><i>[External System]</i>"]

    trader -->|"Uses<br/>[HTTP]"| web
    name ~~~ data
    web -->|"Data and live updates<br/>[JSON/HTTP, SignalR]"| api
    api -->|"Requests data<br/>[JSON/HTTP]"| data
    api -.->|"Saves positions<br/>[EF Core]"| hist
    api -.->|"Requests positions<br/>[JSON/HTTP]"| mf
    data -->|"Reads and writes<br/>[SQL]"| bars
    data --->|"Fetches<br/>[HTTPS]"| yahoo
    api ---->|"Chat<br/>[HTTPS]"| ai

    classDef person fill:#EEEDFE,stroke:#534AB7,color:#26215C
    classDef container fill:#E6F1FB,stroke:#185FA5,color:#042C53
    classDef store fill:#E1F5EE,stroke:#0F6E56,color:#04342C
    classDef ext fill:#EFEFEF,stroke:#878787,color:#2C2C2C
    classDef planned fill:#FFF4E5,stroke:#B25E00,color:#5C3000,stroke-dasharray:5 4
    classDef title fill:none,stroke:none
    class trader person
    class web,api,data container
    class bars store
    class yahoo,ai ext
    class hist,mf planned
    class name title
    style tw fill:none,stroke:#878787
```

**What happens when you search a ticker**

1. The web app asks the C# service to watch it over SignalR.
2. One background worker fetches the price first, then two years of daily bars, then news and stats.
3. Each result is pushed to your browser as it arrives.
4. While you keep the page open, the price refreshes about every minute and the news about every
   15 minutes. After the market closes, the final candles are reused.

Opening a page never calls Yahoo directly. Only the worker does, which keeps the number of requests
low. The reasons behind this design, and the full target architecture, are in
[ARCHITECTURE.md](ARCHITECTURE.md).

## Project structure

| Path | What's there |
|---|---|
| `web_app/` | React dashboard |
| `service_tier/` | C# service: worker, caching, SignalR and AI chat |
| `service_tier.Tests/` | C# tests |
| `data_service/` | Python service: Yahoo adapter, bar store and its tests |
| `analysis/` | Indicators, news and agent rules, shared with the old desktop app |
| `dev.sh` | Starts all three services |
| `main.py`, `ui/`, `config.py` | [Old desktop app](#the-old-desktop-app) |

## API

The C# service runs on `http://127.0.0.1:5080`. Ready-made requests are in
[MarketData.http](service_tier/MarketData.http).

| Endpoint | Returns |
|---|---|
| `GET /health` | Whether the service is up |
| `GET /quote/{ticker}` | The latest price, while a dashboard is watching that ticker |
| `GET /bars/{ticker}?mic=XNGS&period=3mo` | Stored daily bars |
| `GET /signals/{ticker}?mic=XNGS&period=3mo` | Signals calculated from those bars |
| `/hubs/quotes`, `/hubs/chat` | SignalR hubs for live updates and chat |

`period` is `1mo`, `3mo`, `6mo` or `1y`. `mic` is the exchange's
[market identifier code](https://www.iso20022.org/market-identifier-codes) and defaults to `XNGS`
(Nasdaq), so pass it for other exchanges, such as `XNYS` for NYSE. Bars exist once a ticker has been
opened in the dashboard.

## Contributing

Contributions are welcome, from bug reports to new features.

1. For anything bigger than a small fix, [open an issue](https://github.com/picfire/TradeWatch/issues) first.
2. Fork the repository and create a branch.
3. Make your change, add tests and run the checks.
4. Open a pull request that says what changed and why.

[CONTRIBUTING.md](CONTRIBUTING.md) covers the setup, the checks and the design rules to follow.

## Roadmap

- [x] Live prices, charts and signals for any US ticker
- [x] News, company stats and rule-based agents
- [x] AI chat
- [ ] AI agents that debate a ticker
- [ ] Saved history of agent positions
- [ ] Automatic checks on GitHub
- [ ] [MiroFish](https://github.com/nikmcfly/MiroFish-Offline) agent simulation
- [ ] Cloud hosting

## Troubleshooting

| Problem | Fix |
|---|---|
| `Port 8000 is already in use` | TradeWatch is already running. Press `Ctrl+C` in its terminal, then run `dev.sh` again |
| `Frontend dependencies are missing` | Run `(cd web_app && npm ci)` |
| "Yahoo has no data" or "not listed on a supported US exchange" | Check the symbol. Over-the-counter, crypto and non-US listings aren't supported |
| "Yahoo is unavailable right now" | Yahoo may be limiting requests. TradeWatch keeps the last price and retries |
| "AI chat isn't set up yet" | Follow [Turn on the AI chat](#turn-on-the-ai-chat) and restart |
| "The AI model is overloaded" | Try again shortly, or set `Ai:Model` to another model |

## The old desktop app

TradeWatch began as a PyQt6 desktop app. It's being replaced by the web dashboard and only gets
fixes, but it still has AI reports and an optional connection to a MiroFish server. To run it:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # then add your own keys
python main.py
```

Its settings are explained in [.env.example](.env.example). On Windows, `run.bat` starts it.

## Security

Never commit API keys. To report a vulnerability, follow [SECURITY.md](SECURITY.md) instead of
opening a public issue.

## Acknowledgements

- [yfinance](https://github.com/ranaroussi/yfinance) for market data
- [Lightweight Charts](https://github.com/tradingview/lightweight-charts) by TradingView
- [MiroFish-Offline](https://github.com/nikmcfly/MiroFish-Offline), a separate AGPL-3.0 project that isn't included here
