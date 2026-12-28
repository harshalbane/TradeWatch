"""
AI Analyzer using Claude Vision + Text.
1. Detect the current ticker symbol from the screenshot.
2. Analyze chart patterns, trend, support/resistance.
3. Synthesize stock data + news into a full trading insight report.
"""

import os
import json
import re
import textwrap
import sys
from pathlib import Path
from typing import Optional
import anthropic
import requests

try:
    from config import (
        AI_PROVIDER,
        CLAUDE_MODEL,
        OLLAMA_HOST,
        OLLAMA_VISION_MODEL,
        OLLAMA_TEXT_MODEL,
        OLLAMA_TIMEOUT_SEC,
        TRADINGVIEW_MCP_ENABLED,
        TRADINGVIEW_MCP_AUTO,
    )
except ModuleNotFoundError:
    # Allow running from subfolders (for quick local module tests).
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from config import (
        AI_PROVIDER,
        CLAUDE_MODEL,
        OLLAMA_HOST,
        OLLAMA_VISION_MODEL,
        OLLAMA_TEXT_MODEL,
        OLLAMA_TIMEOUT_SEC,
        TRADINGVIEW_MCP_ENABLED,
        TRADINGVIEW_MCP_AUTO,
    )
from analysis.tradingview_mcp import (
    TradingViewMCPError,
    call_tradingview_tool,
    get_tradingview_runtime_status,
    list_tradingview_tools,
)

from analysis.scratchpad import (
    log_ticker_detected, log_chart_analysis, log_report, log_chat, log_error, log_model_route
)


def get_client() -> anthropic.Anthropic:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set in environment / .env file")
    return anthropic.Anthropic(api_key=api_key)


def _img_block(b64: str) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": b64,
        },
    }


def _provider() -> str:
    return (AI_PROVIDER or "anthropic").strip().lower()


def _parse_tv_command(user_message: str, default_ticker: str) -> dict | None:
    text = (user_message or "").strip()
    if not text.startswith("/tv"):
        return None

    if text == "/tv-tools":
        return {"kind": "tools"}

    if text == "/tv-status":
        return {"kind": "status"}

    if text.startswith("/tv-price"):
        parts = text.split()
        symbol = (parts[1] if len(parts) > 1 else default_ticker).strip().upper()
        return {
            "kind": "tool",
            "tool": "yahoo_price",
            "arguments": {"symbol": symbol},
        }

    if text.startswith("/tv "):
        payload = text[4:].strip()
        if not payload:
            return {
                "kind": "error",
                "message": (
                    "Missing tool name. Use /tv-tools to list tools, then run:\n"
                    "/tv <tool_name> {\"arg\":\"value\"}"
                ),
            }

        tool_name, _, args_raw = payload.partition(" ")
        tool_name = tool_name.strip()
        args_raw = args_raw.strip()
        args: dict = {}
        if args_raw:
            try:
                loaded = json.loads(args_raw)
            except json.JSONDecodeError as e:
                return {
                    "kind": "error",
                    "message": f"Invalid JSON arguments for /tv command: {e}",
                }
            if not isinstance(loaded, dict):
                return {
                    "kind": "error",
                    "message": "JSON arguments must be an object, e.g. {\"symbol\":\"AAPL\"}",
                }
            args = loaded

        return {"kind": "tool", "tool": tool_name, "arguments": args}

    return {
        "kind": "error",
        "message": (
            "Unknown TradingView command. Use one of:\n"
            "- /tv-tools\n"
            "- /tv-status\n"
            "- /tv-price AAPL\n"
            "- /tv <tool_name> {\"arg\":\"value\"}"
        ),
    }


