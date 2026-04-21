"""
TradeWatch AI - ThinkorSwim Trading Assistant
============================================
Ticker-driven market data + signal analysis + news + chat = real-time trading insights.
"""

import os
import sys
import traceback
import subprocess
import re
from dotenv import load_dotenv

load_dotenv()

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QThread, pyqtSignal, QObject, QTimer

from analysis.ai_analyzer import (
    chat_response,
)
from analysis.agent_positions import build_agent_positions
from analysis.mirofish_bridge import get_mirofish_positions
from analysis.pattern_detector import detect_signals
from analysis.news import fetch_all_news
from analysis.scratchpad import log_news, log_error as sp_log_error
from data.stocks import get_stock_data, get_live_price
from ui.overlay import TradeWatchOverlay
from config import (
    AI_PROVIDER,
    OLLAMA_HOST,
    OPENCLAW_ENABLED,
    OPENCLAW_CMD,
    OPENCLAW_THINKING,
    MIROFISH_ENABLED,
    MIROFISH_ANALYSIS_MAX_WAIT_SEC,
    LIVE_AGENT_REFRESH_SEC,
    TRADINGVIEW_MCP_RUN_ON_ANALYSIS,
    TRADINGVIEW_MCP_RUN_COMMANDS,
)


CAPTURE_INTERVAL = int(os.getenv("CAPTURE_INTERVAL", "15"))
DEFAULT_TICKER   = os.getenv("DEFAULT_TICKER", "SPY").strip().upper()
LIVE_PRICE_INTERVAL_MS = 30000
LIVE_AGENT_REFRESH_MS = max(30000, LIVE_AGENT_REFRESH_SEC * 1000)


def format_price_info(stock_data: dict) -> str:
    price = stock_data.get("price", "N/A")
    change = stock_data.get("change", "N/A")
    change_pct = stock_data.get("change_pct", "N/A")
    try:
        direction = "▲" if float(str(change_pct)) >= 0 else "▼"
    except Exception:
        direction = "↔"
    return f"${price}  {direction} {change} ({change_pct}%)"


def format_pattern_legend(pattern_regions: list[dict]) -> str:
    if not pattern_regions:
        return ""

    lines = ["## Pattern Map", ""]
    for i, region in enumerate(pattern_regions, start=1):
        title = region.get("title") or f"Pattern {i}"
        description = region.get("description") or ""
        label = region.get("label") or title
        lines.append(f"### {i}. {title}")
        lines.append(f"**Chart label:** {label}")
        if description:
            lines.append(description)
        lines.append("")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def _format_signal_lines(signals: list[dict]) -> str:
    if not signals:
        return "- No strong technical signals were detected in the latest bars."

    lines = []
    for sig in signals[:10]:
        signal_type = sig.get("type", "Signal")
        value = sig.get("value", "")
        short = sig.get("short", "")
        detail = short or value
        lines.append(f"- **{signal_type}**: {detail}")
    return "\n".join(lines)


def _build_chart_analysis(ticker: str, stock_data: dict, signals: list[dict], signal_error: str = "") -> str:
    price = stock_data.get("price", "N/A")
    change_pct = stock_data.get("change_pct", "N/A")
    sma20 = stock_data.get("sma20", "N/A")
    sma50 = stock_data.get("sma50", "N/A")
    sma200 = stock_data.get("sma200", "N/A")
    lines = [
        f"## Technical Snapshot — {ticker}",
        "",
        f"- Price: **${price}**",
        f"- Day change: **{change_pct}%**",
        f"- Moving averages: SMA20=${sma20}, SMA50=${sma50}, SMA200=${sma200}",
        "",
        "### Detected Signals",
        _format_signal_lines(signals),
    ]
    if signal_error:
        lines.extend(["", f"_Signal engine note: {signal_error}_"])
    return "\n".join(lines)


