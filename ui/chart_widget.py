"""
ChartWidget v2 — corrected architecture, no more visual artifacts.

Root causes fixed vs v1
────────────────────────
1. Widget recreation every RT tick (5 s): the old code called PlotWidget.deleteLater()
   + built a brand-new PlotWidget on every refresh → flicker, GC pressure, lost
   view-state, crosshair proxy leaks.
   Fix: both PlotWidgets created once in _init_chart(); items updated in-place via
   _CandlestickItem.update_bars() / PlotDataItem.setData() / BarGraphItem.setOpts().

2. Label stacking at right edge: all pg.TextItem objects were anchored at data-x = n−1
   so they piled up at the rightmost data column regardless of zoom.
   Fix: SMA / price labels use pg.InfiniteLine + InfLineLabel (label anchored to the
   viewport's right margin, not data coordinates). MiroFish / pattern summary live
   in _HudOverlay — a QFrame child of the chart area positioned in screen-space, not
   inside the PyQtGraph scene.

3. No volume panel in the fast-render path.
   Fix: second PlotWidget linked via setXLink(); updated in-place with BarGraphItem.

4. 15 m minimum timeframe useless for scalping.
   Fix: 1 m and 5 m periods added; default changed to 5 m.

5. Crosshair SignalProxy and xrange handler accumulated across renders.
   Fix: created once in _init_chart(); never re-attached.
"""
from __future__ import annotations

import threading
import re
import time
import io
import contextlib
from datetime import datetime
from typing import Optional

import pyqtgraph as pg

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal, QObject
from PyQt6.QtGui import QPicture, QPainter
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame, QSizePolicy, QSplitter,
)
from config import LIVE_PATTERN_REFRESH_SEC

# ── Palette (light theme, mirrors overlay.py) ─────────────────────────────────
BG       = "#F2F2F7"
SURFACE  = "#FFFFFF"
SURFACE2 = "#FAFBFD"
TEXT     = "#4E5561"
TEXT2    = "#8D95A3"
ACCENT   = "#007AFF"
BORDER   = "#E5E5EA"
DANGER   = "#FF3B30"
SUCCESS  = "#34C759"
WARNING  = "#FF9500"
ACCENTBG = "#EBF4FF"
FONT     = "'SF Pro Display','Segoe UI Variable Text','Segoe UI',Arial,sans-serif"

_SMA_COLORS: dict[int, str] = {20: ACCENT, 50: WARNING, 200: SUCCESS}

_PERIODS: dict[str, tuple[str, str]] = {
    "1m":  ("1d",  "1m"),
    "5m":  ("5d",  "5m"),
    "15m": ("5d",  "15m"),
    "1H":  ("1mo", "60m"),
    "1D":  ("1y",  "1d"),
}
_DEFAULT_PERIOD = "5m"
_RT_INTERVAL_MS = 5_000
_MAX_MARKERS    = 5


# ── Updatable time axis ───────────────────────────────────────────────────────
class _TimeAxis(pg.AxisItem):
    """Index → time-string axis that refreshes in-place without recreation."""

    def __init__(self, orientation: str = "bottom") -> None:
        super().__init__(orientation=orientation)
        self._labels: list[str] = []
        self.setStyle(tickTextOffset=6)
        self.setTextPen(pg.mkColor(TEXT2))

    def set_labels(self, labels: list[str]) -> None:
        self._labels = labels
        try:
            self.picture = None  # invalidate pyqtgraph's cached tick picture
        except AttributeError:
            pass
        self.update()

    def tickStrings(self, values, scale, spacing):
        n = len(self._labels)
        return [
            self._labels[int(round(v))] if 0 <= int(round(v)) < n else ""
            for v in values
        ]


# ── Updatable candlestick item ─────────────────────────────────────────────────
class _CandlestickItem(pg.GraphicsObject):
    """Fast candlestick renderer; update_bars() regenerates in-place (no recreation)."""

    def __init__(self) -> None:
        super().__init__()
        self._bars: list[tuple[float, float, float, float, float]] = []
        self._pic = QPicture()

    def update_bars(self, bars: list[tuple[float, float, float, float, float]]) -> None:
        """bars: list of (x, open, close, low, high)"""
        self._bars = bars
        self._redraw()
        self.prepareGeometryChange()
        self.update()

    def _redraw(self) -> None:
        pic = QPicture()
        p = QPainter(pic)
        w = 0.62
        for x, o, c, lo, hi in self._bars:
            up    = c >= o
            color = SUCCESS if up else DANGER
            p.setPen(pg.mkPen(color, width=1))
            p.setBrush(pg.mkBrush(color))
            p.drawLine(pg.QtCore.QPointF(x, lo), pg.QtCore.QPointF(x, hi))
            top = max(o, c)
            bot = min(o, c)
            p.drawRect(pg.QtCore.QRectF(x - w / 2, bot, w, max(1e-8, top - bot)))
        p.end()
        self._pic = pic

    def paint(self, p, *args):
        p.drawPicture(0, 0, self._pic)

    def boundingRect(self):
        return pg.QtCore.QRectF(self._pic.boundingRect())


# ── HUD overlay (screen-space info panel) ─────────────────────────────────────
class _HudOverlay(QFrame):
    """
    Floating panel positioned in screen-space over the top-left of the chart.
    Replaces TextItem labels that stacked in data-coordinate space.

    Labels are pre-created and updated in-place (no deleteLater churn).
    """
    _MAX_LINES = 12

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet(f"""
            QFrame {{
                background: rgba(255,255,255,210);
                border: 1px solid {BORDER};
                border-radius: 8px;
            }}
        """)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(8, 5, 8, 5)
        self._layout.setSpacing(2)
        # Pre-allocate fixed label pool — avoids deleteLater churn every HUD tick
        self._lbl_pool: list[QLabel] = []
        for _ in range(self._MAX_LINES):
            lbl = QLabel()
            lbl.setStyleSheet(
                f"color:{TEXT2};font-weight:600;background:transparent;"
                f"border:none;font-size:10px;font-family:{FONT};"
            )
            self._layout.addWidget(lbl)
            lbl.hide()
            self._lbl_pool.append(lbl)
        self.hide()

    def update_lines(self, lines: list[tuple[str, str]]) -> None:
        """lines: [(text, color_hex), …] — updates in-place, never creates widgets."""
        active = lines[:self._MAX_LINES]
        for i, lbl in enumerate(self._lbl_pool):
            if i < len(active):
                text, color = active[i]
                lbl.setStyleSheet(
                    f"color:{color};font-weight:600;background:transparent;"
                    f"border:none;font-size:10px;font-family:{FONT};"
                )
                lbl.setText(text)
                lbl.show()
            else:
                lbl.hide()
        if not active:
            self.hide()
            return
        self.adjustSize()
        self.raise_()
        self.show()


# ── Background workers ────────────────────────────────────────────────────────
class _ChartWorker(QObject):
    """Fetch OHLCV data in a background thread."""
    finished = pyqtSignal(object, str)   # (payload_dict | None, error_str)

    def __init__(self, ticker: str, period: str, interval: str) -> None:
        super().__init__()
        self._ticker   = ticker
        self._period   = period
        self._interval = interval

    def run(self) -> None:
        holder: dict = {"result": None, "error": None}

        def _task():
            try:
                import yfinance as yf
                with contextlib.redirect_stdout(io.StringIO()), \
                     contextlib.redirect_stderr(io.StringIO()):
                    df = yf.download(
                        self._ticker,
                        period=self._period,
                        interval=self._interval,
                        progress=False,
                    )
                live_price = live_ts = None
                try:
                    with contextlib.redirect_stdout(io.StringIO()), \
                         contextlib.redirect_stderr(io.StringIO()):
                        ldf = yf.download(
                            self._ticker, period="1d", interval="1m", progress=False
                        )
                    if ldf is not None and not ldf.empty:
                        if hasattr(ldf.columns, "levels"):
                            ldf.columns = ldf.columns.get_level_values(0)
                        live_price = float(ldf["Close"].iloc[-1])
                        live_ts    = ldf.index[-1]
                except Exception:
                    pass
                holder["result"] = {"df": df, "live_price": live_price, "live_ts": live_ts}
            except Exception as ex:
                holder["error"] = ex

        t = threading.Thread(target=_task, daemon=True)
        t.start()
        t.join(timeout=20)

        if t.is_alive():
            self.finished.emit(None, "Market data request timed out.")
            return
        if holder["error"]:
            self.finished.emit(None, str(holder["error"]))
            return
        self.finished.emit(holder["result"], "")