def _format_tv_status(status: dict) -> str:
    mcp = status.get("mcp", {}) if isinstance(status, dict) else {}
    direct = status.get("direct_backend", {}) if isinstance(status, dict) else {}
    probe = status.get("probe", {}) if isinstance(status, dict) else {}
    services = status.get("services", []) if isinstance(status, dict) else []

    lines = [
        "## TradingView MCP Status",
        "",
        f"- MCP enabled: **{'yes' if mcp.get('enabled') else 'no'}**",
        f"- Auto intent mode: **{'yes' if mcp.get('auto_mode') else 'no'}**",
        f"- Command: `{mcp.get('command', 'N/A')}`",
        f"- Command in PATH: **{'yes' if mcp.get('command_found') else 'no'}**",
    ]

    cmd_path = str(mcp.get("command_path", "")).strip()
    if cmd_path:
        lines.append(f"- Command path: `{cmd_path}`")
    lines.append(f"- Launch ready: **{'yes' if mcp.get('launch_ready') else 'no'}**")
    launch_cmd = str(mcp.get("launch_command", "")).strip()
    if launch_cmd:
        lines.append(f"- Resolved launch: `{launch_cmd}`")
    lines.append(f"- Args: `{mcp.get('args', '')}`")
    lines.append(f"- Timeout: **{mcp.get('timeout_sec', 'N/A')}s**")
    lines.append(f"- Direct backend available: **{'yes' if direct.get('available') else 'no'}**")
    lines.append("")

    if isinstance(probe, dict):
        if probe.get("ok"):
            lines.append(f"- MCP probe: **ok** ({probe.get('tool_count', 0)} tools discovered)")
            sample = probe.get("sample_tools", []) or []
            if sample:
                lines.append("- Sample tools:")
                for t in sample[:8]:
                    lines.append(f"  - `{t}`")
        else:
            lines.append(f"- MCP probe: **failed** ({probe.get('error', 'unknown error')})")

    lines.extend(["", "### Outbound Services"])
    if isinstance(services, list) and services:
        for svc in services:
            if not isinstance(svc, dict):
                continue
            name = str(svc.get("name", "service"))
            active = "active" if svc.get("active") else "inactive"
            auth = "auth required" if svc.get("auth_required") else "no auth"
            required = "required" if svc.get("required") else "optional"
            ready_note = ""
            if "ready" in svc:
                ready_note = ", ready" if svc.get("ready") else ", missing creds"
            lines.append(f"- **{name}**: {active}, {required}, {auth}{ready_note}")

    lines.append("")
    lines.append("### Commands")
    lines.append("- `/tv-tools`")
    lines.append("- `/tv-status`")
    lines.append("- `/tv-price AAPL`")
    lines.append("- `/tv <tool> {\"arg\":\"value\"}`")
    return "\n".join(lines)