def _build_local_report(
    ticker: str,
    stock_data: dict,
    news_items: list[dict],
    chart_analysis: str,
    signals: list[dict],
) -> str:
    top_news = "\n".join(
        f"- [{item.get('date', 'N/A')}] **{item.get('title', 'Untitled')}** ({item.get('source', 'Unknown')})"
        for item in news_items[:8]
    ) or "- No major headlines available right now."

    support = stock_data.get("sma20", "N/A")
    resistance = stock_data.get("sma50", "N/A")
    stop_hint = stock_data.get("sma200", "N/A")

    bias = "Neutral"
    bullish = sum(1 for s in signals if s.get("bullish") is True)
    bearish = sum(1 for s in signals if s.get("bullish") is False)
    if bullish > bearish:
        bias = "Bullish"
    elif bearish > bullish:
        bias = "Bearish"

    return (
        f"# {ticker} Trading Report\n\n"
        "## Summary\n"
        f"{ticker} is currently trading at **${stock_data.get('price', 'N/A')}** with a daily change of "
        f"**{stock_data.get('change_pct', 'N/A')}%**. Current technical bias is **{bias}** based on the latest indicator signals.\n\n"
        "## Technical Read\n"
        f"{chart_analysis}\n\n"
        "## Key Levels\n"
        f"- Support zone: **${support}**\n"
        f"- Resistance zone: **${resistance}**\n"
        f"- Risk invalidation reference: **${stop_hint}**\n\n"
        "## Trade Planning\n"
        "- **Long idea**: Wait for price confirmation above short-term resistance with volume.\n"
        "- **Short idea**: Consider weakness below support with failed reclaim.\n"
        "- **Risk control**: Keep position sizing tight and use a hard stop before entry.\n\n"
        "## News & Catalysts\n"
        f"{top_news}\n"
    )


# ── Analysis worker ───────────────────────────────────────────────────────────
class AnalysisWorker(QObject):
    finished = pyqtSignal(str, str, str, str, object)  # ticker, price_info, report, screenshot_b64, extras
    error    = pyqtSignal(str)
    status   = pyqtSignal(str)

    def __init__(self, target_ticker: str):
        super().__init__()
        self.target_ticker = target_ticker.strip().upper()

    def run(self):
        try:
            ticker = self.target_ticker
            if not ticker:
                self.error.emit("No ticker selected. Open the Chart tab, enter a ticker, and click Load.")
                return

            self.status.emit(f"Detected: {ticker} — Fetching data...")
            stock_data   = get_stock_data(ticker)
            company_name = stock_data.get("company_name", "")

            self.status.emit(f"Fetching news for {ticker}...")
            news = fetch_all_news(ticker, company_name)

            self.status.emit("Analyzing technical signals...")
            signal_result = detect_signals(ticker, "3mo", "1d")
            signals = signal_result.get("signals", [])
            signal_error = signal_result.get("error") or ""
            chart_analysis = _build_chart_analysis(ticker, stock_data, signals, signal_error)

            agent_positions = None
            if MIROFISH_ENABLED:
                self.status.emit(f"Querying real MiroFish simulation (max {MIROFISH_ANALYSIS_MAX_WAIT_SEC}s)...")
                print(f"[MAIN] MIROFISH_ENABLED={MIROFISH_ENABLED}, calling get_mirofish_positions...")
                agent_positions = get_mirofish_positions(
                    ticker=ticker,
                    stock_data=stock_data,
                    signals=signals,
                    news_items=news,
                    status_cb=self.status.emit,
                    max_wait_sec=MIROFISH_ANALYSIS_MAX_WAIT_SEC,
                )
                print(f"[MAIN] get_mirofish_positions returned: {type(agent_positions).__name__} (is None: {agent_positions is None})")
            if not agent_positions:
                self.status.emit("Using local multi-agent fallback...")
                print(f"[MAIN] Falling back to local agents")
                agent_positions = build_agent_positions(ticker, stock_data, signals, news)

            self.status.emit("Generating trading insights...")
            report = _build_local_report(ticker, stock_data, news, chart_analysis, signals)

            price_info = format_price_info(stock_data)

            log_news(ticker, [a.get("source", "") for a in news], len(news))

            self.finished.emit(ticker, price_info, report, "", {
                "stock_data":     stock_data,
                "chart_analysis": chart_analysis,
                "news_items":     news,
                "pattern_regions": [],
                "signals": signals,
                "agent_positions": agent_positions,
            })

        except Exception as e:
            tb = traceback.format_exc()
            print(f"[AnalysisWorker] Error:\n{tb}")
            sp_log_error("AnalysisWorker", str(e))
            self.error.emit(f"Analysis failed:\n\n{e}\n\n---\n\n```\n{tb}\n```")