class _PatternWorker(QObject):
    """Detect technical signals in a background thread."""
    finished = pyqtSignal(object, object, str)   # (signals, signal_df, error)

    def __init__(self, ticker: str, period: str, interval: str) -> None:
        super().__init__()
        self._ticker   = ticker
        self._period   = period
        self._interval = interval

    def run(self) -> None:
        holder: dict = {"result": None, "error": None}

        def _task():
            try:
                from analysis.pattern_detector import detect_signals
                r = detect_signals(self._ticker, self._period, self._interval)
                holder["result"] = {"signals": r.get("signals", []), "signal_df": r.get("df")}
            except Exception as ex:
                holder["error"] = ex

        t = threading.Thread(target=_task, daemon=True)
        t.start()
        t.join(timeout=20)

        if t.is_alive():
            self.finished.emit([], None, "Pattern detection timed out.")
            return
        if holder["error"]:
            self.finished.emit([], None, str(holder["error"]))
            return
        r = holder["result"] or {}
        self.finished.emit(r.get("signals", []), r.get("signal_df"), "")


def _parse_tv_text(text: str) -> dict:
    """
    Parse a TradingView MCP text response (combined_analysis or get_technical_analysis)
    into a structured dict so signal cards can show per-indicator TV confirmation.
    """
    d: dict = {}
    if not text:
        return d

    # Overall recommendation
    m = re.search(
        r'(?:Recommendation|Signal|Overall)[:\s]+'
        r'(STRONG[_ ]BUY|STRONG[_ ]SELL|BUY|SELL|NEUTRAL)',
        text, re.IGNORECASE,
    )
    if m:
        d["recommendation"] = m.group(1).upper().replace(" ", "_")

    # Buy / Sell / Neutral indicator counts
    for label, key in (("Buy", "buy_count"), ("Sell", "sell_count"), ("Neutral", "neutral_count")):
        m = re.search(rf'{label}[:\s]+(\d+)', text, re.IGNORECASE)
        if m:
            try:
                d[key] = int(m.group(1))
            except ValueError:
                pass

    # RSI
    m = re.search(r'RSI\s*\(?14\)?\s*[:\s]+([\d.]+)(?:\s*[-\u2014]\s*(\w+))?', text, re.IGNORECASE)
    if m:
        try:
            d["rsi"] = float(m.group(1))
        except ValueError:
            pass
        if m.group(2):
            d["rsi_signal"] = m.group(2).upper()

    # MACD
    m = re.search(r'MACD[^:\n]*[:\s]+([-\d.]+)(?:\s*[-\u2014]\s*(\w+))?', text, re.IGNORECASE)
    if m:
        try:
            d["macd"] = float(m.group(1))
        except ValueError:
            pass
        if m.group(2):
            d["macd_signal"] = m.group(2).upper()

    # Stochastic %K
    m = re.search(
        r'Stoch(?:astic)?[^:\n]*%K[^:\n]*[:\s]+([\d.]+)(?:\s*[-\u2014]\s*(\w+))?',
        text, re.IGNORECASE,
    )
    if not m:
        m = re.search(
            r'Stoch(?:astic)?[^:\n]*[:\s]+([\d.]+)(?:\s*[-\u2014]\s*(\w+))?',
            text, re.IGNORECASE,
        )
    if m:
        try:
            d["stoch_k"] = float(m.group(1))
        except ValueError:
            pass
        if m.group(2):
            d["stoch_signal"] = m.group(2).upper()

    # ADX
    m = re.search(r'ADX[^:\n]*[:\s]+([\d.]+)', text, re.IGNORECASE)
    if m:
        try:
            d["adx"] = float(m.group(1))
        except ValueError:
            pass

    # EMA / SMA signals (look for the most common ones by name)
    for pattern, key in (
        (r'EMA10[^:\n]*[:\s]+[\d.]+\s*[-\u2014]\s*(\w+)', "ema_signal"),
        (r'EMA20[^:\n]*[:\s]+[\d.]+\s*[-\u2014]\s*(\w+)', "ema_signal"),
        (r'SMA20[^:\n]*[:\s]+[\d.]+\s*[-\u2014]\s*(\w+)', "sma20_signal"),
        (r'SMA50[^:\n]*[:\s]+[\d.]+\s*[-\u2014]\s*(\w+)', "sma50_signal"),
        (r'Bollinger[^:\n]*[:\s]+[\d.]+\s*[-\u2014]\s*(\w+)', "bb_signal"),
    ):
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            d[key] = m.group(1).upper()

    # Live price
    m = re.search(r'(?:Current\s+)?Price[:\s]+\$?([\d,]+\.?\d*)', text, re.IGNORECASE)
    if m:
        try:
            d["price"] = float(m.group(1).replace(",", ""))
        except ValueError:
            pass

    # Change %
    m = re.search(r'Change[^:\n]*[:\s]+([+-]?[\d.]+)%', text, re.IGNORECASE)
    if m:
        try:
            d["change_pct"] = float(m.group(1))
        except ValueError:
            pass

    return d


# Map local signal type keywords → TV data keys for badge enrichment
_TV_BADGE_MAP: list[tuple[str, str]] = [
    ("rsi",            "rsi_signal"),
    ("stoch",          "stoch_signal"),
    ("macd",           "macd_signal"),
    ("bollinger",      "bb_signal"),
    ("ema 9/21",       "ema_signal"),
    ("golden cross",   "sma20_signal"),
    ("death cross",    "sma20_signal"),
    ("uptrend",        "recommendation"),
    ("downtrend",      "recommendation"),
    ("below sma200",   "recommendation"),
    ("volume spike",   "recommendation"),
    ("adx",            "recommendation"),
    ("obv",            "recommendation"),
    ("hammer",         "recommendation"),
    ("engulfing",      "recommendation"),
    ("shooting star",  "recommendation"),
    ("morning star",   "recommendation"),
    ("evening star",   "recommendation"),
    ("white soldier",  "recommendation"),
    ("black crow",     "recommendation"),
    ("support",        "recommendation"),
    ("resistance",     "recommendation"),
]


def _get_tv_badge(sig_type: str, tv_data: dict) -> tuple[str, str] | None:
    """Return (badge_text, color) from tv_data for a given signal type, or None."""
    if not tv_data:
        return None
    lower = sig_type.lower()
    key = "recommendation"
    for kw, k in _TV_BADGE_MAP:
        if kw in lower:
            key = k
            break
    val = tv_data.get(key) or tv_data.get("recommendation")
    if not val:
        return None
    v = str(val).upper()
    if "STRONG_BUY" in v or (v == "BUY"):
        return (f"TV:{v}", SUCCESS)
    if "STRONG_SELL" in v or (v == "SELL"):
        return (f"TV:{v}", DANGER)
    return (f"TV:{v}", WARNING)


class _TvWorker(QObject):
    """
    Fetch TradingView combined analysis in a background thread and parse it into
    a structured dict so individual signal cards can show TV confirmation badges.
    """
    finished = pyqtSignal(object, str)   # (parsed_dict | None, error)

    def __init__(self, ticker: str) -> None:
        super().__init__()
        self._ticker = ticker

    def run(self) -> None:
        holder: dict = {"text": "", "error": ""}

        def _task():
            try:
                from analysis.tradingview_mcp import call_tradingview_tool
                # Preferred order: combined_analysis is richest; fall back to TA-only tools
                attempts = [
                    ("combined_analysis",       {"symbol": self._ticker}),
                    ("get_technical_analysis",  {"symbol": self._ticker, "interval": "1h"}),
                    ("technical_analysis",      {"symbol": self._ticker, "interval": "1h"}),
                    ("get_indicators",          {"symbol": self._ticker}),
                    ("yahoo_price",             {"symbol": self._ticker}),
                ]
                for tool, args in attempts:
                    try:
                        r = call_tradingview_tool(tool, args)
                        txt = (r.get("text") or "").strip()
                        if txt:
                            holder["text"] = txt
                            return
                    except Exception:
                        continue
            except Exception as ex:
                holder["error"] = str(ex)

        t = threading.Thread(target=_task, daemon=True)
        t.start()
        t.join(timeout=15)

        if t.is_alive():
            self.finished.emit(None, "TV MCP timeout")
            return
        if holder["error"] and not holder["text"]:
            self.finished.emit(None, holder["error"])
            return
        parsed = _parse_tv_text(holder["text"])
        self.finished.emit(parsed if parsed else None, holder["error"])


# ── Toolbar helpers ───────────────────────────────────────────────────────────
def _tf_btn(label: str, active: bool = False) -> QPushButton:
    btn = QPushButton(label)
    btn.setFixedSize(42, 26)
    btn.setCheckable(True)
    btn.setChecked(active)
    btn.setStyleSheet(f"""
        QPushButton {{
            background:{ACCENTBG if active else SURFACE};
            color:{ACCENT if active else TEXT};
            border:1px solid {ACCENT if active else BORDER};
            border-radius:6px; font-size:11px; font-weight:700;
            font-family:{FONT};
        }}
        QPushButton:checked {{
            background:{ACCENTBG}; color:{ACCENT}; border-color:{ACCENT};
        }}
        QPushButton:hover {{ background:{ACCENTBG}; color:{ACCENT}; }}
    """)
    return btn