def _pretty_tv_output_text(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if not text:
        return "(no output)"

    try:
        parsed = json.loads(text)
        return json.dumps(parsed, ensure_ascii=True, indent=2, default=str)
    except Exception:
        pass

    return text


def _format_tv_tool_reply(tool_name: str, tool_args: dict, tool_result: dict) -> str:
    mode = str(tool_result.get("mode", "mcp-stdio"))
    result_text = _pretty_tv_output_text(tool_result.get("text", ""))
    if len(result_text) > 12000:
        result_text = result_text[:12000] + "\n... (truncated)"

    return "\n".join([
        f"## TradingView MCP: `{tool_name}`",
        "",
        f"- Mode: **{mode}**",
        f"- Arguments: `{json.dumps(tool_args, ensure_ascii=True)}`",
        "",
        "```json",
        result_text,
        "```",
    ])


def _extract_symbol_hint(text: str, default_ticker: str) -> str:
    tokens = re.findall(r"\b[A-Za-z]{1,6}(?:-[A-Za-z]{3})?\b|\^[A-Za-z]{1,6}|[A-Za-z]{2,6}=X", text)
    banned = {
        "ANALYZE", "ANALYSIS", "COMBINED", "MARKET", "SNAPSHOT", "PRICE", "QUOTE",
        "BACKTEST", "COMPARE", "STRATEGY", "STRATEGIES", "FOR", "WITH", "THE", "AND",
    }
    for tok in tokens:
        up = tok.upper()
        if up in banned:
            continue
        if 1 <= len(up) <= 10:
            return up
    return (default_ticker or "SPY").upper()


def _infer_tv_intent(user_message: str, default_ticker: str) -> dict | None:
    if not TRADINGVIEW_MCP_AUTO:
        return None

    text = (user_message or "").strip()
    if not text or text.startswith("/"):
        return None

    lower = text.lower()
    symbol = _extract_symbol_hint(text, default_ticker)

    if "market snapshot" in lower or lower in {"snapshot", "market"}:
        return {"kind": "tool", "tool": "market_snapshot", "arguments": {}}

    if any(k in lower for k in ["price", "quote", "last price"]):
        return {"kind": "tool", "tool": "yahoo_price", "arguments": {"symbol": symbol}}

    if "combined" in lower and any(k in lower for k in ["analysis", "analyze", "signal"]):
        return {"kind": "tool", "tool": "combined_analysis", "arguments": {"symbol": symbol}}

    if "sentiment" in lower:
        return {"kind": "tool", "tool": "market_sentiment", "arguments": {"symbol": symbol}}

    if "news" in lower:
        return {"kind": "tool", "tool": "financial_news", "arguments": {"symbol": symbol}}

    if "backtest" in lower:
        strategy = "rsi"
        for candidate in ["rsi", "bollinger", "macd", "ema_cross", "supertrend", "donchian"]:
            if candidate in lower:
                strategy = candidate
                break
        period = "1y"
        if "2 year" in lower or "2y" in lower:
            period = "2y"
        elif "6 month" in lower or "6m" in lower:
            period = "6mo"
        return {
            "kind": "tool",
            "tool": "backtest_strategy",
            "arguments": {"symbol": symbol, "strategy": strategy, "period": period},
        }

    if "compare" in lower and "strateg" in lower:
        period = "1y"
        if "2 year" in lower or "2y" in lower:
            period = "2y"
        return {
            "kind": "tool",
            "tool": "compare_strategies",
            "arguments": {"symbol": symbol, "period": period},
        }

    return None


def _run_tv_command(user_message: str, ticker: str) -> dict | None:
    command = _parse_tv_command(user_message=user_message, default_ticker=ticker)
    if command is None and TRADINGVIEW_MCP_ENABLED:
        command = _infer_tv_intent(user_message=user_message, default_ticker=ticker)
    if command is None:
        return None

    if not TRADINGVIEW_MCP_ENABLED:
        return {
            "handled": True,
            "ok": False,
            "reply": "TradingView MCP is disabled. Set TRADINGVIEW_MCP_ENABLED=1 to enable it.",
        }

    kind = command.get("kind")
    if kind == "error":
        return {"handled": True, "ok": False, "reply": command.get("message", "Invalid /tv command")}

    if kind == "status":
        status = get_tradingview_runtime_status()
        return {"handled": True, "ok": True, "reply": _format_tv_status(status)}

    if kind == "tools":
        try:
            tools = list_tradingview_tools()
        except TradingViewMCPError as e:
            return {
                "handled": True,
                "ok": False,
                "reply": f"TradingView MCP tools listing failed: {e}",
            }

        if not tools:
            return {"handled": True, "ok": True, "reply": "TradingView MCP returned no tools."}

        lines = ["TradingView MCP tools:"]
        for tool in tools:
            name = str(tool.get("name", ""))
            desc = str(tool.get("description", "")).strip()
            if desc:
                lines.append(f"- {name}: {desc}")
            else:
                lines.append(f"- {name}")
        lines.append("")
        lines.append('Run one with: /tv <tool_name> {"arg":"value"}')
        return {"handled": True, "ok": True, "reply": "\n".join(lines)}

    tool_name = str(command.get("tool", "")).strip()
    tool_args = command.get("arguments", {}) or {}
    explicit_slash_command = (user_message or "").strip().startswith("/")
    try:
        tool_result = call_tradingview_tool(name=tool_name, arguments=tool_args)
    except TradingViewMCPError as e:
        return {
            "handled": True,
            "ok": False,
            "reply": f"TradingView MCP tool call failed: {e}",
        }

    raw_text = (tool_result.get("text") or "").strip()
    compact_text = textwrap.shorten(raw_text.replace("\n", " "), width=5000, placeholder=" ...")
    context = (
        "TradingView MCP tool output:\n"
        f"- Tool: {tool_name}\n"
        f"- Arguments: {json.dumps(tool_args, ensure_ascii=True)}\n"
        f"- Output:\n{compact_text}"
    )

    payload = {
        "handled": True,
        "ok": True,
        "context": context,
        "tool": tool_name,
        "arguments": tool_args,
    }

    # For explicit slash commands, return the raw MCP response directly in markdown.
    if explicit_slash_command:
        payload["reply"] = _format_tv_tool_reply(tool_name=tool_name, tool_args=tool_args, tool_result=tool_result)

    return payload


def _anthropic_vision_prompt(screenshot_b64: str, prompt: str, max_tokens: int) -> str:
    client = get_client()
    message = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=max_tokens,
        messages=[{
            "role": "user",
            "content": [
                _img_block(screenshot_b64),
                {"type": "text", "text": prompt},
            ],
        }],
    )
    return message.content[0].text.strip()