# ── Chat worker ───────────────────────────────────────────────────────────────
class ChatWorker(QObject):
    finished = pyqtSignal(str)   # AI response text
    error    = pyqtSignal(str)

    def __init__(self, screenshot_b64: str, ticker: str, stock_data: dict,
                 chart_analysis: str, conversation: list, user_message: str):
        super().__init__()
        self._b64            = screenshot_b64
        self._ticker         = ticker
        self._stock_data     = stock_data
        self._chart_analysis = chart_analysis
        self._conversation   = conversation
        self._user_message   = user_message

    def run(self):
        try:
            reply = chat_response(
                screenshot_b64=self._b64,
                ticker=self._ticker,
                stock_data=self._stock_data,
                chart_analysis=self._chart_analysis,
                conversation=self._conversation,
                user_message=self._user_message,
            )
            self.finished.emit(reply)
        except Exception as e:
            tb = traceback.format_exc()
            print(f"[ChatWorker] Error:\n{tb}")
            self.error.emit(f"Chat error: {e}")


class PriceWorker(QObject):
    finished = pyqtSignal(str, object)
    error    = pyqtSignal(str)

    def __init__(self, ticker: str):
        super().__init__()
        self._ticker = ticker

    def run(self):
        try:
            data = get_live_price(self._ticker)
            self.finished.emit(self._ticker, data)
        except Exception as e:
            tb = traceback.format_exc()
            print(f"[PriceWorker] Error:\n{tb}")
            self.error.emit(f"Live price error: {e}")