def _icon_btn(text: str, tip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setFixedSize(28, 26)
    if tip:
        btn.setToolTip(tip)
    btn.setStyleSheet(f"""
        QPushButton {{
            background:{SURFACE}; color:{TEXT2}; border:1px solid {BORDER};
            border-radius:6px; font-size:12px; font-weight:700;
        }}
        QPushButton:hover {{ background:{ACCENTBG}; color:{ACCENT}; border-color:{ACCENT}; }}
    """)
    return btn


# ── Main widget ───────────────────────────────────────────────────────────────
class ChartWidget(QWidget):
    """
    Embedded live chart + signal panel.

    Public API
    ----------
    load_ticker(ticker)       — fetch + render a new symbol
    selected_ticker()         — returns current ticker string
    set_mirofish_payload(d)   — inject agent consensus (updates HUD)
    set_stock_context(d)      — inject stock context (earnings label)
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)

        # ── State ────────────────────────────────────────────────────────────
        self._current_ticker:   Optional[str]   = None
        self._current_period:   str             = _DEFAULT_PERIOD
        self._current_df                        = None
        self._signal_df                         = None
        self._live_price:       Optional[float] = None
        self._current_signals:  list            = []
        self._expanded_signal_indices: set[int] = set()
        self._focused_signal_index: Optional[int] = None
        self._mirofish_payload: dict            = {}
        self._stock_context:    dict            = {}
        self._view_xrange:      Optional[tuple[float, float]] = None
        self._hold_view_until:  float           = 0.0
        self._realtime_enabled: bool            = True
        self._auto_pattern_enabled: bool        = True
        self._auto_pattern_interval_sec: int    = max(8, LIVE_PATTERN_REFRESH_SEC)
        self._last_auto_pattern_ts: float       = 0.0
        self._fetch_id:    int = 0
        self._pattern_id:  int = 0
        self._fetch_options:   dict[int, dict] = {}
        self._pattern_options: dict[int, dict] = {}
        self._active_threads: list = []
        self._active_workers: list = []
        self._chart_ready:  bool = False

        # TradingView MCP overlay data (structured dict from _parse_tv_text)
        self._tv_data:      dict = {}
        self._tv_fetch_id:  int = 0
        self._tv_threads:   list = []
        self._tv_workers:   list = []

        # ── Layout ───────────────────────────────────────────────────────────
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setStyleSheet(f"background:{SURFACE};")

        root.addWidget(self._build_toolbar())

        # Chart area — holds two PlotWidgets + HUD overlay
        self._chart_area = QWidget()
        self._chart_area.setStyleSheet(
            f"background:{SURFACE2}; border-top:1px solid {BORDER};"
        )
        self._chart_vl = QVBoxLayout(self._chart_area)
        self._chart_vl.setContentsMargins(0, 0, 0, 0)
        self._chart_vl.setSpacing(0)

        self._placeholder = QLabel("Enter a ticker above and press Load.")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setStyleSheet(
            f"color:{TEXT2};font-size:13px;font-weight:600;"
        )
        self._chart_vl.addWidget(self._placeholder)
        root.addWidget(self._chart_area, 3)

        root.addWidget(self._build_signals_panel())

        # Deferred chart init (requires pyqtgraph)
        QTimer.singleShot(0, self._init_chart)

        # Real-time refresh timer
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(_RT_INTERVAL_MS)
        self._refresh_timer.timeout.connect(self._on_refresh_timer)
        self._refresh_timer.start()

        # Y-range debounce: defer setYRange calls out of the xrange callback
        # to avoid re-entrant rendering that causes an access violation.
        self._yrange_timer = QTimer(self)
        self._yrange_timer.setSingleShot(True)
        self._yrange_timer.setInterval(40)
        self._yrange_timer.timeout.connect(self._set_y_range_for_view)

    # ── Toolbar ───────────────────────────────────────────────────────────────
    def _build_toolbar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(50)
        bar.setStyleSheet(
            f"background:{SURFACE}; border-bottom:1px solid {BORDER};"
        )
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(10, 8, 10, 8)
        hl.setSpacing(6)

        self._ticker_input = QLineEdit()
        self._ticker_input.setPlaceholderText("Ticker")
        self._ticker_input.setFixedWidth(100)
        self._ticker_input.setFixedHeight(30)
        self._ticker_input.setStyleSheet(f"""
            QLineEdit {{
                background:{SURFACE2}; border:1px solid {BORDER}; border-radius:8px;
                font-size:12px; color:{TEXT}; padding:0 8px; font-family:{FONT};
            }}
            QLineEdit:focus {{ border-color:{ACCENT}; background:{ACCENTBG}; }}
        """)
        self._ticker_input.returnPressed.connect(self._on_load)
        hl.addWidget(self._ticker_input)

        self._load_btn = QPushButton("Load")
        self._load_btn.setFixedSize(52, 30)
        self._load_btn.setStyleSheet(f"""
            QPushButton {{
                background:{ACCENT}; color:white; border:none; border-radius:8px;
                font-size:12px; font-weight:700; font-family:{FONT};
            }}
            QPushButton:hover {{ background:#0062CC; }}
            QPushButton:disabled {{ background:{BORDER}; color:{TEXT2}; }}
        """)
        self._load_btn.clicked.connect(self._on_load)
        hl.addWidget(self._load_btn)

        self._rt_btn = QPushButton("RT ON")
        self._rt_btn.setFixedSize(58, 30)
        self._rt_btn.setToolTip("Toggle real-time refresh")
        self._rt_btn.setStyleSheet(f"""
            QPushButton {{
                background:{ACCENTBG}; color:{ACCENT}; border:1px solid {ACCENT};
                border-radius:8px; font-size:11px; font-weight:700;
            }}
            QPushButton:hover {{ background:#DCEBFF; }}
        """)
        self._rt_btn.clicked.connect(self._toggle_realtime)
        hl.addWidget(self._rt_btn)

        self._pattern_btn = QPushButton("Patterns")
        self._pattern_btn.setFixedHeight(30)
        self._pattern_btn.setEnabled(False)
        self._pattern_btn.setStyleSheet(f"""
            QPushButton {{
                background:{SURFACE2}; color:{TEXT}; border:1px solid {BORDER};
                border-radius:8px; font-size:11px; font-weight:700;
                font-family:{FONT}; padding:0 10px;
            }}
            QPushButton:hover {{ border-color:{WARNING}; color:{WARNING}; }}
            QPushButton:disabled {{ background:{BORDER}; color:{TEXT2}; }}
        """)
        self._pattern_btn.clicked.connect(self._on_detect_patterns)
        hl.addWidget(self._pattern_btn)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setFixedHeight(20)
        sep.setStyleSheet(f"color:{BORDER};")
        hl.addWidget(sep)

        self._tf_buttons: dict[str, QPushButton] = {}
        for label in _PERIODS:
            btn = _tf_btn(label, label == _DEFAULT_PERIOD)
            btn.clicked.connect(lambda _, l=label: self._on_tf(l))
            self._tf_buttons[label] = btn
            hl.addWidget(btn)

        hl.addWidget(_icon_btn("-", "Zoom out"))
        hl.addWidget(_icon_btn("+", "Zoom in"))
        # Store refs for zoom
        btns = [b for b in bar.findChildren(QPushButton) if b.text() in ("-", "+")]
        if len(btns) >= 2:
            btns[0].clicked.connect(self._zoom_out)
            btns[1].clicked.connect(self._zoom_in)

        hl.addStretch()

        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet(
            f"color:{TEXT2};font-size:11px;background:transparent;border:none;"
        )
        hl.addWidget(self._status_lbl)

        return bar

    # ── Signal cards panel ─────────────────────────────────────────────────────
    def _build_signals_panel(self) -> QWidget:
        outer = QWidget()
        outer.setStyleSheet(f"background:{SURFACE2};border-top:1px solid {BORDER};")
        vl = QVBoxLayout(outer)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(0)

        hdr = QLabel("  Pattern Signals")
        hdr.setFixedHeight(28)
        hdr.setStyleSheet(
            f"color:{TEXT};font-size:11px;font-weight:700;"
            f"background:{SURFACE};padding-left:10px;font-family:{FONT};"
        )
        vl.addWidget(hdr)

        self._signals_scroll = QScrollArea()
        self._signals_scroll.setWidgetResizable(True)
        self._signals_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._signals_scroll.setStyleSheet(
            "QScrollArea{border:none;background:transparent;}"
        )
        self._signals_scroll.setFixedHeight(200)

        self._signals_container = QWidget()
        self._signals_container.setStyleSheet(f"background:{SURFACE2};")
        self._signals_inner = QVBoxLayout(self._signals_container)
        self._signals_inner.setContentsMargins(8, 4, 8, 4)
        self._signals_inner.setSpacing(4)
        self._signals_inner.addStretch()
        self._signals_scroll.setWidget(self._signals_container)
        vl.addWidget(self._signals_scroll)
        return outer

    # ── One-time chart setup ───────────────────────────────────────────────────
    # -- One-time chart setup -------------------------------------------------
    def _init_chart(self) -> None:
        """
        Single GraphicsLayoutWidget with two PlotItems -- no seam between panels.
        Never called again; all items updated in-place.
        """
        # Single container widget (eliminates the split seam)
        self._glw = pg.GraphicsLayoutWidget()
        self._glw.setBackground(SURFACE)
        self._glw.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        # Price plot (row 0)
        self._price_pi = self._glw.addPlot(row=0, col=0)
        pp = self._price_pi
        pp.hideAxis("bottom")
        pp.showGrid(x=True, y=True, alpha=0.12)
        pp.setMenuEnabled(False)
        pp.hideButtons()
        pp.getAxis("left").setTextPen(pg.mkColor(TEXT2))
        pp.getAxis("left").setStyle(tickTextOffset=6)
        pp.setClipToView(True)

        # Candlestick item -- updated in-place
        self._candle = _CandlestickItem()
        pp.addItem(self._candle)

        # Close curve
        self._close_curve = pg.PlotDataItem(
            pen=pg.mkPen("#2E7AD9", width=0.8), connect="finite"
        )
        pp.addItem(self._close_curve)

        # SMA curves + right-edge labels via InfiniteLine
        self._sma_curves: dict[int, pg.PlotDataItem] = {}
        self._sma_lines:  dict[int, pg.InfiniteLine] = {}
        for window, color in _SMA_COLORS.items():
            curve = pg.PlotDataItem(
                pen=pg.mkPen(color, width=1.3), connect="finite"
            )
            pp.addItem(curve)
            self._sma_curves[window] = curve

            # RGBA tuples -- 8-digit hex strings fail in PyQtGraph mkBrush
            line = pg.InfiniteLine(
                angle=0, movable=False,
                pen=pg.mkPen(color, width=0.5, style=Qt.PenStyle.DotLine),
                label=f"SMA{window}",
                labelOpts={
                    "position": 1.0,
                    "color": color,
                    "fill": pg.mkBrush(255, 255, 255, 200),
                    "border": pg.mkPen(color, width=0.5),
                    "movable": False,
                },
            )
            line.setVisible(False)
            pp.addItem(line)
            self._sma_lines[window] = line

        # Live price line with right-axis label
        self._price_line = pg.InfiniteLine(
            angle=0, movable=False,
            pen=pg.mkPen(ACCENT, width=1.0, style=Qt.PenStyle.DashLine),
            label="hBc-",
            labelOpts={
                "position": 1.0,
                "color": ACCENT,
                "fill": pg.mkBrush(235, 244, 255, 221),
                "border": pg.mkPen(ACCENT, width=0.8),
                "movable": False,
            },
        )
        pp.addItem(self._price_line)

        # Marker pool: vertical line + text label at candle (never recreated)
        self._marker_lines: list[pg.InfiniteLine] = []
        self._marker_labels: list[pg.TextItem]    = []
        for _ in range(_MAX_MARKERS):
            ml = pg.InfiniteLine(
                angle=90, movable=False,
                pen=pg.mkPen(TEXT2, width=1, style=Qt.PenStyle.DashLine),
            )
            ml.setVisible(False)
            pp.addItem(ml)
            self._marker_lines.append(ml)

            ti = pg.TextItem(text="", anchor=(0.5, 0.5))
            ti.setZValue(60)
            ti.setVisible(False)
            pp.addItem(ti, ignoreBounds=True)
            self._marker_labels.append(ti)

        # Crosshair (created once)
        self._v_line = pg.InfiniteLine(
            angle=90, movable=False,
            pen=pg.mkPen(TEXT2 + "60", width=0.8),
        )
        self._h_line = pg.InfiniteLine(
            angle=0, movable=False,
            pen=pg.mkPen(TEXT2 + "60", width=0.8),
        )
        self._cross_lbl = pg.TextItem(
            text="", color=pg.mkColor(TEXT),
            border=pg.mkPen(BORDER),
            fill=pg.mkBrush(255, 255, 255, 238),
            anchor=(0, 1),
        )
        self._cross_lbl.setZValue(100)
        pp.addItem(self._v_line, ignoreBounds=True)
        pp.addItem(self._h_line, ignoreBounds=True)
        pp.addItem(self._cross_lbl, ignoreBounds=True)

        self._mouse_proxy = pg.SignalProxy(
            self._glw.scene().sigMouseMoved,
            rateLimit=60,
            slot=self._on_mouse_move,
        )
        pp.vb.sigXRangeChanged.connect(self._on_xrange_changed)

        # Volume plot (row 1)
        self._vol_time_axis = _TimeAxis("bottom")
        self._vol_pi = self._glw.addPlot(
            row=1, col=0, axisItems={"bottom": self._vol_time_axis}
        )
        vp = self._vol_pi
        vp.showGrid(x=False, y=True, alpha=0.08)
        vp.setMenuEnabled(False)
        vp.hideButtons()
        vp.getAxis("left").setTextPen(pg.mkColor(TEXT2))
        vp.getAxis("left").setStyle(tickTextOffset=6)
        vp.getAxis("bottom").setTextPen(pg.mkColor(TEXT2))
        vp.getAxis("bottom").setStyle(tickTextOffset=6)
        vp.setClipToView(True)
        vp.setXLink(pp)

        # Lock volume panel to 80 px; price panel takes remaining space
        self._glw.ci.layout.setRowStretchFactor(0, 4)
        self._glw.ci.layout.setRowStretchFactor(1, 1)
        self._glw.ci.layout.setRowMaximumHeight(1, 80)

        self._vol_bars = pg.BarGraphItem(x=[], height=[], width=0.6,
                                         brush=pg.mkBrush(SUCCESS))
        vp.addItem(self._vol_bars)

        # HUD overlay
        self._hud = _HudOverlay(self._chart_area)
        self._hud.move(10, 10)

        # Wire into layout
        self._placeholder.setVisible(False)
        self._chart_vl.addWidget(self._glw)
        self._chart_ready = True

        # Per-frame data for crosshair readout
        self._idx_labels: list[str] = []
        self._render_frame = None

    # ── In-place chart update ─────────────────────────────────────────────────
    def _update_chart(self, df, markers: Optional[list] = None) -> None:
        """Update every chart item without touching the PlotWidget structure."""
        if not self._chart_ready or df is None:
            return

        import numpy as np

        frame = df.copy()
        if hasattr(frame.columns, "levels"):
            frame.columns = frame.columns.get_level_values(0)

        required = {"Open", "High", "Low", "Close", "Volume"}
        if not required.issubset(set(frame.columns)):
            return

        frame = frame[list(required)].copy().dropna()
        frame = frame[frame["High"] >= frame["Low"]]
        if frame.empty:
            return

        n = len(frame)
        x = list(range(n))
        self._render_frame = frame

        # ── Time labels ───────────────────────────────────────────────────────
        labels: list[str] = []
        for ts in frame.index:
            try:
                labels.append(ts.strftime("%m/%d %H:%M"))
            except Exception:
                labels.append(str(ts))
        self._idx_labels = labels
        self._vol_time_axis.set_labels(labels)

        # ── Candlesticks ──────────────────────────────────────────────────────
        bars = [
            (float(i), float(row.Open), float(row.Close),
             float(row.Low), float(row.High))
            for i, row in enumerate(frame.itertuples())
        ]
        self._candle.update_bars(bars)

        # ── Close curve ───────────────────────────────────────────────────────
        self._close_curve.setData(
            x=x,
            y=frame["Close"].astype(float).tolist(),
        )

        # ── SMA curves + right-axis labels ───────────────────────────────────
        for window, curve in self._sma_curves.items():
            sma = frame["Close"].rolling(window).mean()
            y = [float(v) if not np.isnan(float(v)) else np.nan
                 for v in sma.values]
            curve.setData(x=x, y=y)
            line = self._sma_lines[window]
            valid = sma.dropna()
            if not valid.empty:
                val = float(valid.iloc[-1])
                line.setPos(val)
                line.label.setFormat(f"SMA{window}  ${val:.2f}")
                line.setVisible(True)
            else:
                line.setVisible(False)

        # ── Live price line ───────────────────────────────────────────────────
        last_close = float(frame["Close"].iloc[-1])
        live_px    = float(self._live_price) if isinstance(self._live_price, float) else last_close
        self._price_line.setPos(live_px)
        prefix = "LIVE  " if live_px != last_close else ""
        self._price_line.label.setFormat(f"{prefix}${live_px:.2f}")

        # ── Volume bars ───────────────────────────────────────────────────────
        vol_brushes = [
            pg.mkBrush(SUCCESS if row.Close >= row.Open else DANGER)
            for row in frame.itertuples()
        ]
        self._vol_bars.setOpts(
            x=x,
            height=frame["Volume"].astype(float).tolist(),
            width=0.6,
            brushes=vol_brushes,
        )

        # ── Signal markers: vertical line + label at candle price ────────────
        for ml in self._marker_lines:
            ml.setVisible(False)
        for ti in self._marker_labels:
            ti.setVisible(False)

        for i, marker in enumerate((markers or [])[:_MAX_MARKERS]):
            bar_idx = int(marker.get("bar_index", n - 1))
            if not (0 <= bar_idx < n):
                continue
            sig     = marker.get("signal", {})
            bullish = sig.get("bullish")
            focused = bool(marker.get("focused", False))
            color   = SUCCESS if bullish is True else DANGER if bullish is False else WARNING

            # Vertical dashed line at bar
            ml = self._marker_lines[i]
            ml.setPos(float(bar_idx))
            ml.setPen(pg.mkPen(color, width=2.0 if focused else 1.0,
                               style=Qt.PenStyle.DashLine))
            ml.setVisible(True)

            # Label anchored to candle high (bearish/neutral) or low (bullish)
            row = frame.iloc[bar_idx]
            sig_type = str(sig.get("type", "Signal"))
            # Shorten long names
            short_name = sig_type.replace(" Cross", "").replace(" Band", "").replace(" Signal", "")[:22]
            if bullish is True:
                arrow, y_pos = "\u25b2", float(row.Low)    # ▲ below candle
                anchor = (0.5, 1.05)
            elif bullish is False:
                arrow, y_pos = "\u25bc", float(row.High)   # ▼ above candle
                anchor = (0.5, -0.05)
            else:
                arrow, y_pos = "\u25cf", float(row.High)   # ● above candle
                anchor = (0.5, -0.05)

            ti = self._marker_labels[i]
            ti.setAnchor(anchor)
            ti.setPos(float(bar_idx), y_pos)
            ti.setHtml(
                f"<div style='text-align:center;background:{color}22;"
                f"border:1px solid {color};border-radius:3px;padding:1px 4px;"
                f"font-size:9px;font-weight:bold;color:{color};white-space:nowrap;'>"
                f"{arrow} {short_name}</div>"
            )
            ti.setVisible(True)

        # ── X range (zoom / pan) ──────────────────────────────────────────────
        if self._view_xrange is None:
            # Show last ~80 bars by default (good for 5 m scalping)
            left  = max(0.0, float(n - 80))
            right = float(n - 1)
            self._view_xrange = (left, right)

        x0, x1 = self._view_xrange
        x0 = max(0.0, min(float(n - 2), x0))
        x1 = max(x0 + 1.0, min(float(n - 1), x1))
        self._price_pi.setXRange(x0, x1, padding=0.02)

        # ── Y range — only visible bars so zoom scales correctly ───────────────
        self._set_y_range_for_view(frame, x0, x1)

        # ── HUD ───────────────────────────────────────────────────────────────
        self._update_hud()

    # ── HUD update ────────────────────────────────────────────────────────────
    def _update_hud(self) -> None:
        lines: list[tuple[str, str]] = []

        if self._mirofish_payload:
            c    = str(self._mirofish_payload.get("consensus", "neutral")).title()
            a    = str(self._mirofish_payload.get("consensus_action", "Wait"))
            pct  = int(self._mirofish_payload.get("consensus_confidence", 0) or 0)
            v    = self._mirofish_payload.get("votes") or {}
            tone = SUCCESS if c.lower()=="bullish" else DANGER if c.lower()=="bearish" else WARNING
            lines.append((f"▶ MiroFish: {c} {pct}% — {a}", tone))
            lines.append((
                f"  Bulls {v.get('bullish',0)}  Bears {v.get('bearish',0)}  Neutral {v.get('neutral',0)}",
                TEXT2,
            ))

        for sig in (self._current_signals or [])[:4]:
            b   = sig.get("bullish")
            ic  = "↑" if b is True else "↓" if b is False else "●"
            col = SUCCESS if b is True else DANGER if b is False else WARNING
            lines.append((f"{ic} {sig.get('type','Signal')[:36]}", col))

        # TradingView MCP — recommendation + key indicator values
        if self._tv_data:
            rec    = self._tv_data.get("recommendation", "")
            buys   = self._tv_data.get("buy_count")
            sells  = self._tv_data.get("sell_count")
            rsi    = self._tv_data.get("rsi")
            adx    = self._tv_data.get("adx")
            macd_s = self._tv_data.get("macd_signal", "")
            if rec:
                rv = rec.upper()
                tv_col = SUCCESS if "BUY" in rv and "SELL" not in rv else DANGER if "SELL" in rv else WARNING
                count_str  = f" ({buys}B/{sells}S)" if buys is not None and sells is not None else ""
                rsi_str    = f"  RSI {rsi:.1f}" if rsi is not None else ""
                adx_str    = f"  ADX {adx:.1f}" if adx is not None else ""
                macd_str   = (f"  MACD↑" if macd_s == "BUY" else f"  MACD↓" if macd_s == "SELL" else "")
                lines.append((f"▶ TV:{rec}{count_str}{rsi_str}{adx_str}{macd_str}", tv_col))

        # Earnings
        earn_text, earn_color = self._get_earnings_label()
        if earn_text:
            lines.append((earn_text, earn_color))

        self._hud.update_lines(lines)

    # ── Earnings helper ───────────────────────────────────────────────────────
    def _get_earnings_label(self) -> tuple[str, str]:
        raw = self._stock_context.get("next_earnings")
        if not raw or raw == "N/A":
            return "", TEXT2

        def _pick_dt(value):
            if isinstance(value, (list, tuple)):
                for item in value:
                    v = _pick_dt(item)
                    if v is not None:
                        return v
                return None
            if hasattr(value, "to_pydatetime"):
                try:
                    return value.to_pydatetime()
                except Exception:
                    return None
            if isinstance(value, datetime):
                return value
            if isinstance(value, str):
                txt = value.strip().replace("Z", "")
                if not txt:
                    return None
                for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S",
                            "%Y-%m-%dT%H:%M:%S", "%m/%d/%Y"):
                    try:
                        return datetime.strptime(txt[:19], fmt)
                    except Exception:
                        continue
            return None

        dt = _pick_dt(raw)
        if dt is None:
            return "", TEXT2
        delta = (dt.date() - datetime.now().date()).days
        if delta < 0:
            return f"Earnings: {dt.strftime('%b %d')} (passed)", TEXT2
        if delta == 0:
            return "Earnings: TODAY", WARNING
        if delta <= 7:
            return f"Earnings in {delta}d ({dt.strftime('%b %d')})", ACCENT
        return f"Earnings: {dt.strftime('%b %d')}", TEXT2

    # ── Signal bar index resolver ─────────────────────────────────────────────
    def _resolve_signal_bar_index(self, chart_df, signal_df, sig: dict) -> int:
        n = len(chart_df)
        if n <= 0:
            return 0

        def _pos(label):
            try:
                p = int(chart_df.index.get_indexer([label])[0])
                return p if p >= 0 else None
            except Exception:
                return None

        def _last_true(cond):
            try:
                truthy = cond.fillna(False)
                if not bool(truthy.any()):
                    return None
                return _pos(truthy[truthy].index[-1])
            except Exception:
                return None

        typ = str(sig.get("type", "")).lower()
        s = signal_df
        if s is not None and hasattr(s, "columns") and len(s) > 0:
            try:
                if hasattr(s.columns, "levels"):
                    s = s.copy()
                    s.columns = s.columns.get_level_values(0)
            except Exception:
                pass

            checks = [
                ("rsi recovery cross", lambda: _last_true((s["rsi"].shift(1) < 30) & (s["rsi"] >= 30)) if "rsi" in s.columns else None),
                ("rsi overbought exit", lambda: _last_true((s["rsi"].shift(1) > 70) & (s["rsi"] <= 70)) if "rsi" in s.columns else None),
                ("rsi oversold",        lambda: _last_true(s["rsi"] < 30) if "rsi" in s.columns else None),
                ("rsi overbought",      lambda: _last_true(s["rsi"] > 70) if "rsi" in s.columns else None),
                ("macd bullish",        lambda: _last_true((s["macd"].shift(1) < s["macd_signal"].shift(1)) & (s["macd"] >= s["macd_signal"])) if {"macd","macd_signal"}.issubset(s.columns) else None),
                ("macd bearish",        lambda: _last_true((s["macd"].shift(1) > s["macd_signal"].shift(1)) & (s["macd"] <= s["macd_signal"])) if {"macd","macd_signal"}.issubset(s.columns) else None),
                ("golden cross",        lambda: _last_true((s["sma20"].shift(1) < s["sma50"].shift(1)) & (s["sma20"] >= s["sma50"])) if {"sma20","sma50"}.issubset(s.columns) else None),
                ("death cross",         lambda: _last_true((s["sma20"].shift(1) > s["sma50"].shift(1)) & (s["sma20"] <= s["sma50"])) if {"sma20","sma50"}.issubset(s.columns) else None),
                ("volume spike",        lambda: _last_true((s["Volume"].rolling(20).mean() > 0) & ((s["Volume"] / s["Volume"].rolling(20).mean()) >= 2.0)) if "Volume" in s.columns else None),
                ("upper bollinger",     lambda: _last_true(s["Close"] >= s["bb_upper"] * 0.995) if {"Close","bb_upper"}.issubset(s.columns) else None),
                ("lower bollinger",     lambda: _last_true(s["Close"] <= s["bb_lower"] * 1.005) if {"Close","bb_lower"}.issubset(s.columns) else None),
            ]
            for key, fn in checks:
                if key in typ:
                    pos = fn()
                    if pos is not None:
                        return pos

        # Price-string fallback
        text = " ".join([str(sig.get(k,"")) for k in ("value","short","explanation")])
        m = re.search(r"\$(\d+(?:\.\d+)?)", text)
        if m:
            try:
                tp  = float(m.group(1))
                idx = (chart_df["Close"] - tp).abs().idxmin()
                pos = int(chart_df.index.get_indexer([idx])[0])
                if pos >= 0:
                    return pos
            except Exception:
                pass

        lb = min(40, n)
        try:
            if "support" in typ or "oversold" in typ or "lower" in typ:
                idx = chart_df["Low"].iloc[-lb:].idxmin()
                return max(0, int(chart_df.index.get_indexer([idx])[0]))
            if "resistance" in typ or "overbought" in typ or "upper" in typ:
                idx = chart_df["High"].iloc[-lb:].idxmax()
                return max(0, int(chart_df.index.get_indexer([idx])[0]))
        except Exception:
            pass

        return n - 1

    # ── Active markers builder ────────────────────────────────────────────────
    def _build_active_markers(self) -> list[dict]:
        markers: list[dict] = []
        if self._current_df is None or not self._current_signals:
            return markers

        for idx in sorted(self._expanded_signal_indices):
            if 0 <= idx < len(self._current_signals):
                sig = self._current_signals[idx]
                markers.append({
                    "signal":    sig,
                    "bar_index": self._resolve_signal_bar_index(
                        self._current_df, self._signal_df, sig
                    ),
                    "focused":   idx == self._focused_signal_index,
                })

        if not markers:
            ranked = [
                (self._resolve_signal_bar_index(self._current_df, self._signal_df, s), i, s)
                for i, s in enumerate(self._current_signals)
            ]
            ranked.sort(key=lambda t: t[0], reverse=True)
            for bar_index, idx, sig in ranked[:3]:
                markers.append({"signal": sig, "bar_index": bar_index, "focused": False})

        return markers

    # ── Public API ────────────────────────────────────────────────────────────
    def load_ticker(self, ticker: str) -> None:
        if ticker:
            ticker = ticker.upper()
            self._ticker_input.setText(ticker)
            self._tv_data = {}
            self._fetch(ticker, reset_patterns=True)
            self._fetch_tv_data(ticker)

    def selected_ticker(self) -> str:
        typed = self._ticker_input.text().strip().upper()
        return typed or (self._current_ticker or "")

    def set_mirofish_payload(self, payload: dict) -> None:
        self._mirofish_payload = payload or {}
        self._update_hud()

    def set_stock_context(self, stock_data: dict) -> None:
        self._stock_context = stock_data or {}
        self._update_hud()

    # ── Internal controls ─────────────────────────────────────────────────────
    def _toggle_realtime(self) -> None:
        self._realtime_enabled = not self._realtime_enabled
        on = self._realtime_enabled
        self._rt_btn.setText("RT ON" if on else "RT OFF")
        self._rt_btn.setStyleSheet(f"""
            QPushButton {{
                background:{ACCENTBG if on else BG};
                color:{ACCENT if on else TEXT2};
                border:1px solid {ACCENT if on else BORDER};
                border-radius:8px; font-size:11px; font-weight:700;
            }}
            QPushButton:hover {{ background:#DCEBFF; }}
        """)

    def _on_tf(self, label: str) -> None:
        for lbl, btn in self._tf_buttons.items():
            btn.setChecked(lbl == label)
        self._current_period = label
        self._view_xrange = None
        if self._current_ticker:
            self._fetch(self._current_ticker, reset_patterns=True)

    def _on_load(self) -> None:
        ticker = self._ticker_input.text().strip().upper()
        if ticker:
            self._view_xrange = None
            self._tv_data = {}
            self._fetch(ticker, reset_patterns=True)
            self._fetch_tv_data(ticker)

    def _on_refresh_timer(self) -> None:
        if not self._realtime_enabled:
            return
        if not self._current_ticker:
            return
        if time.time() < self._hold_view_until:
            return
        if not self._load_btn.isEnabled():
            return
        self._fetch(self._current_ticker, reset_patterns=False)

    def _zoom_in(self) -> None:
        if self._current_df is None or self._render_frame is None:
            return
        n = len(self._render_frame)
        if self._view_xrange is None:
            self._view_xrange = (max(0.0, float(n - 80)), float(n - 1))
        x0, x1 = self._view_xrange
        span = max(10.0, (x1 - x0) * 0.7)
        center = (x0 + x1) / 2
        self._view_xrange = (
            max(0.0, center - span / 2),
            min(float(n - 1), center + span / 2),
        )
        self._hold_view_until = time.time() + 12
        self._price_pi.setXRange(*self._view_xrange, padding=0.02)

    def _zoom_out(self) -> None:
        if self._current_df is None or self._render_frame is None:
            return
        n = len(self._render_frame)
        if self._view_xrange is None:
            self._view_xrange = (max(0.0, float(n - 80)), float(n - 1))
        x0, x1 = self._view_xrange
        span = min(float(n), (x1 - x0) / 0.7)
        center = (x0 + x1) / 2
        self._view_xrange = (
            max(0.0, center - span / 2),
            min(float(n - 1), center + span / 2),
        )
        self._hold_view_until = time.time() + 12
        self._price_pi.setXRange(*self._view_xrange, padding=0.02)

    # ── Crosshair ─────────────────────────────────────────────────────────────
    def _on_mouse_move(self, evt) -> None:
        if not self._chart_ready:
            return
        pos = evt[0]
        vb  = self._price_pi.vb
        if not self._price_pi.sceneBoundingRect().contains(pos):
            return
        mp    = vb.mapSceneToView(pos)
        xv    = float(mp.x())
        yv    = float(mp.y())
        i     = int(round(xv))
        n     = len(self._idx_labels)
        if n == 0 or i < 0 or i >= n:
            return
        self._v_line.setPos(xv)
        self._h_line.setPos(yv)
        frame = self._render_frame
        if frame is not None and i < len(frame):
            row   = frame.iloc[i]
            stamp = self._idx_labels[i]
            o, h, l, c = float(row.Open), float(row.High), float(row.Low), float(row.Close)
            chg   = ((c - o) / o * 100) if o != 0 else 0
            color = SUCCESS if c >= o else DANGER
            self._cross_lbl.setPos(xv + 0.3, yv)
            self._cross_lbl.setHtml(
                f"<div style='background:{SURFACE};color:{TEXT};"
                f"border:1px solid {BORDER};border-radius:4px;"
                f"padding:3px 6px;font-size:10px;line-height:1.5;'>"
                f"<b>{stamp}</b><br/>"
                f"O ${o:.2f}  H ${h:.2f}  L ${l:.2f}  <span style='color:{color};'>"
                f"C ${c:.2f} ({chg:+.2f}%)</span>"
                f"</div>"
            )

    def _set_y_range_for_view(self, frame=None, x0: float = None, x1: float = None) -> None:
        """Scale Y axis to the bars currently in view. Safe to call at any time."""
        if not self._chart_ready:
            return
        if frame is None:
            frame = self._render_frame
        if frame is None or frame.empty:
            return
        n = len(frame)
        if x0 is None or x1 is None:
            if self._view_xrange is None:
                return
            x0, x1 = self._view_xrange
        x0_i = max(0, int(x0))
        x1_i = min(n - 1, int(x1) + 2)   # +2 keeps the rightmost partial bar
        vis = frame.iloc[x0_i : x1_i + 1]
        if vis.empty:
            vis = frame
        try:
            lo  = float(vis["Low"].min())
            hi  = float(vis["High"].max())
        except Exception:
            return
        pad = max((hi - lo) * 0.08, 0.02)
        self._price_pi.setYRange(lo - pad, hi + pad * 1.6, padding=0)

    def _on_xrange_changed(self, _vb, rng) -> None:
        try:
            if isinstance(rng, (list, tuple)) and len(rng) == 2:
                x0, x1 = float(rng[0]), float(rng[1])
                self._view_xrange = (x0, x1)
                self._hold_view_until = time.time() + 12
                # Debounce: restart timer so setYRange is called 40ms after
                # the last event, never inside an active paint/layout cycle.
                self._yrange_timer.start()
        except Exception:
            pass

    # ── Data fetching ─────────────────────────────────────────────────────────
    def _fetch(self, ticker: str, reset_patterns: bool = False) -> None:
        self._current_ticker = ticker
        self._fetch_id += 1
        my_id = self._fetch_id
        self._fetch_options[my_id] = {"reset_patterns": reset_patterns}

        self._load_btn.setEnabled(False)
        self._status_lbl.setText(f"Loading {ticker}…")

        period, interval = _PERIODS[self._current_period]
        thread = QThread()
        worker = _ChartWorker(ticker, period, interval)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(
            lambda payload, err, _id=my_id: self._on_chart_ready(payload, err, _id)
        )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(
            lambda _p=None, _e="", w=worker:
                self._active_workers.remove(w) if w in self._active_workers else None
        )
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(
            lambda t=thread:
                self._active_threads.remove(t) if t in self._active_threads else None
        )
        self._active_workers.append(worker)
        self._active_threads.append(thread)
        thread.start()
        QTimer.singleShot(25_000, lambda _id=my_id: self._on_fetch_timeout(_id))

    def _on_fetch_timeout(self, fetch_id: int) -> None:
        if fetch_id != self._fetch_id:
            return
        if self._load_btn.isEnabled():
            return
        self._fetch_options.pop(fetch_id, None)
        self._load_btn.setEnabled(True)
        self._status_lbl.setText("Error: data request timed out")

    def _on_chart_ready(self, payload, error: str, fetch_id: int = -1) -> None:
        if fetch_id != self._fetch_id:
            return
        opts = self._fetch_options.pop(fetch_id, {})
        self._load_btn.setEnabled(True)
        self._pattern_btn.setEnabled(True)

        data = payload if isinstance(payload, dict) else {
            "df": payload, "live_price": None, "live_ts": None
        }
        df = data.get("df")
        self._live_price = data.get("live_price")

        if df is None or (hasattr(df, "empty") and df.empty):
            self._status_lbl.setText(f"Error: {error}" if error else "No data returned")
            return

        self._current_df = df

        if opts.get("reset_patterns"):
            self._current_signals = []
            self._signal_df = None
            self._expanded_signal_indices.clear()
            self._focused_signal_index = None
            self._view_xrange = None
            self._clear_signals()

        n = len(df)
        live_txt = f"  |  Live ${self._live_price:.2f}" if isinstance(self._live_price, float) else ""
        sig_hint = (
            f"{len(self._current_signals)} pattern(s) ready"
            if self._current_signals else "Click Patterns to detect"
        )
        self._status_lbl.setText(f"{self._current_ticker} — {n} bars  |  {sig_hint}{live_txt}")

        if self._chart_ready:
            self._update_chart(df, self._build_active_markers())

        if opts.get("reset_patterns") and self._pattern_btn.isEnabled():
            QTimer.singleShot(80, self._on_detect_patterns)
        elif (self._auto_pattern_enabled
              and self._pattern_btn.isEnabled()
              and self._realtime_enabled):
            now = time.time()
            if now - self._last_auto_pattern_ts >= self._auto_pattern_interval_sec:
                self._last_auto_pattern_ts = now
                QTimer.singleShot(80, lambda: self._on_detect_patterns(auto=True))

    # ── TradingView MCP fetch ─────────────────────────────────────────────────
    def _fetch_tv_data(self, ticker: str) -> None:
        """Kick off a background fetch of TradingView technical analysis."""
        self._tv_fetch_id += 1
        my_id = self._tv_fetch_id

        worker = _TvWorker(ticker)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(
            lambda txt, err, _id=my_id: self._on_tv_ready(txt, err, _id)
        )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(
            lambda t=thread:
                self._tv_threads.remove(t) if t in self._tv_threads else None
        )
        self._tv_threads.append(thread)
        self._tv_workers.append(worker)
        thread.start()

    def _on_tv_ready(self, data: object, error: str, fetch_id: int) -> None:
        """Store parsed TV data and refresh HUD + signal cards."""
        if fetch_id != self._tv_fetch_id:
            return
        if not isinstance(data, dict) or not data:
            return
        self._tv_data = data
        self._update_hud()
        # Re-render signal cards so TV badges appear without a full redraw
        if self._current_signals:
            self._render_signals(self._current_signals)

    # ── Pattern detection ─────────────────────────────────────────────────────
    def _on_detect_patterns(self, auto: bool = False) -> None:
        if not self._current_ticker or self._current_df is None:
            return
        if not self._pattern_btn.isEnabled():
            return

        self._pattern_id += 1
        my_id = self._pattern_id
        self._pattern_options[my_id] = {"auto": bool(auto)}

        self._pattern_btn.setEnabled(False)
        if not auto:
            self._status_lbl.setText(f"Analysing patterns for {self._current_ticker}…")
            self._clear_signals()

        period, interval = _PERIODS[self._current_period]
        thread = QThread()
        worker = _PatternWorker(self._current_ticker, period, interval)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(
            lambda s, sdf, e, _id=my_id: self._on_patterns_ready(s, sdf, e, _id)
        )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(
            lambda _s=None, _sdf=None, _e="", w=worker:
                self._active_workers.remove(w) if w in self._active_workers else None
        )
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(
            lambda t=thread:
                self._active_threads.remove(t) if t in self._active_threads else None
        )
        self._active_workers.append(worker)
        self._active_threads.append(thread)
        thread.start()
        QTimer.singleShot(25_000, lambda _id=my_id: self._on_patterns_timeout(_id))

    def _on_patterns_timeout(self, pattern_id: int) -> None:
        if pattern_id != self._pattern_id:
            return
        if self._pattern_btn.isEnabled():
            return
        self._pattern_btn.setEnabled(True)
        self._status_lbl.setText("Pattern detection timed out")
        self._pattern_options.pop(pattern_id, None)

    def _on_patterns_ready(self, signals, signal_df, error: str,
                           pattern_id: int = -1) -> None:
        if pattern_id != self._pattern_id:
            return
        opts = self._pattern_options.pop(pattern_id, {})
        auto = bool(opts.get("auto", False))
        self._pattern_btn.setEnabled(True)

        if error:
            self._status_lbl.setText(f"Pattern error: {error}")
            return

        prev_exp    = set(self._expanded_signal_indices)
        prev_focus  = self._focused_signal_index
        self._current_signals = signals
        self._signal_df       = signal_df

        if auto:
            self._expanded_signal_indices = {
                i for i in prev_exp if 0 <= i < len(signals)
            }
            self._focused_signal_index = (
                prev_focus
                if isinstance(prev_focus, int) and 0 <= prev_focus < len(signals)
                else None
            )
            self._status_lbl.setText(
                f"{self._current_ticker} — live patterns updated ({len(signals)})"
            )
        else:
            self._expanded_signal_indices.clear()
            self._focused_signal_index = None
            self._status_lbl.setText(
                f"{self._current_ticker} — {len(signals)} pattern(s) detected"
            )

        if self._current_df is not None and self._chart_ready:
            self._update_chart(self._current_df, self._build_active_markers())

        self._render_signals(signals)

    # -- Markers-only update (no axis range change) ---------------------------
    def _update_markers_only(self) -> None:
        """Update only marker lines and HUD without touching Y/X axis ranges.
        Called by _on_signal_toggled so clicking a card does not resize the chart.
        """
        if not self._chart_ready or self._render_frame is None:
            return
        markers = self._build_active_markers()
        frame = self._render_frame
        n = len(frame)
        for ml in self._marker_lines:
            ml.setVisible(False)
        for ti in self._marker_labels:
            ti.setVisible(False)
        for i, marker in enumerate((markers or [])[:_MAX_MARKERS]):
            bar_idx = int(marker.get("bar_index", n - 1))
            if not (0 <= bar_idx < n):
                continue
            sig     = marker.get("signal", {})
            bullish = sig.get("bullish")
            focused = bool(marker.get("focused", False))
            color   = SUCCESS if bullish is True else DANGER if bullish is False else WARNING
            ml = self._marker_lines[i]
            ml.setPos(float(bar_idx))
            ml.setPen(pg.mkPen(
                color,
                width=2.0 if focused else 1.0,
                style=Qt.PenStyle.DashLine,
            ))
            ml.setVisible(True)
            # Label anchored to candle high (bearish/neutral) or low (bullish)
            row = frame.iloc[bar_idx]
            sig_type = str(sig.get("type", "Signal"))
            short_name = sig_type.replace(" Cross", "").replace(" Band", "").replace(" Signal", "")[:22]
            if bullish is True:
                arrow, y_pos = "\u25b2", float(row.Low)    # ▲ below candle
                anchor = (0.5, 1.05)
            elif bullish is False:
                arrow, y_pos = "\u25bc", float(row.High)   # ▼ above candle
                anchor = (0.5, -0.05)
            else:
                arrow, y_pos = "\u25cf", float(row.High)   # ● above candle
                anchor = (0.5, -0.05)
            ti = self._marker_labels[i]
            ti.setAnchor(anchor)
            ti.setPos(float(bar_idx), y_pos)
            ti.setHtml(
                f"<div style='text-align:center;background:{color}22;"
                f"border:1px solid {color};border-radius:3px;padding:1px 4px;"
                f"font-size:9px;font-weight:bold;color:{color};white-space:nowrap;'>"
                f"{arrow} {short_name}</div>"
            )
            ti.setVisible(True)
        self._update_hud()

    def _on_signal_toggled(self, signal_index: int, expanded: bool) -> None:
        if expanded:
            self._expanded_signal_indices.add(signal_index)
            self._focused_signal_index = signal_index
        else:
            self._expanded_signal_indices.discard(signal_index)
            if self._focused_signal_index == signal_index:
                self._focused_signal_index = (
                    max(self._expanded_signal_indices)
                    if self._expanded_signal_indices else None
                )
        # Only update markers -- avoids resizing chart when clicking signal cards
        self._update_markers_only()
        self._render_signals(self._current_signals)

    # ── Signal cards ──────────────────────────────────────────────────────────
    def _clear_signals(self) -> None:
        while self._signals_inner.count() > 1:
            item = self._signals_inner.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

    def _render_signals(self, signals: list[dict]) -> None:
        self._clear_signals()
        if not signals:
            empty = QLabel("No patterns detected yet.")
            empty.setStyleSheet(f"color:{TEXT2};font-size:11px;padding:8px;")
            self._signals_inner.insertWidget(0, empty)
            return
        for idx, sig in enumerate(signals):
            card = self._build_signal_card(idx, sig)
            self._signals_inner.insertWidget(idx, card)

    def _build_tv_detail(self, sig_type: str) -> str:
        """
        Build a short human-readable TV data block for a specific signal type.
        Only shown when the card is expanded.
        """
        if not self._tv_data:
            return ""
        lower = sig_type.lower()
        parts: list[str] = []

        rec = self._tv_data.get("recommendation")
        buys = self._tv_data.get("buy_count")
        sells = self._tv_data.get("sell_count")
        if rec:
            count = f" ({buys}B/{sells}S)" if buys is not None and sells is not None else ""
            parts.append(f"TV overall: {rec}{count}")

        # Per-indicator TV values
        if "rsi" in lower or "stoch" in lower:
            rsi = self._tv_data.get("rsi")
            rs  = self._tv_data.get("rsi_signal", "")
            sk  = self._tv_data.get("stoch_k")
            ss  = self._tv_data.get("stoch_signal", "")
            if rsi is not None:
                parts.append(f"TV RSI: {rsi:.1f} [{rs}]")
            if sk is not None:
                parts.append(f"TV Stoch %K: {sk:.1f} [{ss}]")
        elif "macd" in lower:
            mv = self._tv_data.get("macd")
            ms = self._tv_data.get("macd_signal", "")
            if mv is not None:
                parts.append(f"TV MACD: {mv:.4f} [{ms}]")
        elif "bollinger" in lower or "band" in lower:
            bs = self._tv_data.get("bb_signal", "")
            if bs:
                parts.append(f"TV Bollinger: [{bs}]")
        elif "ema" in lower:
            es = self._tv_data.get("ema_signal", "")
            if es:
                parts.append(f"TV EMA: [{es}]")
        elif "golden" in lower or "death" in lower or "sma" in lower:
            s20 = self._tv_data.get("sma20_signal", "")
            s50 = self._tv_data.get("sma50_signal", "")
            if s20:
                parts.append(f"TV SMA20: [{s20}]")
            if s50:
                parts.append(f"TV SMA50: [{s50}]")
        elif "adx" in lower:
            adx = self._tv_data.get("adx")
            if adx is not None:
                parts.append(f"TV ADX: {adx:.1f}")

        if not parts:
            return ""
        return "  |  ".join(parts)

    def _build_signal_card(self, idx: int, sig: dict) -> QWidget:
        bullish = sig.get("bullish")
        color   = SUCCESS if bullish is True else DANGER if bullish is False else WARNING
        icon    = "↑" if bullish is True else "↓" if bullish is False else "●"
        is_exp  = idx in self._expanded_signal_indices

        card = QFrame()
        card.setStyleSheet(f"""
            QFrame {{
                background:{SURFACE}; border:1px solid {BORDER};
                border-left:3px solid {color}; border-radius:6px;
            }}
        """)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(8, 6, 8, 6)
        vl.setSpacing(4)

        # Header row
        header = QWidget()
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)

        icon_lbl = QLabel(icon)
        icon_lbl.setFixedWidth(16)
        icon_lbl.setStyleSheet(f"color:{color};font-size:14px;font-weight:700;background:transparent;border:none;")
        hl.addWidget(icon_lbl)

        type_lbl = QLabel(str(sig.get("type", "Signal")))
        type_lbl.setStyleSheet(f"color:{TEXT};font-size:11px;font-weight:700;background:transparent;border:none;")
        hl.addWidget(type_lbl, 1)

        short_lbl = QLabel(str(sig.get("short", ""))[:40])
        short_lbl.setStyleSheet(f"color:{TEXT2};font-size:10px;background:transparent;border:none;")
        hl.addWidget(short_lbl)

        # TV MCP confirmation badge (e.g. "TV:BUY", "TV:STRONG_SELL")
        tv_badge = _get_tv_badge(str(sig.get("type", "")), self._tv_data)
        if tv_badge:
            btext, bcol = tv_badge
            badge = QLabel(btext)
            badge.setStyleSheet(
                f"color:{bcol};font-size:8px;font-weight:800;"
                f"border:1px solid {bcol};border-radius:3px;padding:0 3px;"
                f"background:{bcol}18;font-family:{FONT};"
            )
            hl.addWidget(badge)

        vl.addWidget(header)

        if is_exp:
            if sig.get("explanation"):
                exp_lbl = QLabel(str(sig["explanation"]))
                exp_lbl.setWordWrap(True)
                exp_lbl.setStyleSheet(f"color:{TEXT};font-size:10px;background:transparent;border:none;")
                vl.addWidget(exp_lbl)
            # TV detail block (only visible when expanded)
            tv_detail = self._build_tv_detail(str(sig.get("type", "")))
            if tv_detail:
                tv_lbl = QLabel(tv_detail)
                tv_lbl.setWordWrap(True)
                tv_lbl.setStyleSheet(
                    f"color:{TEXT2};font-size:9px;background:{ACCENTBG};"
                    f"border:1px solid {BORDER};border-radius:4px;"
                    f"padding:3px 5px;font-family:{FONT};"
                )
                vl.addWidget(tv_lbl)
            if sig.get("action"):
                act_lbl = QLabel(f"▸ {sig['action']}")
                act_lbl.setWordWrap(True)
                act_lbl.setStyleSheet(
                    f"color:{color};font-size:10px;font-weight:600;"
                    f"background:transparent;border:none;"
                )
                vl.addWidget(act_lbl)

        # Toggle expand on click
        def _toggle(_checked, _idx=idx, _exp=is_exp):
            self._on_signal_toggled(_idx, not _exp)

        card.mousePressEvent = _toggle  # type: ignore[assignment]
        return card