def _ollama_chat(messages: list[dict], model: str) -> str:
    url = f"{OLLAMA_HOST.rstrip('/')}/api/chat"
    resp = requests.post(
        url,
        json={
            "model": model,
            "messages": messages,
            "stream": False,
        },
        timeout=OLLAMA_TIMEOUT_SEC,
    )
    resp.raise_for_status()
    data = resp.json()
    return (data.get("message") or {}).get("content", "").strip()


def _ollama_vision_prompt(screenshot_b64: str, prompt: str, model: Optional[str] = None) -> str:
    return _ollama_chat(
        messages=[{
            "role": "user",
            "content": prompt,
            "images": [screenshot_b64],
        }],
        model=model or OLLAMA_VISION_MODEL,
    )


def _vision_prompt(screenshot_b64: str, prompt: str, max_tokens: int) -> str:
    if _provider() == "ollama":
        log_model_route("vision", "ollama", OLLAMA_VISION_MODEL)
        return _ollama_vision_prompt(screenshot_b64, prompt)
    log_model_route("vision", "anthropic", CLAUDE_MODEL)
    return _anthropic_vision_prompt(screenshot_b64, prompt, max_tokens=max_tokens)


def _normalize_ticker(raw: str) -> Optional[str]:
    cleaned = (raw or "").upper().strip()
    if not cleaned:
        return None

    candidates = re.findall(r"/[A-Z]{1,3}|[A-Z]{1,6}", cleaned)
    banned = {
        "UNKNOWN", "THINKORSWIM", "CHART", "TICKER", "SYMBOL",
        "THE", "THIS", "IMAGE", "SCREENSHOT",
    }
    for token in candidates:
        if token not in banned:
            return token

    # Fallback for strict single-token responses
    ticker = "".join(c for c in cleaned if c.isalnum() or c == "/")
    if ticker and ticker != "UNKNOWN":
        return ticker
    return None


def detect_ticker(screenshot_b64: str) -> Optional[str]:
    """
    Use Claude Vision to extract the current ticker symbol shown in ThinkorSwim.
    Returns the ticker string (e.g. 'AAPL') or None if not found.
    """
    try:
        raw = _vision_prompt(
            screenshot_b64=screenshot_b64,
            max_tokens=64,
            prompt=(
                "This is a ThinkorSwim screenshot. Find the active ticker symbol — "
                "look in the chart title bar, the symbol entry box, or the top-left of the chart. "
                "Output ONLY the ticker symbol itself (e.g. AAPL, TSLA, SPY, /ES, QQQ). "
                "For futures include the slash (e.g. /ES, /NQ). "
                "If you cannot find a clear ticker symbol, output: UNKNOWN"
            ),
        )

        result = _normalize_ticker(raw)
        log_ticker_detected(result or "UNKNOWN", raw)
        return result

    except Exception as e:
        log_error("detect_ticker", str(e))
        raise