# ── Main controller ───────────────────────────────────────────────────────────
class TradeWatch:
    def __init__(self):
        self.app = QApplication(sys.argv)
        self.app.setApplicationName("TradeWatch AI")

        self.window = TradeWatchOverlay(interval_seconds=CAPTURE_INTERVAL)
        self.window.refresh_requested.connect(self.run_analysis)
        self.window.session_refresh_requested.connect(self.run_analysis)
        self.window.chat_requested.connect(self.run_chat)

        # Analysis thread
        self._thread  = None
        self._worker  = None
        self._running = False

        # Chat thread
        self._chat_thread  = None
        self._chat_worker  = None
        self._chat_running = False
        self._chat_queue: list[str] = []

        # Live price thread
        self._price_thread  = None
        self._price_worker  = None
        self._price_running = False

        # Context for chat (populated after each successful analysis)
        self._last_screenshot_b64: str  = ""
        self._last_ticker:         str  = ""
        self._last_stock_data:     dict = {}
        self._last_chart_analysis: str  = ""
        self._conversation:        list = []   # {role, content} history

        self._price_timer = QTimer()
        self._price_timer.setInterval(LIVE_PRICE_INTERVAL_MS)
        self._price_timer.timeout.connect(self._refresh_live_price)
        self._price_timer.start()

        self._analysis_timer = QTimer()
        self._analysis_timer.setInterval(LIVE_AGENT_REFRESH_MS)
        self._analysis_timer.timeout.connect(self._refresh_live_analysis)
        self._analysis_timer.start()

    # ── Analysis ──────────────────────────────────────────────────────────────

    def run_analysis(self, target_ticker: str | None = None):
        if self._running:
            if target_ticker:
                self.window.set_status(f"Already analyzing — waiting to refresh {target_ticker}")
            return

        resolved_ticker = (target_ticker or self.window.get_selected_ticker() or self._last_ticker or DEFAULT_TICKER).strip().upper()
        if not resolved_ticker:
            self.window.show_error("No ticker selected. Open the Chart tab, enter a ticker, and click Load.")
            return

        self._running = True
        self.window.set_analyzing(True)
        if target_ticker:
            self.window.set_status(f"Refreshing saved session — {resolved_ticker}...")
        else:
            self.window.set_status(f"Starting analysis — {resolved_ticker}...")

        self._worker = AnalysisWorker(target_ticker=resolved_ticker)
        self._thread = QThread()
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_analysis_finished)
        self._worker.error.connect(self._on_analysis_error)
        self._worker.status.connect(self._on_analysis_status)
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)
        self._thread.finished.connect(self._on_analysis_thread_done)
        self._thread.start()

    def _on_analysis_status(self, message: str):
        self.window.set_status(message)

    def _on_analysis_thread_done(self):
        self._running = False
        self._thread  = None
        self._worker  = None

    def _on_analysis_finished(self, ticker: str, price_info: str, report: str,
                               screenshot_b64: str, extras: object):
        # Store context for chat
        self._last_screenshot_b64 = screenshot_b64
        self._last_ticker         = ticker
        self._last_stock_data     = extras.get("stock_data", {})
        self._last_chart_analysis = extras.get("chart_analysis", "")
        self._conversation        = []   # reset conversation for new ticker
        self.window.set_stock_context(self._last_stock_data)

        # Populate the news tab
        news_items = extras.get("news_items", [])
        self.window.set_news(news_items, ticker)
        self.window.set_agent_positions(extras.get("agent_positions", {}), ticker)

        pattern_regions = extras.get("pattern_regions", [])
        report_with_map = f"{format_pattern_legend(pattern_regions)}{report}"
        self.window.set_analysis_visuals(screenshot_b64, pattern_regions)
        self.window.add_history_entry(
            ticker,
            price_info,
            report_with_map,
            screenshot_b64=screenshot_b64,
            pattern_regions=pattern_regions,
        )
        self.window.set_price_snapshot(ticker, price_info, price_info)

        # Auto-post initial chat context message (non-blocking, just a hint)
        intro = (
            f"I've analyzed **{ticker}**. Here's what I see:\n\n"
            f"{self._last_chart_analysis[:500]}{'…' if len(self._last_chart_analysis) > 500 else ''}\n\n"
                                    "TradingView MCP tips: use `/tv-tools`, `/tv-status`, `/tv-price AAPL`, or `/tv <tool> {json}`. "
            "You can also type naturally, like: `market snapshot` or `combined analysis TSLA`.\n\n"
            f"Ask me anything — entry points, stop loss, patterns, news impact, or anything else about this trade."
        )
        self.window.clear_chat()
        self.window.append_chat_message("ai", intro)

        if TRADINGVIEW_MCP_RUN_ON_ANALYSIS:
            self._enqueue_startup_tv_commands(ticker)

        if OPENCLAW_ENABLED:
            self._send_to_openclaw(ticker=ticker, price_info=price_info, report=report)

    def _build_startup_tv_commands(self, ticker: str) -> list[str]:
        raw = (TRADINGVIEW_MCP_RUN_COMMANDS or "").strip()
        if not raw:
            return []

        parts = [p.strip() for p in re.split(r"[;\n]+", raw)]
        commands: list[str] = []
        for p in parts:
            if not p:
                continue
            commands.append(p.replace("{ticker}", ticker).strip())
        return [c for c in commands if c]

    def _enqueue_startup_tv_commands(self, ticker: str):
        commands = self._build_startup_tv_commands(ticker)
        if not commands:
            return

        self.window.append_chat_message(
            "ai",
            "Running startup TradingView MCP command pack...",
        )
        for cmd in commands:
            self.window.append_chat_message("user", cmd)
            if self._chat_running:
                self._chat_queue.append(cmd)
            else:
                self.run_chat(cmd)

    def _send_to_openclaw(self, ticker: str, price_info: str, report: str):
        preview = report[:1200]
        msg = (
            f"TradeWatch report for {ticker}\n"
            f"Price snapshot: {price_info}\n\n"
            f"Please summarize this into an actionable checklist with entry, stop, and invalidation:\n\n"
            f"{preview}"
        )

        try:
            subprocess.run(
                [OPENCLAW_CMD, "agent", "--message", msg, "--thinking", OPENCLAW_THINKING],
                check=False,
                timeout=30,
            )
        except Exception as e:
            sp_log_error("openclaw_handoff", str(e))

    def _on_analysis_error(self, message: str):
        self.window.show_error(message)

    def _refresh_live_price(self):
        if not self._last_ticker or self._price_running or self._running:
            return

        self._price_running = True
        self._price_worker = PriceWorker(self._last_ticker)
        self._price_thread = QThread()
        self._price_worker.moveToThread(self._price_thread)

        self._price_thread.started.connect(self._price_worker.run)
        self._price_worker.finished.connect(self._on_live_price_finished)
        self._price_worker.error.connect(self._on_live_price_error)
        self._price_worker.finished.connect(self._price_thread.quit)
        self._price_worker.error.connect(self._price_thread.quit)
        self._price_thread.finished.connect(self._on_live_price_thread_done)
        self._price_thread.start()

    def _on_live_price_finished(self, ticker: str, data: object):
        if ticker != self._last_ticker or not isinstance(data, dict) or data.get("error"):
            return

        self._last_stock_data.update({
            "price": data.get("price", self._last_stock_data.get("price", "N/A")),
            "change": data.get("change", self._last_stock_data.get("change", "N/A")),
            "change_pct": data.get("change_pct", self._last_stock_data.get("change_pct", "N/A")),
            "prev_close": data.get("prev_close", self._last_stock_data.get("prev_close", "N/A")),
        })
        self.window.set_stock_context(self._last_stock_data)
        self.window.update_live_price(ticker, format_price_info(data))

    def _on_live_price_error(self, _: str):
        pass

    def _on_live_price_thread_done(self):
        self._price_running = False
        self._price_thread  = None
        self._price_worker  = None

    def _refresh_live_analysis(self):
        # Keep agent positions (including MiroFish) fresh while trading.
        if self._running or self._chat_running:
            return

        ticker = (self.window.get_selected_ticker() or self._last_ticker or "").strip().upper()
        if not ticker:
            return

        self.window.set_status(f"Live refresh running — {ticker}...")
        self.run_analysis(ticker)

    # ── Chat ──────────────────────────────────────────────────────────────────

    def run_chat(self, user_message: str):
        if self._chat_running:
            self._chat_queue.append(user_message)
            return
        if not self._last_ticker:
            self.window.append_chat_message("ai", "Run an analysis first so I have context about your chart.")
            return

        self._chat_running = True
        self.window.set_chat_thinking(True)

        self._conversation.append({"role": "user", "content": user_message})

        self._chat_worker = ChatWorker(
            screenshot_b64=self._last_screenshot_b64,
            ticker=self._last_ticker,
            stock_data=self._last_stock_data,
            chart_analysis=self._last_chart_analysis,
            conversation=self._conversation[:-1],   # history before this message
            user_message=user_message,
        )
        self._chat_thread = QThread()
        self._chat_worker.moveToThread(self._chat_thread)

        self._chat_thread.started.connect(self._chat_worker.run)
        self._chat_worker.finished.connect(self._on_chat_finished)
        self._chat_worker.error.connect(self._on_chat_error)
        self._chat_worker.finished.connect(self._chat_thread.quit)
        self._chat_worker.error.connect(self._chat_thread.quit)
        self._chat_thread.finished.connect(self._on_chat_thread_done)
        self._chat_thread.start()

    def _on_chat_thread_done(self):
        self._chat_running = False
        self._chat_thread  = None
        self._chat_worker  = None
        if self._chat_queue:
            next_msg = self._chat_queue.pop(0)
            self.run_chat(next_msg)

    def _on_chat_finished(self, reply: str):
        self._conversation.append({"role": "assistant", "content": reply})
        self.window.append_chat_message("ai", reply)
        self.window.set_chat_thinking(False)
        self.window.set_status(f"Chat — {self._last_ticker}")

    def _on_chat_error(self, message: str):
        self.window.append_chat_message("ai", f"Sorry, I hit an error: {message}")
        self.window.set_chat_thinking(False)

    # ─────────────────────────────────────────────────────────────────────────

    def start(self):
        self.window.show()
        sys.exit(self.app.exec())