def is_chart_image(screenshot_b64: str) -> tuple[bool, str]:
    """Validate that the screenshot is actually a trade/chart view before analysis continues."""
    try:
        raw = _vision_prompt(
            screenshot_b64=screenshot_b64,
            max_tokens=96,
            prompt=(
                "You are validating a screenshot before stock-chart analysis. "
                "Decide whether this image clearly shows a ThinkorSwim price chart suitable for technical analysis.\n\n"
                "Reply in exactly one line using this format:\n"
                "CHART | short reason\n"
                "or\n"
                "NOT_CHART | short reason\n\n"
                "A valid chart should visibly contain candles or bars, a price axis, and an actual chart panel. "
                "If the image is mostly menus, watchlists, blank space, a browser, settings, or any non-chart content, return NOT_CHART."
            ),
        )

        status, _, reason = raw.partition("|")
        is_chart = status.strip().upper().startswith("CHART")
        return is_chart, (reason.strip() or raw)
    except Exception as e:
        log_error("is_chart_image", str(e))
        raise


def analyze_chart(screenshot_b64: str, ticker: str) -> str:
    """
    Use Claude Vision to analyze the chart for patterns, trend, and key levels.
    Returns a markdown-formatted analysis string with specific price values.
    """
    try:
        result = _vision_prompt(
            screenshot_b64=screenshot_b64,
            max_tokens=1200,
            prompt=(
                f"You are an expert technical analyst. Analyze this ThinkorSwim chart for {ticker}.\n\n"
                "Read the actual price values from the chart axes — use exact numbers, not approximations.\n\n"
                "Provide a concise technical analysis covering:\n\n"
                "**Timeframe & Trend**\n"
                "State the visible timeframe (e.g. 5-min, daily). "
                "Describe the current trend direction and strength (strong/moderate/weak uptrend/downtrend/ranging).\n\n"
                "**Chart Patterns**\n"
                "List any visible patterns (flags, wedges, triangles, H&S, double top/bottom, cup & handle, etc.). "
                "For each: name, exact location on chart, what candles/levels on the screenshot support that read, and measured move target price if the pattern completes.\n\n"
                "**Key Price Levels**\n"
                "List the 3-5 most important support and resistance levels with exact prices from the chart.\n\n"
                "**Indicators**\n"
                "Comment on any visible indicators (moving averages with their values, RSI level, MACD state, volume trend, VWAP).\n\n"
                "**Candlestick Signals**\n"
                "Note any significant recent candle patterns (engulfing, doji, hammer, shooting star, etc.) and point to where they appear in the screenshot.\n\n"
                "**Bias**\n"
                "State: Bullish / Bearish / Neutral. Never state a probability or how confident you are.\n\n"
                "Be specific with every price level. Use markdown formatting."
            ),
        )
        log_chart_analysis(ticker, result)
        return result

    except Exception as e:
        log_error("analyze_chart", str(e))
        raise


def _extract_json_array(text: str) -> list[dict]:
    match = re.search(r'\[.*\]', text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def detect_pattern_regions(screenshot_b64: str, ticker: str, chart_analysis: str = "") -> list[dict]:
    """
    Ask Claude for up to 3 key pattern regions using normalized coordinates.
    Output format per item:
    {"title": str, "label": str, "description": str, "x": int, "y": int, "width": int, "height": int, "outline": [{"x": int, "y": int}, ...]}
    All coordinates are normalized to 0..1000 relative to the screenshot.
    """
    try:
        raw = _vision_prompt(
            screenshot_b64=screenshot_b64,
            max_tokens=900,
            prompt=(
                f"You are reviewing a ThinkorSwim chart for {ticker}.\n\n"
                f"Current chart analysis summary:\n{chart_analysis[:1200] if chart_analysis else 'No prior summary provided.'}\n\n"
                "Find up to 3 of the most important visible chart-pattern areas to zoom in on. "
                "Examples: bear flag, rising wedge break, double top, failed breakout, support retest, reversal candle cluster.\n\n"
                "Return JSON ONLY as an array. No prose, no markdown fences.\n"
                "Each item must be:\n"
                "{\n"
                '  "title": "short specific title with the pattern and level",\n'
                '  "label": "short overlay label including the pattern plus a key level or location",\n'
                '  "description": "one sentence describing exactly what is happening in this region and why it matters now",\n'
                '  "x": 0-1000,\n'
                '  "y": 0-1000,\n'
                '  "width": 0-1000,\n'
                '  "height": 0-1000,\n'
                '  "outline": [{"x": 0-1000, "y": 0-1000}, {"x": 0-1000, "y": 0-1000}]\n'
                "}\n\n"
                "Rules:\n"
                "- If any actionable pattern is visible, you must return at least one region.\n"
                "- The label text will be drawn directly on the chart image, so it must be short, specific, and useful to a trader.\n"
                "- Coordinates are the top-left corner plus width/height, normalized to the full screenshot from 0 to 1000.\n"
                "- The outline must trace the actual pattern area as a polygon or polyline, not a random box.\n"
                "- Outline the real candles/structure for the pattern being discussed, not just the general area around it.\n"
                "- Keep each crop large enough to clearly show the pattern and nearby candles/levels.\n"
                "- Prefer the most actionable pattern areas mentioned in the analysis.\n"
                "- Make labels concrete, for example: 'Bear Flag under 8.44', 'Rejection at 2.95', or 'Support retest near 4.88'.\n"
                "- If no clear regions exist, return []."
            ),
        )
        regions = _extract_json_array(raw)

        cleaned: list[dict] = []
        for item in regions[:3]:
            if not isinstance(item, dict):
                continue
            try:
                cleaned.append({
                    "title": str(item.get("title", "Pattern")).strip()[:110],
                    "label": str(item.get("label", "Pattern")).strip()[:48],
                    "description": str(item.get("description", "")).strip()[:220],
                    "x": max(0, min(1000, int(float(item.get("x", 0))))),
                    "y": max(0, min(1000, int(float(item.get("y", 0))))),
                    "width": max(80, min(1000, int(float(item.get("width", 300))))),
                    "height": max(80, min(1000, int(float(item.get("height", 220))))),
                    "outline": [
                        {
                            "x": max(0, min(1000, int(float(pt.get("x", 0))))),
                            "y": max(0, min(1000, int(float(pt.get("y", 0))))),
                        }
                        for pt in (item.get("outline", []) or [])[:12]
                        if isinstance(pt, dict)
                    ],
                })
            except Exception:
                continue
        return cleaned
    except Exception as e:
        log_error("detect_pattern_regions", str(e))
        return []


def generate_full_report(
    screenshot_b64: str,
    ticker: str,
    stock_data: dict,
    news_items: list[dict],
    chart_analysis: str,
) -> str:
    """
    Generate a comprehensive trading insight report combining:
    - Claude Vision chart analysis
    - Real-time stock data
    - Current news and events
    """
    sd = stock_data
    stock_summary = (
        f"**{ticker}** | Price: ${sd.get('price', 'N/A')} | "
        f"Change: {sd.get('change_pct', 'N/A')}% | "
        f"Volume: {sd.get('volume', 0):,} (Avg: {sd.get('avg_volume', 0):,})\n"
        f"Open: ${sd.get('open', 'N/A')} | High: ${sd.get('high', 'N/A')} | "
        f"Low: ${sd.get('low', 'N/A')} | Prev Close: ${sd.get('prev_close', 'N/A')}\n"
        f"52W: ${sd.get('week52_low', 'N/A')} – ${sd.get('week52_high', 'N/A')} | "
        f"ATR(14): ${sd.get('atr14', 'N/A')} | Beta: {sd.get('beta', 'N/A')}\n"
        f"Market Cap: {sd.get('market_cap', 'N/A')} | Sector: {sd.get('sector', 'N/A')}\n"
        f"P/E: {sd.get('pe_ratio', 'N/A')} | Fwd P/E: {sd.get('forward_pe', 'N/A')} | "
        f"EPS: {sd.get('eps', 'N/A')} | Short Float: {sd.get('short_float', 'N/A')}\n"
        f"SMA20: ${sd.get('sma20', 'N/A')} | SMA50: ${sd.get('sma50', 'N/A')} | SMA200: ${sd.get('sma200', 'N/A')}"
    )

    news_text = ""
    for i, a in enumerate(news_items[:12], 1):
        sentiment_tag = f" [{a.get('sentiment', '').upper()}]" if a.get("sentiment") else ""
        news_text += f"{i}. [{a.get('date', '')}] {a.get('title', '')}{sentiment_tag} — {a.get('source', '')}\n"
        if a.get("summary"):
            news_text += f"   {a['summary'][:180]}\n"

    prompt = f"""You are an expert stock trader and technical analyst. Use the chart screenshot and all data below to produce a precise, actionable trading report for {ticker}.

## Live Stock Data
{stock_summary}

## Technical Chart Analysis
{chart_analysis}

## Recent News
{news_text if news_text else "No recent news found."}

---

Generate the report below. Use **exact price numbers** from the chart and data — never use placeholder values like $XXX.
Use large, clean markdown section headings and keep sections visually separated.

### Summary
One paragraph: what is this stock doing right now, why it matters, and the single most important thing to watch.

### Detected Chart Patterns
For each visible pattern:
- **Pattern name** — location/timeframe on chart
- **Why it is visible on this screenshot** — cite the exact swing points, candles, trend lines, or failed breakouts visible in the image
- Implication: continuation / reversal
- Measured move target: $[exact price]

### Key Price Levels
| Level | Price | Type | Significance |
|-------|-------|------|--------------|
(Fill with real support, resistance, moving average crosses, VWAP, gap fills from chart)

### Buy Setup
**Entry zone:** $[low] – $[high]
**Trigger:** [specific price action that confirms entry]
**Stop loss:** $[price] — [reason, e.g. "below prior swing low"]
**Target 1:** $[price] | **Target 2:** $[price]
**R/R:** [X]:1

### Short Setup
**Entry zone:** $[low] – $[high]
**Trigger:** [specific price action that confirms short]
**Stop loss:** $[price] — [reason]
**Target 1:** $[price] | **Target 2:** $[price]
**R/R:** [X]:1

### News & Catalysts
Summarize the most market-moving news items. Flag any upcoming earnings, dividends, or macro events that could impact price.

### Risk Factors
What would invalidate these setups? Key levels to watch that would change the thesis.

### What To Do Next
Break this into distinct trading methods using exact levels from the current chart:
- **Scalp plan** — quick momentum or mean-reversion approach, exact trigger, stop, and first exit
- **Day trade plan** — primary intraday setup, confirmation needed, stop, targets, and when to avoid entry
- **Swing trade plan** — only if the chart supports it; otherwise explicitly say no swing setup is valid right now
- **If price breaks up** — what to do on a bullish breakout
- **If price breaks down** — what to do on a bearish failure

### Pattern Examples From The Screenshot
Explain the main patterns in plain English for a trader reading the chart live.
For each important pattern, include:
- what it is
- where it appears on this screenshot
- why it matters now
- what confirmation would prove the pattern is working

### Trading Bias
**Direction:** Bullish / Bearish / Neutral
**Best timeframe:** intraday / swing / position

Use markdown formatting. Every price must be a real number from the chart or data above. Never state a probability or how confident you are."""

    try:
        result = _vision_prompt(
            screenshot_b64=screenshot_b64,
            prompt=prompt,
            max_tokens=2048,
        )
        log_report(ticker, stock_data, len(news_items), result)
        return result

    except Exception as e:
        log_error("generate_full_report", str(e))
        raise


def chat_response(
    screenshot_b64: str,
    ticker: str,
    stock_data: dict,
    chart_analysis: str,
    conversation: list[dict],
    user_message: str,
) -> str:
    """
    Continue a conversation about the current stock/chart.
    conversation: list of {"role": "user"|"assistant", "content": str}
    """
    sd = stock_data
    system = (
        f"You are an expert stock trader actively helping the user trade {ticker} in a live session.\n\n"
        f"Current data: Price ${sd.get('price', 'N/A')} ({sd.get('change_pct', 'N/A')}% today) | "
        f"Volume {sd.get('volume', 0):,} vs avg {sd.get('avg_volume', 0):,} | "
        f"ATR(14) ${sd.get('atr14', 'N/A')} | Beta {sd.get('beta', 'N/A')}\n"
        f"SMAs: 20=${sd.get('sma20', 'N/A')} | 50=${sd.get('sma50', 'N/A')} | 200=${sd.get('sma200', 'N/A')}\n"
        f"52W range: ${sd.get('week52_low', 'N/A')} – ${sd.get('week52_high', 'N/A')}\n\n"
        f"Chart analysis summary:\n{chart_analysis[:800] if chart_analysis else 'Not available.'}\n\n"
        "Rules:\n"
        "- Always use specific dollar amounts, never vague ranges\n"
        "- Keep responses focused and under 200 words unless a detailed breakdown is asked\n"
        "- If asked about entry/exit, give exact price levels with a clear trigger\n"
        "- Never state a probability or how confident you are\n"
        "- If asked about risk, give a specific stop-loss dollar amount\n"
        "- This is a live trading session — be direct and actionable"
    )

    tv_result = _run_tv_command(user_message=user_message, ticker=ticker)
    if tv_result and tv_result.get("reply"):
        return str(tv_result.get("reply", ""))
    if tv_result and not tv_result.get("ok"):
        return str(tv_result.get("reply", "TradingView MCP command failed."))

    user_for_model = user_message
    if tv_result and tv_result.get("ok") and tv_result.get("context"):
        system = (
            f"{system}\n\n"
            "You just received fresh TradingView MCP tool data. Use it as factual context.\n"
            f"{tv_result['context']}\n"
            "When answering, summarize key numbers and provide a concrete trading read (bias, key levels, and risk)."
        )
        user_for_model = (
            "Interpret the TradingView MCP output above for this trader. "
            "Explain what matters now and give actionable levels."
        )

    try:
        if _provider() == "ollama":
            log_model_route("chat", "ollama", OLLAMA_TEXT_MODEL)
            messages: list[dict] = [{"role": "system", "content": system}]
            if not conversation:
                first_msg = {"role": "user", "content": user_for_model}
                if screenshot_b64:
                    first_msg["images"] = [screenshot_b64]
                messages.append(first_msg)
            else:
                first_user_done = False
                for msg in conversation[-16:]:
                    if not first_user_done and msg.get("role") == "user":
                        conv_msg = {
                            "role": "user",
                            "content": msg.get("content", ""),
                        }
                        if screenshot_b64:
                            conv_msg["images"] = [screenshot_b64]
                        messages.append(conv_msg)
                        first_user_done = True
                    else:
                        messages.append({
                            "role": msg.get("role", "user"),
                            "content": msg.get("content", ""),
                        })
                messages.append({"role": "user", "content": user_for_model})
            result = _ollama_chat(messages=messages, model=OLLAMA_TEXT_MODEL)
        else:
            log_model_route("chat", "anthropic", CLAUDE_MODEL)
            client = get_client()
            messages: list[dict] = []

            if not conversation:
                if screenshot_b64:
                    messages.append({
                        "role": "user",
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": screenshot_b64}},
                            {"type": "text", "text": user_for_model},
                        ],
                    })
                else:
                    messages.append({"role": "user", "content": user_for_model})
            else:
                first_user_done = False
                for msg in conversation[-16:]:
                    if not first_user_done and msg["role"] == "user" and screenshot_b64:
                        messages.append({
                            "role": "user",
                            "content": [
                                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": screenshot_b64}},
                                {"type": "text", "text": msg["content"]},
                            ],
                        })
                        first_user_done = True
                    else:
                        messages.append({"role": msg["role"], "content": msg["content"]})
                messages.append({"role": "user", "content": user_for_model})

            resp = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1024,
                system=system,
                messages=messages,
            )
            result = resp.content[0].text.strip()

        log_chat(ticker, user_message, result)
        return result

    except Exception as e:
        log_error("chat_response", str(e))
        raise