def check_env():
    provider = (AI_PROVIDER or "anthropic").strip().lower()

    if provider == "ollama":
        try:
            import requests
            resp = requests.get(f"{OLLAMA_HOST.rstrip('/')}/api/tags", timeout=5)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}")
        except Exception as e:
            print("\n" + "=" * 60)
            print("WARNING: AI_PROVIDER=ollama but Ollama is unreachable")
            print("=" * 60)
            print(f"\nHost: {OLLAMA_HOST}")
            print(f"Reason: {e}")
            print("\nAnalysis will still run using local market data and signals.")
            print("Chat responses may fail until Ollama is back online.\n")
            print("=" * 60 + "\n")
        return

    if provider == "anthropic" and not os.getenv("ANTHROPIC_API_KEY"):
        print("\n" + "=" * 60)
        print("ERROR: ANTHROPIC_API_KEY not set for AI_PROVIDER=anthropic")
        print("=" * 60)
        print("\nOption A: Set ANTHROPIC_API_KEY")
        print("Option B: Set AI_PROVIDER=ollama in .env")
        print("\nThen run again.\n")
        print("=" * 60 + "\n")
        sys.exit(1)


if __name__ == "__main__":
    check_env()
    # Ensure MiroFish .env exists and surface any setup issues early
    if MIROFISH_ENABLED:
        try:
            from analysis.mirofish_bridge import _print_diagnosis
            _print_diagnosis()
        except Exception:
            pass
    app = TradeWatch()
    app.start()
