"""
TradeWatch AI — Overlay UI v6
Main tabs: Analysis | Chat | News | Agents | History | Settings | Chart
- News tab: rich cards with sentiment, source, clickable links, video badges
- Agents tab: MiroFish-inspired multi-agent directional positions
- ReportView: full markdown including tables, clickable links
- Chat: message bubbles with markdown
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
from dataclasses import dataclass, asdict, field
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from PyQt6.QtCore import (
    Qt, QObject, QEvent, QPoint, QTimer, pyqtSignal, QSize, QUrl, QByteArray, QBuffer,
)
from PyQt6.QtGui import QPixmap, QImage, QColor, QTextCursor, QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QPushButton, QScrollArea, QSlider, QSpinBox, QTextBrowser,
    QVBoxLayout, QWidget, QStackedWidget, QPlainTextEdit, QSizePolicy, QLineEdit,
    QDialog, QDialogButtonBox,
)
from time_utils import format_market_clock, format_market_date, now_market

HISTORY_FILE = os.path.join(os.path.dirname(__file__), "..", "history.json")

from ui.chart_widget import ChartWidget  # noqa: E402

# ── Palette ───────────────────────────────────────────────────────────────────
BG        = "#F2F2F7"
SURFACE   = "#FFFFFF"
TEXT      = "#4E5561"
TEXT2     = "#8D95A3"
ACCENT    = "#007AFF"
ACCENTBG  = "#EBF4FF"
BORDER    = "#E5E5EA"
DANGER    = "#FF3B30"
SUCCESS   = "#34C759"
WARNING   = "#FF9500"
CHAT_AI   = "#F0F0F5"
VIDEO_CLR = "#FF6B00"
FONT_STACK = "'SF Pro Display','SF Pro Text','Segoe UI Variable Text','Segoe UI',Arial,sans-serif"

MAX_HISTORY   = 50
MAX_TABS      = 8
RESIZE_MARGIN = 8
HEADER_H      = 62
NAVBAR_H      = 44

SENTIMENT_COLORS = {
    "positive": SUCCESS,
    "bullish":  SUCCESS,
    "negative": DANGER,
    "bearish":  DANGER,
    "neutral":  TEXT2,
    "":         TEXT2,
}


# ── Data ──────────────────────────────────────────────────────────────────────
@dataclass
class HistoryEntry:
    ticker:     str
    price_info: str
    report:     str
    timestamp:  str
    date:       str = ""
    screenshot_b64: str = ""
    pattern_regions: list[dict] = field(default_factory=list)


# ── Edge resize + header drag ─────────────────────────────────────────────────
class _WindowFilter(QObject):
    def __init__(self, win: QMainWindow):
        super().__init__(win)
        self._win = win

    def _edges(self, gpos: QPoint) -> Qt.Edge:
        lp = self._win.mapFromGlobal(gpos)
        x, y = lp.x(), lp.y()
        w, h = self._win.width(), self._win.height()
        m = RESIZE_MARGIN
        e = Qt.Edge(0)
        if x <= m:     e |= Qt.Edge.LeftEdge
        if x >= w - m: e |= Qt.Edge.RightEdge
        if y <= m:     e |= Qt.Edge.TopEdge
        if y >= h - m: e |= Qt.Edge.BottomEdge
        return e

    @staticmethod
    def _cursor(e: Qt.Edge) -> Qt.CursorShape:
        L = bool(e & Qt.Edge.LeftEdge);  R = bool(e & Qt.Edge.RightEdge)
        T = bool(e & Qt.Edge.TopEdge);   B = bool(e & Qt.Edge.BottomEdge)
        if (L and T) or (R and B): return Qt.CursorShape.SizeFDiagCursor
        if (R and T) or (L and B): return Qt.CursorShape.SizeBDiagCursor
        if L or R:                 return Qt.CursorShape.SizeHorCursor
        if T or B:                 return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def eventFilter(self, obj, event) -> bool:
        t = event.type()
        if t == QEvent.Type.MouseMove:
            gpos = event.globalPosition().toPoint()
            e = self._edges(gpos)
            self._win.setCursor(self._cursor(e)) if e else self._win.unsetCursor()
        elif t == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                gpos = event.globalPosition().toPoint()
                e = self._edges(gpos)
                if e:
                    h = self._win.windowHandle()
                    if h: h.startSystemResize(e)
                    return True
                lp = self._win.mapFromGlobal(gpos)
                if lp.y() < HEADER_H:
                    widget_at = QApplication.widgetAt(gpos)
                    if widget_at and not isinstance(
                        widget_at,
                        (QPushButton, QLineEdit, QPlainTextEdit, QTextBrowser, QSlider, QSpinBox),
                    ):
                        h = self._win.windowHandle()
                        if h: h.startSystemMove()
                        return True
        return False


# ── Chat input box (Enter = send, Shift+Enter = newline) ─────────────────────
class ChatInput(QPlainTextEdit):
    submitted = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setPlaceholderText("Ask anything about this stock… (Enter to send)")
        self.setFixedHeight(52)
        self.setStyleSheet(f"""
            QPlainTextEdit {{
                background: {SURFACE};
                border: 1px solid {BORDER};
                border-radius: 10px;
                padding: 8px 12px;
                font-size: 13px;
                color: {TEXT};
            }}
            QPlainTextEdit:focus {{
                border-color: {ACCENT};
            }}
        """)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                text = self.toPlainText().strip()
                if text:
                    self.submitted.emit(text)
                    self.clear()
                return
        super().keyPressEvent(event)


class ClickableLabel(QLabel):
    clicked = pyqtSignal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


# ── Markdown report renderer ──────────────────────────────────────────────────
class ReportView(QTextBrowser):
    """
    Rich markdown renderer with support for:
    - Headers (h1/h2/h3)
    - Bold/italic/code inline
    - Bullet lists
    - Markdown tables
    - Clickable hyperlinks [text](url)
    - Horizontal rules
    """

    image_requested = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setOpenExternalLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            f"background:{SURFACE}; color:{TEXT}; border:none; padding:16px;"
            f"font-family:{FONT_STACK}; font-size:13px;"
        )
        self.anchorClicked.connect(self._open_url)

    def _open_url(self, url: QUrl):
        if url.scheme() == "twimg":
            self.image_requested.emit(url.toString()[6:])
            return
        QDesktopServices.openUrl(url)

    def set_md(self, text: str):
        self.setHtml(self._render(text))

    def set_html(self, html: str):
        self.setHtml(html)

    def _render(self, md: str) -> str:
        body = self._render_body(md)
        return self._wrap_html(body)

    def _render_body(self, md: str) -> str:
        lines = md.split("\n")
        out: list[str] = []
        in_ul = False
        in_table = False
        table_rows: list[str] = []

        def flush_list():
            nonlocal in_ul
            if in_ul:
                out.append("</ul>")
                in_ul = False

        def flush_table():
            nonlocal in_table, table_rows
            if in_table and table_rows:
                out.append(
                    f'<table style="width:100%;border-collapse:separate;border-spacing:0;'
                    f'margin:12px 0 18px 0;font-size:12px;overflow:hidden;border-radius:12px;">'
                )
                for ri, row in enumerate(table_rows):
                    cells = [c.strip() for c in row.strip().strip("|").split("|")]
                    tag = "th" if ri == 0 else "td"
                    base = f"border:1px solid {BORDER};padding:8px 10px;text-align:left;"
                    style = base + (
                        f"background:{ACCENTBG};font-weight:700;color:{ACCENT};"
                        if ri == 0 else f"color:{TEXT};"
                    )
                    out.append(
                        "<tr>" +
                        "".join(f'<{tag} style="{style}">{self._il(c)}</{tag}>' for c in cells) +
                        "</tr>"
                    )
                out.append("</table>")
            in_table = False
            table_rows.clear()

        for line in lines:
            # ── Table rows ────────────────────────────────────────────────────
            if line.strip().startswith("|"):
                # Separator rows like |---|---| → skip
                if re.match(r'^[\|\s\-:]+$', line.strip()):
                    continue
                flush_list()
                in_table = True
                table_rows.append(line)
                continue
            elif in_table:
                flush_table()

            # ── Headings ──────────────────────────────────────────────────────
            if line.startswith("### "):
                flush_list()
                out.append(
                    f'<h3 style="color:{ACCENT};font-size:14px;font-weight:700;letter-spacing:0.2px;'
                    f'margin:20px 0 6px;">{self._il(line[4:])}</h3>'
                )
            elif line.startswith("## "):
                flush_list()
                out.append(
                    f'<h2 style="color:{TEXT};font-size:20px;font-weight:700;letter-spacing:-0.2px;'
                    f'margin:30px 0 10px;padding-top:14px;border-top:1px solid {BORDER};">{self._il(line[3:])}</h2>'
                )
            elif line.startswith("# "):
                flush_list()
                out.append(
                    f'<h1 style="color:{TEXT};font-size:28px;font-weight:700;letter-spacing:-0.5px;'
                    f'margin:8px 0 14px;">{self._il(line[2:])}</h1>'
                )
            # ── Divider ───────────────────────────────────────────────────────
            elif line.startswith("---"):
                flush_list()
                out.append(f'<hr style="border:none;border-top:1px solid {BORDER};margin:16px 0 20px 0;">')
            # ── Bullet list ───────────────────────────────────────────────────
            elif re.match(r'^[-*] ', line):
                if not in_ul:
                    out.append(f'<ul style="margin:8px 0 16px 0;padding-left:20px;">')
                    in_ul = True
                out.append(f'<li style="margin:5px 0;">{self._il(line[2:])}</li>')
            # ── Blank line ────────────────────────────────────────────────────
            elif line.strip() == "":
                flush_list()
                out.append('<div style="height:8px;"></div>')
            # ── Plain paragraph ───────────────────────────────────────────────
            else:
                flush_list()
                out.append(f'<p style="margin:4px 0 10px 0;color:{TEXT};">{self._il(line)}</p>')

        flush_list()
        flush_table()

        return "".join(out)

    def _wrap_html(self, body: str) -> str:
        return (
            f'<html><body style="background:{SURFACE};color:{TEXT};'
            f"font-family:{FONT_STACK};font-size:14px;"
            f'line-height:1.72;margin:0;padding:0;">{body}</body></html>'
        )

    def _il(self, s: str) -> str:
        """Inline markdown: bold, italic, code, links."""
        # Escape existing HTML entities first
        s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        # Markdown links [text](url) — must come before bold/italic
        s = re.sub(
            r'\[(.+?)\]\((https?://[^\)]+)\)',
            rf'<a href="\2" style="color:{ACCENT};text-decoration:underline;">\1</a>',
            s,
        )
        # Bold
        s = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', s)
        # Italic
        s = re.sub(r'\*(.+?)\*', r'<i>\1</i>', s)
        # Inline code
        s = re.sub(
            r'`(.+?)`',
            f'<code style="background:{ACCENTBG};color:{ACCENT};'
            f'padding:1px 5px;border-radius:4px;font-family:Consolas,monospace;">\\1</code>',
            s,
        )
        return s


# ── News card ─────────────────────────────────────────────────────────────────
def _mk_news_card(article: dict) -> QWidget:
    """
    Build a styled news card widget for a single article.
    Shows: sentiment indicator, source, date, title (clickable), snippet, video badge.
    """
    url       = article.get("url", "")
    title     = article.get("title", "Untitled")
    summary   = article.get("summary", "")
    source    = article.get("source", "")
    date      = article.get("date", "")
    sentiment = article.get("sentiment", "").lower()
    is_video  = article.get("is_video", False)
    age_minutes = article.get("age_minutes")
    freshness = str(article.get("freshness", "")).lower()

    sentiment_color = SENTIMENT_COLORS.get(sentiment, TEXT2)

    card = QWidget()
    card.setStyleSheet(
        f"QWidget {{ background:{SURFACE}; border:1px solid {BORDER}; "
        f"border-left: 3px solid {sentiment_color}; border-radius:8px; }}"
    )
    card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

    layout = QVBoxLayout(card)
    layout.setContentsMargins(10, 8, 10, 8)
    layout.setSpacing(3)

    # ── Meta row (source · date · video badge) ────────────────────────────
    meta_row = QHBoxLayout()
    meta_row.setSpacing(6)

    source_lbl = QLabel(source or "Unknown")
    source_lbl.setStyleSheet(f"color:{TEXT2};font-size:10px;font-weight:600;background:transparent;border:none;")

    if date and date != "N/A":
        # Shorten date: "2026-03-10 14:30" → "Mar 10, 2:30 PM"
        try:
            dt = datetime.strptime(date[:16], "%Y-%m-%d %H:%M")
            date_str = dt.strftime("%b %-d, %-I:%M %p") if os.name != "nt" else dt.strftime("%b %#d, %#I:%M %p")
        except Exception:
            date_str = date[:10]
    else:
        date_str = ""

    age_str = ""
    if isinstance(age_minutes, int) and age_minutes >= 0:
        if age_minutes < 60:
            age_str = f"{age_minutes}m ago"
        elif age_minutes < 1440:
            age_str = f"{age_minutes // 60}h ago"
        else:
            age_str = f"{age_minutes // 1440}d ago"

    date_lbl = QLabel(date_str)
    date_lbl.setStyleSheet(f"color:{TEXT2};font-size:10px;background:transparent;border:none;")

    meta_row.addWidget(source_lbl)
    if date_str:
        dot = QLabel("·")
        dot.setStyleSheet(f"color:{TEXT2};font-size:10px;background:transparent;border:none;")
        meta_row.addWidget(dot)
        meta_row.addWidget(date_lbl)

    if is_video:
        vbadge = QLabel("▶ Video")
        vbadge.setStyleSheet(
            f"color:white;background:{VIDEO_CLR};font-size:9px;font-weight:700;"
            f"border-radius:3px;padding:1px 5px;border:none;"
        )
        meta_row.addWidget(vbadge)

    if sentiment in ("positive", "bullish", "negative", "bearish"):
        sent_lbl = QLabel(sentiment.upper())
        sent_color = sentiment_color
        sent_lbl.setStyleSheet(
            f"color:{sent_color};font-size:9px;font-weight:700;background:transparent;border:none;"
        )
        meta_row.addWidget(sent_lbl)

    if age_str:
        fresh_color = ACCENT if freshness in ("breaking", "fresh") else TEXT2
        fresh_lbl = QLabel(age_str)
        fresh_lbl.setStyleSheet(
            f"color:{fresh_color};font-size:9px;font-weight:700;background:transparent;border:none;"
        )
        meta_row.addWidget(fresh_lbl)

    meta_row.addStretch()
    layout.addLayout(meta_row)

    # ── Title (clickable link if URL available) ───────────────────────────
    title_lbl = QLabel()
    title_lbl.setWordWrap(True)
    title_lbl.setOpenExternalLinks(True)
    if url:
        safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        title_lbl.setText(
            f'<a href="{url}" style="color:{ACCENT};font-size:12px;font-weight:600;'
            f'text-decoration:none;">{safe_title}</a>'
        )
        title_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
    else:
        title_lbl.setText(title)
        title_lbl.setStyleSheet(
            f"color:{TEXT};font-size:12px;font-weight:600;background:transparent;border:none;"
        )
    layout.addWidget(title_lbl)

    # ── Summary snippet ───────────────────────────────────────────────────
    if summary and summary.strip():
        snippet = summary.strip()[:160]
        if len(summary.strip()) > 160:
            snippet += "…"
        summary_lbl = QLabel(snippet)
        summary_lbl.setWordWrap(True)
        summary_lbl.setStyleSheet(
            f"color:{TEXT2};font-size:11px;background:transparent;border:none;"
        )
        layout.addWidget(summary_lbl)

    return card


# ── Helpers ───────────────────────────────────────────────────────────────────
def _nav_btn(icon: str, label: str) -> QPushButton:
    btn = QPushButton(f"{icon}  {label}")
    btn.setCheckable(True)
    btn.setFixedHeight(30)
    btn.setStyleSheet(f"""
        QPushButton {{
            background: transparent; color: {TEXT2}; border: none;
            border-radius: 8px; font-size: 12px; font-weight: 500; padding: 0 8px;
        }}
        QPushButton:hover {{ background: {BORDER}; color: {TEXT}; }}
        QPushButton:checked {{
            background: {SURFACE}; color: {ACCENT};
            font-weight: 700; border: 1px solid {BORDER};
        }}
    """)
    return btn


def _dot(color: str, tip: str, callback) -> QPushButton:
    btn = QPushButton()
    btn.setFixedSize(13, 13)
    btn.setToolTip(tip)
    btn.setStyleSheet(
        f"QPushButton {{ background:{color}; border:none; border-radius:6px; }}"
        f"QPushButton:hover {{ border:1.5px solid rgba(0,0,0,0.2); }}"
    )
    btn.clicked.connect(callback)
    return btn


def _win_btn(symbol: str, tip: str, callback) -> QPushButton:
    btn = QPushButton(symbol)
    btn.setFixedSize(30, 24)
    btn.setToolTip(tip)
    btn.setStyleSheet(
        f"QPushButton {{ background:transparent; border:1px solid {BORDER}; border-radius:7px; "
        f"color:{TEXT2}; font-size:12px; font-weight:700; }}"
        f"QPushButton:hover {{ background:{BG}; color:{TEXT}; border-color:{ACCENT}; }}"
    )
    btn.clicked.connect(callback)
    return btn


def _session_tab(label: str, active: bool, on_click, on_close) -> QWidget:
    w = QWidget()
    w.setFixedHeight(28)
    row = QHBoxLayout(w)
    row.setContentsMargins(8, 0, 4, 0)
    row.setSpacing(4)
    lbl = QPushButton(label)
    lbl.setFlat(True)
    lbl.setStyleSheet(
        f"QPushButton {{ background:transparent; border:none; padding:0; "
        f"color:{ACCENT if active else TEXT}; font-size:12px; "
        f"font-weight:{'700' if active else '400'}; }}"
    )
    lbl.clicked.connect(on_click)
    x = QPushButton("×")
    x.setFixedSize(16, 16)
    x.setStyleSheet(
        f"QPushButton {{ background:transparent; border:none; border-radius:8px; "
        f"color:{TEXT2}; font-size:13px; padding:0; }}"
        f"QPushButton:hover {{ background:{BORDER}; color:{DANGER}; }}"
    )
    x.clicked.connect(on_close)
    row.addWidget(lbl, 1)
    row.addWidget(x)
    bg = SURFACE if active else "transparent"
    bd = f"1px solid {ACCENT}" if active else f"1px solid transparent"
    w.setStyleSheet(f"QWidget {{ background:{bg}; border:{bd}; border-radius:8px; }}")
    return w


# ── Main window ───────────────────────────────────────────────────────────────
class TradeWatchOverlay(QMainWindow):
    refresh_requested = pyqtSignal()
    session_refresh_requested = pyqtSignal(str)
    chat_requested    = pyqtSignal(str)

    def __init__(self, interval_seconds: int = 15):
        super().__init__()
        self._interval   = interval_seconds
        self._history: list[HistoryEntry] = []
        self._active_idx = -1
        self._opacity    = 1.0
        self._current_news: list[dict] = []
        self._agent_positions: dict = {}
        self._price_ticker = ""
        self._analyzed_price_info = ""
        self._live_price_info = ""
        self._last_screenshot_b64 = ""
        self._current_pattern_regions: list[dict] = []
        self._image_windows: list[QDialog] = []
        self._report_images: dict[str, tuple[str, QPixmap]] = {}

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(400, 300)
        self.resize(480, 760)

        scr = QApplication.primaryScreen().geometry()
        self.move(scr.width() - 500, 60)

        self._build_ui()
        self._install_filter()
        self._load_history()

        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick_clock)
        self._clock.start(1000)

    # ─────────────────────────────────────────────────────────────────────────
    # Build UI
    # ─────────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        root.setStyleSheet(
            f"QWidget#root {{ background:{BG}; border-radius:16px; border:1px solid {BORDER}; }}"
        )
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._mk_header())
        outer.addWidget(self._mk_navbar())

        # Stack: [0] Analysis [1] Chat [2] News [3] Agents [4] History [5] Settings [6] Chart
        self._stack = QStackedWidget()
        self._stack.setStyleSheet(f"background:{SURFACE};")
        self._stack.addWidget(self._mk_analysis_view())
        self._stack.addWidget(self._mk_chat_view())
        self._stack.addWidget(self._mk_news_view())
        self._stack.addWidget(self._mk_agents_view())
        self._stack.addWidget(self._mk_history_view())
        self._stack.addWidget(self._mk_settings_view())
        self._chart_widget = ChartWidget()
        self._stack.addWidget(self._chart_widget)
        outer.addWidget(self._stack, 1)

        outer.addWidget(self._mk_footer())

    # ── Header ────────────────────────────────────────────────────────────────
    def _mk_header(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(HEADER_H)
        w.setStyleSheet(
            f"QWidget {{ background:{SURFACE}; border-top-left-radius:16px; "
            f"border-top-right-radius:16px; border-bottom:1px solid {BORDER}; }}"
        )
        hl = QHBoxLayout(w)
        hl.setContentsMargins(14, 0, 14, 0)
        hl.setSpacing(10)

        info = QVBoxLayout()
        info.setSpacing(0)
        self._ticker_lbl = QLabel("TradeWatch")
        self._ticker_lbl.setStyleSheet(
            f"font-size:17px;font-weight:700;color:{TEXT};"
            f"letter-spacing:-0.3px;background:transparent;border:none;"
        )
        self._price_lbl = QLabel("Load a ticker in Chart, then click Analyze")
        self._price_lbl.setStyleSheet(
            f"font-size:11px;color:{TEXT2};background:transparent;border:none;"
        )
        info.addWidget(self._ticker_lbl)
        info.addWidget(self._price_lbl)
        hl.addLayout(info)

        self._header_ticker_input = QLineEdit()
        self._header_ticker_input.setPlaceholderText("Ticker")
        self._header_ticker_input.setFixedWidth(88)
        self._header_ticker_input.setFixedHeight(30)
        self._header_ticker_input.setStyleSheet(f"""
            QLineEdit {{
                background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px;
                font-size: 12px; color: {TEXT}; padding: 0 8px; font-family: {FONT_STACK};
            }}
            QLineEdit:focus {{ border-color: {ACCENT}; background: {ACCENTBG}; }}
        """)
        self._header_ticker_input.returnPressed.connect(self._on_header_analyze)
        hl.addWidget(self._header_ticker_input)

        quick_analyze_btn = QPushButton("Analyze")
        quick_analyze_btn.setFixedHeight(30)
        quick_analyze_btn.setFixedWidth(72)
        quick_analyze_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT}; color: white; border: none; border-radius: 8px;
                font-size: 11px; font-weight: 700;
            }}
            QPushButton:hover {{ background: #0062CC; }}
        """)
        quick_analyze_btn.clicked.connect(self._on_header_analyze)
        hl.addWidget(quick_analyze_btn)

        hl.addStretch()

        win_controls = QHBoxLayout()
        win_controls.setSpacing(6)
        win_controls.addWidget(_win_btn("−", "Minimize", self.showMinimized))
        win_controls.addWidget(_win_btn("□", "Maximize / Restore", self._toggle_maximize))
        win_controls.addWidget(_win_btn("×", "Close", self.close))
        hl.addLayout(win_controls)

        return w

    def _on_header_analyze(self):
        ticker = self._header_ticker_input.text().strip().upper() if hasattr(self, "_header_ticker_input") else ""
        if not ticker:
            self.set_status("Enter a ticker first (e.g., AAPL).")
            return

        self._header_ticker_input.setText(ticker)
        if hasattr(self, "_chart_widget") and self._chart_widget:
            self._chart_widget.load_ticker(ticker)
        self._switch_nav(0)
        self.refresh_requested.emit()

    # ── Navbar ────────────────────────────────────────────────────────────────
    def _mk_navbar(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(NAVBAR_H)
        w.setStyleSheet(f"background:{BG}; border-bottom:1px solid {BORDER};")
        hl = QHBoxLayout(w)
        hl.setContentsMargins(6, 7, 6, 7)
        hl.setSpacing(2)

        self._nav_analysis = _nav_btn("📊", "Analysis")
        self._nav_chat     = _nav_btn("💬", "Chat")
        self._nav_news     = _nav_btn("📰", "News")
        self._nav_agents   = _nav_btn("🧠", "Agents")
        self._nav_history  = _nav_btn("🗂", "History")
        self._nav_settings = _nav_btn("⚙", "Settings")
        self._nav_chart    = _nav_btn("📈", "Chart")

        self._nav_analysis.setChecked(True)
        self._nav_analysis.clicked.connect(lambda: self._switch_nav(0))
        self._nav_chat.clicked.connect(lambda:     self._switch_nav(1))
        self._nav_news.clicked.connect(lambda:     self._switch_nav(2))
        self._nav_agents.clicked.connect(lambda:   self._switch_nav(3))
        self._nav_history.clicked.connect(lambda:  self._switch_nav(4))
        self._nav_settings.clicked.connect(lambda: self._switch_nav(5))
        self._nav_chart.clicked.connect(lambda:    self._switch_nav(6))

        hl.addWidget(self._nav_analysis)
        hl.addWidget(self._nav_chat)
        hl.addWidget(self._nav_news)
        hl.addWidget(self._nav_agents)
        hl.addWidget(self._nav_history)
        hl.addWidget(self._nav_settings)
        hl.addWidget(self._nav_chart)
        hl.addStretch()

        self._clock_lbl = QLabel(self._fmt_time())
        self._clock_lbl.setStyleSheet(
            f"color:{TEXT2};font-size:11px;background:transparent;border:none;"
        )
        hl.addWidget(self._clock_lbl)
        return w

    # ── Analysis view (stack index 0) ─────────────────────────────────────────
    def _mk_analysis_view(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(f"background:{SURFACE};")
        vlay = QVBoxLayout(w)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)

        tab_bar = QWidget()
        tab_bar.setFixedHeight(40)
        tab_bar.setStyleSheet(f"background:{BG}; border-bottom:1px solid {BORDER};")
        tb_hl = QHBoxLayout(tab_bar)
        tb_hl.setContentsMargins(8, 4, 8, 4)
        tb_hl.setSpacing(0)

        self._tab_scroll = QScrollArea()
        self._tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tab_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tab_scroll.setWidgetResizable(True)
        self._tab_scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        self._tab_scroll.setFixedHeight(32)

        self._tab_inner = QWidget()
        self._tab_inner.setStyleSheet("background:transparent;")
        self._tab_lay = QHBoxLayout(self._tab_inner)
        self._tab_lay.setContentsMargins(0, 0, 0, 0)
        self._tab_lay.setSpacing(4)
        self._tab_lay.addStretch()
        self._tab_scroll.setWidget(self._tab_inner)
        tb_hl.addWidget(self._tab_scroll)

        self._no_tabs_lbl = QLabel("No analyses yet — click ▶ Analyze Now")
        self._no_tabs_lbl.setStyleSheet(f"color:{TEXT2};font-size:11px;background:transparent;")
        self._no_tabs_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tb_hl.addWidget(self._no_tabs_lbl)

        self._analyze_btn = QPushButton("▶ Analyze Now")
        self._analyze_btn.setFixedHeight(28)
        self._analyze_btn.setFixedWidth(114)
        self._analyze_btn.setStyleSheet(f"""
            QPushButton {{ background:{ACCENT}; color:white; border:none; border-radius:8px; font-size:11px; font-weight:700; padding:0 12px; }}
            QPushButton:hover {{ background:#0062CC; color:white; }}
            QPushButton:disabled {{ background:{BORDER}; color:{TEXT2}; }}
        """)
        self._analyze_btn.clicked.connect(self._on_analyze)
        tb_hl.addSpacing(8)
        tb_hl.addWidget(self._analyze_btn)

        self._report = ReportView()
        self._report.image_requested.connect(self._open_report_image)
        self._set_report_content(
            "# Welcome to TradeWatch AI\n\n"
            "Open the **Chart** tab, enter a ticker, and click **Load**. Then click **▶ Analyze Now**.\n\n"
            "---\n\n"
            "**Each analysis gives you:**\n"
            "- Detected chart patterns with exact price levels\n"
            "- Buy and sell zones with stop loss and R/R targets\n"
            "- Key support & resistance table\n"
            "- News catalyst analysis\n"
            "- Full trading bias summary\n\n"
            "Switch to **📰 News** to see live news cards with links and sentiment.\n"
            "Switch to **💬 Chat** to ask follow-up questions about the chart.\n"
        )

        self._visuals_wrap = QWidget()
        self._visuals_wrap.setStyleSheet(f"background:{BG}; border-bottom:1px solid {BORDER};")
        vv = QVBoxLayout(self._visuals_wrap)
        vv.setContentsMargins(0, 0, 0, 0)
        vv.setSpacing(0)

        visuals_head = QWidget()
        visuals_head.setStyleSheet(f"background:{BG};")
        vh = QHBoxLayout(visuals_head)
        vh.setContentsMargins(14, 10, 14, 6)
        self._visuals_title = QLabel("Pattern snapshots")
        self._visuals_title.setStyleSheet(
            f"font-size:12px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        self._visuals_hint = QLabel("Numbered labels match the Pattern Map section below")
        self._visuals_hint.setStyleSheet(
            f"font-size:11px;color:{TEXT2};background:transparent;border:none;"
        )
        vh.addWidget(self._visuals_title)
        vh.addStretch()
        vh.addWidget(self._visuals_hint)
        vv.addWidget(visuals_head)

        self._visuals_scroll = QScrollArea()
        self._visuals_scroll.setWidgetResizable(True)
        self._visuals_scroll.setFixedHeight(460)
        self._visuals_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._visuals_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._visuals_scroll.setStyleSheet("QScrollArea { border:none; background:transparent; }")

        self._visuals_inner = QWidget()
        self._visuals_inner.setStyleSheet("background:transparent;")
        self._visuals_lay = QVBoxLayout(self._visuals_inner)
        self._visuals_lay.setContentsMargins(14, 0, 14, 14)
        self._visuals_lay.setSpacing(14)
        self._visuals_lay.addStretch()
        self._visuals_scroll.setWidget(self._visuals_inner)
        vv.addWidget(self._visuals_scroll)
        self._visuals_wrap.hide()

        vlay.addWidget(tab_bar)
        vlay.addWidget(self._visuals_wrap)
        vlay.addWidget(self._report, 1)
        return w

    # ── Chat view (stack index 1) ─────────────────────────────────────────────
    def _mk_chat_view(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(f"background:{SURFACE};")
        vlay = QVBoxLayout(w)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)

        title_bar = QWidget()
        title_bar.setFixedHeight(44)
        title_bar.setStyleSheet(f"background:{SURFACE}; border-bottom:1px solid {BORDER};")
        tb = QHBoxLayout(title_bar)
        tb.setContentsMargins(16, 0, 16, 0)
        self._chat_title = QLabel("Chat — no analysis yet")
        self._chat_title.setStyleSheet(
            f"font-size:13px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        clear_chat_btn = QPushButton("Clear")
        clear_chat_btn.setStyleSheet(
            f"QPushButton {{ background:transparent; border:none; color:{TEXT2}; font-size:12px; }}"
            f"QPushButton:hover {{ color:{DANGER}; }}"
        )
        clear_chat_btn.clicked.connect(self.clear_chat)
        tb.addWidget(self._chat_title)
        tb.addStretch()
        tb.addWidget(clear_chat_btn)
        vlay.addWidget(title_bar)

        self._chat_scroll = QScrollArea()
        self._chat_scroll.setWidgetResizable(True)
        self._chat_scroll.setStyleSheet("QScrollArea { border:none; background:transparent; }")
        self._chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._chat_msgs = QWidget()
        self._chat_msgs.setStyleSheet(f"background:{BG};")
        self._chat_msgs_lay = QVBoxLayout(self._chat_msgs)
        self._chat_msgs_lay.setContentsMargins(10, 10, 10, 10)
        self._chat_msgs_lay.setSpacing(8)
        self._chat_msgs_lay.addStretch()

        self._chat_scroll.setWidget(self._chat_msgs)
        vlay.addWidget(self._chat_scroll, 1)

        self._typing_lbl = QLabel("Claude is thinking…")
        self._typing_lbl.setStyleSheet(
            f"color:{TEXT2}; font-size:11px; padding:4px 16px; "
            f"background:{SURFACE}; border-top:1px solid {BORDER};"
        )
        self._typing_lbl.hide()
        vlay.addWidget(self._typing_lbl)

        input_area = QWidget()
        input_area.setStyleSheet(f"background:{SURFACE}; border-top:1px solid {BORDER};")
        input_lay = QHBoxLayout(input_area)
        input_lay.setContentsMargins(10, 8, 10, 8)
        input_lay.setSpacing(8)

        self._chat_input = ChatInput()
        self._chat_input.submitted.connect(self._on_chat_submit)

        send_btn = QPushButton("▶")
        send_btn.setFixedSize(38, 38)
        send_btn.setStyleSheet(f"""
            QPushButton {{ background:{ACCENT}; color:white; border:none; border-radius:10px; font-size:14px; font-weight:700; }}
            QPushButton:hover {{ background:#0062CC; }}
        """)
        send_btn.clicked.connect(self._on_chat_send_btn)

        input_lay.addWidget(self._chat_input, 1)
        input_lay.addWidget(send_btn)
        vlay.addWidget(input_area)

        return w

    # ── News view (stack index 2) ─────────────────────────────────────────────
    def _mk_news_view(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(f"background:{SURFACE};")
        vlay = QVBoxLayout(w)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)

        title_bar = QWidget()
        title_bar.setFixedHeight(44)
        title_bar.setStyleSheet(f"background:{SURFACE}; border-bottom:1px solid {BORDER};")
        tb = QHBoxLayout(title_bar)
        tb.setContentsMargins(16, 0, 16, 0)
        self._news_title = QLabel("News — run an analysis first")
        self._news_title.setStyleSheet(
            f"font-size:13px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )

        # Legend
        legend = QHBoxLayout()
        legend.setSpacing(8)
        for label, color in (("● Bullish", SUCCESS), ("● Bearish", DANGER), ("▶ Video", VIDEO_CLR)):
            leg = QLabel(label)
            leg.setStyleSheet(f"color:{color};font-size:10px;font-weight:600;background:transparent;border:none;")
            legend.addWidget(leg)

        tb.addWidget(self._news_title)
        tb.addStretch()
        tb.addLayout(legend)
        vlay.addWidget(title_bar)

        self._news_scroll = QScrollArea()
        self._news_scroll.setWidgetResizable(True)
        self._news_scroll.setStyleSheet("QScrollArea { border:none; background:transparent; }")
        self._news_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._news_list = QWidget()
        self._news_list.setStyleSheet(f"background:{BG};")
        self._news_list_lay = QVBoxLayout(self._news_list)
        self._news_list_lay.setContentsMargins(10, 10, 10, 10)
        self._news_list_lay.setSpacing(6)

        self._no_news_lbl = QLabel("No news yet.\nRun an analysis to fetch news.")
        self._no_news_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._no_news_lbl.setStyleSheet(
            f"color:{TEXT2};font-size:13px;background:transparent;border:none;"
        )
        self._news_list_lay.addWidget(self._no_news_lbl)
        self._news_list_lay.addStretch()

        self._news_scroll.setWidget(self._news_list)
        vlay.addWidget(self._news_scroll, 1)
        return w

    # ── Agents view (stack index 3) ───────────────────────────────────────────
    def _mk_agents_view(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(f"background:{SURFACE};")
        vlay = QVBoxLayout(w)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)

        title_bar = QWidget()
        title_bar.setFixedHeight(48)
        title_bar.setStyleSheet(f"background:{BG}; border-bottom:1px solid {BORDER};")
        tb = QHBoxLayout(title_bar)
        tb.setContentsMargins(16, 0, 16, 0)
        self._agents_title = QLabel("Agents — run an analysis first")
        self._agents_title.setStyleSheet(
            f"font-size:14px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        self._agents_subtitle = QLabel("MiroFish-inspired swarm sentiment")
        self._agents_subtitle.setStyleSheet(
            f"font-size:11px;color:{TEXT2};background:transparent;border:none;"
        )
        tb.addWidget(self._agents_title)
        tb.addStretch()
        tb.addWidget(self._agents_subtitle)
        vlay.addWidget(title_bar)

        self._agents_scroll = QScrollArea()
        self._agents_scroll.setWidgetResizable(True)
        self._agents_scroll.setStyleSheet("QScrollArea { border:none; background:transparent; }")
        self._agents_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._agents_list = QWidget()
        self._agents_list.setStyleSheet(f"background:{BG};")
        self._agents_list_lay = QVBoxLayout(self._agents_list)
        self._agents_list_lay.setContentsMargins(12, 12, 12, 12)
        self._agents_list_lay.setSpacing(8)

        self._no_agents_lbl = QLabel("No agent positions yet.\nRun an analysis to generate bullish/bearish votes.")
        self._no_agents_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._no_agents_lbl.setStyleSheet(
            f"font-size:12px;color:{TEXT2};padding:24px;background:transparent;border:none;"
        )
        self._agents_list_lay.addWidget(self._no_agents_lbl)
        self._agents_list_lay.addStretch()

        self._agents_scroll.setWidget(self._agents_list)
        vlay.addWidget(self._agents_scroll, 1)
        return w

    # ── History view (stack index 3) ──────────────────────────────────────────
    def _mk_history_view(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(f"background:{SURFACE};")
        vlay = QVBoxLayout(w)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)

        title_bar = QWidget()
        title_bar.setFixedHeight(44)
        title_bar.setStyleSheet(f"background:{SURFACE}; border-bottom:1px solid {BORDER};")
        tb = QHBoxLayout(title_bar)
        tb.setContentsMargins(16, 0, 16, 0)
        lbl = QLabel("Past Analyses")
        lbl.setStyleSheet(
            f"font-size:14px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        clear_btn = QPushButton("Clear All")
        clear_btn.setStyleSheet(
            f"QPushButton {{ background:transparent; border:none; color:{DANGER}; font-size:12px; }}"
            f"QPushButton:hover {{ background:#FFF0EE; border-radius:6px; }}"
        )
        clear_btn.clicked.connect(self._clear_history)
        tb.addWidget(lbl); tb.addStretch(); tb.addWidget(clear_btn)
        vlay.addWidget(title_bar)

        self._hist_scroll = QScrollArea()
        self._hist_scroll.setWidgetResizable(True)
        self._hist_scroll.setStyleSheet("QScrollArea { border:none; background:transparent; }")
        self._hist_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._hist_list = QWidget()
        self._hist_list.setStyleSheet(f"background:{BG};")
        self._hist_list_lay = QVBoxLayout(self._hist_list)
        self._hist_list_lay.setContentsMargins(12, 12, 12, 12)
        self._hist_list_lay.setSpacing(6)

        self._no_hist_lbl = QLabel("No saved analyses yet.\nRun your first analysis to get started.")
        self._no_hist_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._no_hist_lbl.setStyleSheet(
            f"color:{TEXT2};font-size:13px;background:transparent;border:none;"
        )
        self._hist_list_lay.addWidget(self._no_hist_lbl)
        self._hist_list_lay.addStretch()

        self._hist_scroll.setWidget(self._hist_list)
        vlay.addWidget(self._hist_scroll, 1)
        return w

    # ── Settings view (stack index 4) ─────────────────────────────────────────
    def _mk_settings_view(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet(f"background:{SURFACE};")
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        title_bar = QWidget()
        title_bar.setFixedHeight(44)
        title_bar.setStyleSheet(f"background:{SURFACE}; border-bottom:1px solid {BORDER};")
        tb = QHBoxLayout(title_bar)
        tb.setContentsMargins(16, 0, 16, 0)
        lbl = QLabel("Settings")
        lbl.setStyleSheet(
            f"font-size:14px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        tb.addWidget(lbl)
        outer.addWidget(title_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border:none; }")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setStyleSheet(f"background:{SURFACE};")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(20)

        lay.addWidget(self._s_label("Window Opacity"))
        op_row = QHBoxLayout()
        self._op_slider = QSlider(Qt.Orientation.Horizontal)
        self._op_slider.setRange(30, 100)
        self._op_slider.setValue(100)
        self._op_slider.setStyleSheet(f"""
            QSlider::groove:horizontal {{ height:4px; background:{BORDER}; border-radius:2px; }}
            QSlider::handle:horizontal {{ background:{ACCENT}; border:none; width:16px; height:16px; margin:-6px 0; border-radius:8px; }}
            QSlider::sub-page:horizontal {{ background:{ACCENT}; border-radius:2px; }}
        """)
        self._op_val = QLabel("100%")
        self._op_val.setFixedWidth(38)
        self._op_val.setStyleSheet(f"color:{TEXT2};font-size:12px;background:transparent;border:none;")
        self._op_slider.valueChanged.connect(lambda v: (
            self._op_val.setText(f"{v}%"),
            self.setWindowOpacity(v / 100.0),
        ))
        op_row.addWidget(self._op_slider, 1)
        op_row.addWidget(self._op_val)
        lay.addLayout(op_row)

        lay.addWidget(self._s_div())
        lay.addWidget(self._s_label("Data Sources"))
        sources = QLabel(
            "• <b>AI Model</b> — report synthesis and chat assistance<br>"
            "• <b>yfinance</b> — real-time price, volume, technicals<br>"
            "• <b>Polygon.io</b> — news + sentiment (POLYGON_API_KEY in .env)<br>"
            "• <b>NewsAPI</b> — broader news coverage (NEWS_API_KEY in .env)<br>"
            "• <b>Scratchpad</b> — analysis logs saved to scratchpad/ folder"
        )
        sources.setWordWrap(True)
        sources.setTextFormat(Qt.TextFormat.RichText)
        sources.setStyleSheet(
            f"color:{TEXT};font-size:12px;line-height:1.6;background:transparent;border:none;"
        )
        lay.addWidget(sources)

        lay.addWidget(self._s_div())
        lay.addWidget(self._s_label("Tips"))
        tips = QLabel(
            "• Switch to <b>📰 News</b> to see clickable news cards after each analysis<br>"
            "• Open <b>🧠 Agents</b> to compare multi-agent bullish vs bearish positioning<br>"
            "• Green left border = bullish sentiment, red = bearish<br>"
            "• Orange <b>▶ Video</b> badge = YouTube or video link<br>"
            "• Click any news title to open the article in your browser<br>"
            "• Switch to <b>💬 Chat</b> to ask follow-up questions about the chart<br>"
            "• Use the **📈 Chart** tab for live candles and technical signals<br>"
            "• Analysis logs saved daily to scratchpad/ for debugging"
        )
        tips.setWordWrap(True)
        tips.setTextFormat(Qt.TextFormat.RichText)
        tips.setStyleSheet(
            f"color:{TEXT};font-size:12px;line-height:1.7;background:transparent;border:none;"
        )
        lay.addWidget(tips)

        lay.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        return w

    @staticmethod
    def _s_label(t: str) -> QLabel:
        l = QLabel(t)
        l.setStyleSheet(f"font-size:13px;font-weight:700;color:{TEXT};background:transparent;border:none;")
        return l

    @staticmethod
    def _s_div() -> QFrame:
        f = QFrame()
        f.setFrameShape(QFrame.Shape.HLine)
        f.setStyleSheet(f"color:{BORDER}; max-height:1px;")
        return f

    # ── Footer ────────────────────────────────────────────────────────────────
    def _mk_footer(self) -> QWidget:
        w = QWidget()
        w.setObjectName("footer")
        w.setFixedHeight(34)
        w.setStyleSheet(
            f"QWidget#footer {{ background:{BG}; border-top:1px solid {BORDER}; "
            f"border-bottom-left-radius:16px; border-bottom-right-radius:16px; }}"
        )
        hl = QHBoxLayout(w)
        hl.setContentsMargins(14, 0, 14, 0)
        self._status_lbl = QLabel("Ready — click Analyze Now to start")
        self._status_lbl.setStyleSheet(
            f"color:{TEXT2};font-size:11px;background:transparent;border:none;"
        )
        hl.addWidget(self._status_lbl, 1)
        return w

    # ─────────────────────────────────────────────────────────────────────────
    # Resize filter
    # ─────────────────────────────────────────────────────────────────────────

    def _install_filter(self):
        f = _WindowFilter(self)
        cw = self.centralWidget()
        cw.setMouseTracking(True)
        cw.installEventFilter(f)
        for child in cw.findChildren(QWidget):
            child.setMouseTracking(True)
            child.installEventFilter(f)

    # ─────────────────────────────────────────────────────────────────────────
    # Navbar
    # ─────────────────────────────────────────────────────────────────────────

    def _switch_nav(self, idx: int):
        self._nav_analysis.setChecked(idx == 0)
        self._nav_chat.setChecked(idx == 1)
        self._nav_news.setChecked(idx == 2)
        self._nav_agents.setChecked(idx == 3)
        self._nav_history.setChecked(idx == 4)
        self._nav_settings.setChecked(idx == 5)
        self._nav_chart.setChecked(idx == 6)
        self._stack.setCurrentIndex(idx)
        if idx == 4:
            self._rebuild_history_list()

    # ─────────────────────────────────────────────────────────────────────────
    # Clock
    # ─────────────────────────────────────────────────────────────────────────

    def _fmt_time(self) -> str:
        return format_market_clock()

    def _tick_clock(self):
        self._clock_lbl.setText(self._fmt_time())

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    # ─────────────────────────────────────────────────────────────────────────
    # Analyze button
    # ─────────────────────────────────────────────────────────────────────────

    def _on_analyze(self):
        self._switch_nav(0)
        self.refresh_requested.emit()

    def _pil_from_b64(self, b64: str) -> Optional[Image.Image]:
        try:
            data = base64.b64decode(b64)
            return Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:
            return None

    @staticmethod
    def _outline_points(region: dict, width: int, height: int) -> list[tuple[int, int]]:
        points: list[tuple[int, int]] = []
        for pt in region.get("outline", []) or []:
            if not isinstance(pt, dict):
                continue
            try:
                px = int(width * (float(pt.get("x", 0)) / 1000.0))
                py = int(height * (float(pt.get("y", 0)) / 1000.0))
                points.append((max(0, min(width - 1, px)), max(0, min(height - 1, py))))
            except Exception:
                continue
        return points

    @staticmethod
    def _region_bounds(region: dict, width: int, height: int) -> tuple[int, int, int, int]:
        points = TradeWatchOverlay._outline_points(region, width, height)
        if points:
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            left = max(0, min(xs))
            top = max(0, min(ys))
            right = min(width, max(xs))
            bottom = min(height, max(ys))
            if right - left >= 20 and bottom - top >= 20:
                return left, top, right, bottom
        return TradeWatchOverlay._pattern_box(region, width, height)

    @staticmethod
    def _pattern_box(region: dict, width: int, height: int) -> tuple[int, int, int, int]:
        x = int(width * (float(region.get("x", 0)) / 1000.0))
        y = int(height * (float(region.get("y", 0)) / 1000.0))
        w = max(int(width * (float(region.get("width", 250)) / 1000.0)), 40)
        h = max(int(height * (float(region.get("height", 180)) / 1000.0)), 40)
        x = max(0, min(width - 1, x))
        y = max(0, min(height - 1, y))
        right = max(x + 20, min(width, x + w))
        bottom = max(y + 20, min(height, y + h))
        return x, y, right, bottom

    @staticmethod
    def _pil_to_pixmap(image: Image.Image) -> QPixmap:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        qimg = QImage.fromData(buf.getvalue(), "PNG")
        return QPixmap.fromImage(qimg)

    def _open_pixmap_window(self, title: str, pixmap: QPixmap):
        dlg = QDialog(self, Qt.WindowType.Window)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dlg.setWindowTitle(title)
        dlg.resize(1100, 760)
        dlg.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint, True)
        dlg.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, True)

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(8, 8, 8, 8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border:none; background:transparent; }")

        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img_lbl.setStyleSheet(f"background:{BG}; border:1px solid {BORDER}; border-radius:12px;")
        img_lbl.setPixmap(pixmap)
        scroll.setWidget(img_lbl)
        lay.addWidget(scroll, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)

        dlg.destroyed.connect(lambda *_: self._image_windows.remove(dlg) if dlg in self._image_windows else None)
        self._image_windows.append(dlg)
        dlg.show()

    @staticmethod
    def _pixmap_data_uri(pixmap: QPixmap) -> str:
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        pixmap.save(buffer, "PNG")
        return f"data:image/png;base64,{bytes(data.toBase64()).decode('ascii')}"

    @staticmethod
    def _html_escape(text: str) -> str:
        return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def _open_report_image(self, key: str):
        item = self._report_images.get(key)
        if not item:
            return
        title, pixmap = item
        self._open_pixmap_window(title, pixmap)

    def _set_report_content(self, markdown: str, screenshot_b64: str = "", pattern_regions: list[dict] | None = None):
        self._report_images = {}
        visuals_html = self._build_report_visuals_html(screenshot_b64, pattern_regions or [])
        body = visuals_html + self._report._render_body(markdown)
        self._report.set_html(self._report._wrap_html(body))

    def _build_report_visuals_html(self, screenshot_b64: str, pattern_regions: list[dict]) -> str:
        if not screenshot_b64:
            return ""

        image = self._pil_from_b64(screenshot_b64)
        if image is None:
            return ""

        sections: list[tuple[str, str, str, QPixmap]] = []
        if pattern_regions:
            overview_pixmap = self._pil_to_pixmap(self._build_overview_image(image, pattern_regions))
            sections.append((
                "overview",
                "Overview",
                "Numbered labels on the chart match the Pattern Map section below.",
                overview_pixmap,
            ))
            for i, region in enumerate(pattern_regions, start=1):
                sections.append((
                    f"pattern-{i}",
                    region.get("title", f"Pattern {i}"),
                    region.get("description", ""),
                    self._pil_to_pixmap(self._build_zoom_image(image, region, i)),
                ))
        else:
            sections.append((
                "snapshot",
                "Chart snapshot",
                "Original ThinkorSwim capture for this analysis.",
                self._pil_to_pixmap(image),
            ))

        blocks: list[str] = [
            f'<h2 style="color:{TEXT};font-size:20px;font-weight:700;letter-spacing:-0.2px;margin:8px 0 10px;padding-top:0;border-top:none;">Chart visuals</h2>',
            f'<p style="margin:4px 0 14px 0;color:{TEXT2};">Click any image to expand it. Labels match the numbered report sections below.</p>',
        ]

        for key, title, caption, pixmap in sections:
            self._report_images[key] = (title, pixmap)
            uri = self._pixmap_data_uri(pixmap)
            safe_title = self._html_escape(title)
            safe_caption = self._html_escape(caption)
            blocks.append(
                f'<div style="margin:0 0 18px 0;">'
                f'<div style="font-size:14px;font-weight:700;color:{TEXT};margin:0 0 8px 0;">{safe_title}</div>'
                f'<a href="twimg:{key}" style="text-decoration:none;">'
                f'<img src="{uri}" style="display:block;width:100%;max-width:860px;border-radius:12px;border:1px solid {BORDER};margin:0 auto 10px auto;" />'
                f'</a>'
                f'<p style="margin:0 0 2px 0;color:{TEXT2};">{safe_caption}</p>'
                f'</div>'
            )

        blocks.append(f'<hr style="border:none;border-top:1px solid {BORDER};margin:18px 0 22px 0;">')
        return "".join(blocks)

    @staticmethod
    def _label_font() -> ImageFont.ImageFont:
        try:
            return ImageFont.truetype("arial.ttf", 18)
        except Exception:
            return ImageFont.load_default()

    def _build_overview_image(self, source: Image.Image, regions: list[dict]) -> Image.Image:
        image = source.copy()
        draw = ImageDraw.Draw(image)
        font = self._label_font()

        for i, region in enumerate(regions, start=1):
            left, top, right, bottom = self._region_bounds(region, image.width, image.height)
            outline_points = self._outline_points(region, image.width, image.height)
            label = f"{i}. {region.get('label', 'Pattern')}"
            draw.rounded_rectangle((left, top, right, bottom), radius=14, outline=ACCENT, width=3)
            if len(outline_points) >= 2:
                draw.line(outline_points, fill=ACCENT, width=5, joint="curve")
                for pt in outline_points:
                    draw.ellipse((pt[0] - 4, pt[1] - 4, pt[0] + 4, pt[1] + 4), fill=ACCENT)

            anchor_x = left + 6
            anchor_y = max(4, top - 2)

            text_box = draw.textbbox((0, 0), label, font=font)
            text_w = text_box[2] - text_box[0]
            text_h = text_box[3] - text_box[1]
            tag_bottom = min(image.height - 4, anchor_y + text_h + 18)
            tag_right = min(image.width - 4, anchor_x + text_w + 22)
            draw.rounded_rectangle((anchor_x, anchor_y, tag_right, tag_bottom), radius=10, fill=ACCENT)
            draw.text((anchor_x + 10, anchor_y + 4), label, fill="white", font=font)
        return image

    def _build_zoom_image(self, source: Image.Image, region: dict, index: int) -> Image.Image:
        left, top, right, bottom = self._region_bounds(region, source.width, source.height)
        pad_x = max(20, (right - left) // 6)
        pad_y = max(20, (bottom - top) // 6)
        crop_left = max(0, left - pad_x)
        crop_top = max(0, top - pad_y)
        crop_right = min(source.width, right + pad_x)
        crop_bottom = min(source.height, bottom + pad_y)
        crop = source.crop((crop_left, crop_top, crop_right, crop_bottom))

        draw = ImageDraw.Draw(crop)
        font = self._label_font()
        outline_points = self._outline_points(region, source.width, source.height)
        localized_points = [
            (pt[0] - crop_left, pt[1] - crop_top)
            for pt in outline_points
            if crop_left <= pt[0] <= crop_right and crop_top <= pt[1] <= crop_bottom
        ]
        draw.rounded_rectangle((4, 4, crop.width - 4, crop.height - 4), radius=16, outline=ACCENT, width=3)
        if len(localized_points) >= 2:
            draw.line(localized_points, fill=ACCENT, width=5, joint="curve")
            for pt in localized_points:
                draw.ellipse((pt[0] - 4, pt[1] - 4, pt[0] + 4, pt[1] + 4), fill=ACCENT)
        label = f"{index}. {region.get('label', 'Pattern')}"
        text_box = draw.textbbox((0, 0), label, font=font)
        text_w = text_box[2] - text_box[0]
        text_h = text_box[3] - text_box[1]
        draw.rounded_rectangle((10, 10, min(crop.width - 10, text_w + 28), min(crop.height - 10, text_h + 24)), radius=10, fill=ACCENT)
        draw.text((18, 14), label, fill="white", font=font)
        return crop

    def _make_visual_card(self, title: str, subtitle: str, pixmap: QPixmap) -> QWidget:
        card = QWidget()
        card.setStyleSheet(
            f"QWidget {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:14px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img_lbl.setStyleSheet(f"background:{BG}; border:1px solid {BORDER}; border-radius:10px;")
        img_lbl.setPixmap(
            pixmap.scaled(760, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        )
        img_lbl.setMinimumHeight(240)

        title_lbl = QLabel(title)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet(
            f"font-size:13px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        subtitle_lbl = QLabel(subtitle)
        subtitle_lbl.setWordWrap(True)
        subtitle_lbl.setStyleSheet(
            f"font-size:12px;color:{TEXT2};background:transparent;border:none;line-height:1.55;"
        )

        lay.addWidget(img_lbl)
        lay.addWidget(title_lbl)
        lay.addWidget(subtitle_lbl)
        lay.addStretch()
        return card

    def set_analysis_visuals(self, screenshot_b64: str, pattern_regions: list[dict] | None = None):
        self._last_screenshot_b64 = screenshot_b64 or ""
        self._current_pattern_regions = pattern_regions or []
        self._clear_layout_widgets(self._visuals_lay)
        self._visuals_wrap.hide()

    def clear_analysis_visuals(self):
        self._last_screenshot_b64 = ""
        self._current_pattern_regions = []
        self._clear_layout_widgets(self._visuals_lay)
        self._visuals_wrap.hide()

    # ─────────────────────────────────────────────────────────────────────────
    # ─────────────────────────────────────────────────────────────────────────
    # Session tabs
    # ─────────────────────────────────────────────────────────────────────────

    def _rebuild_tabs(self):
        while self._tab_lay.count() > 1:
            item = self._tab_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        visible = self._history[-MAX_TABS:]
        offset = max(0, len(self._history) - MAX_TABS)
        has = bool(visible)
        self._no_tabs_lbl.setVisible(not has)
        self._tab_scroll.setVisible(has)

        for li, entry in enumerate(visible):
            gi = offset + li
            active = (gi == self._active_idx)
            tab = _session_tab(
                f"{entry.ticker}  {entry.timestamp}", active,
                on_click=lambda _, i=gi: self._show_entry(i),
                on_close=lambda _, i=gi: self._close_tab(i),
            )
            self._tab_lay.insertWidget(li, tab)

    def _close_tab(self, idx: int):
        if 0 <= idx < len(self._history):
            self._history.pop(idx)
            self._save_history()
            if self._active_idx >= len(self._history):
                self._active_idx = len(self._history) - 1
            if self._active_idx >= 0:
                self._show_entry(self._active_idx)
            else:
                self._ticker_lbl.setText("TradeWatch")
                self._price_ticker = ""
                self._analyzed_price_info = ""
                self._live_price_info = ""
                self._price_lbl.setText("Load a ticker in Chart, then click Analyze")
                self.clear_analysis_visuals()
                self._set_report_content("# No analyses\n\nClick **▶ Analyze Now** to start.")
                self._rebuild_tabs()

    def _show_entry(self, idx: int):
        if 0 <= idx < len(self._history):
            self._active_idx = idx
            e = self._history[idx]
            self._ticker_lbl.setText(e.ticker)
            self.set_price_snapshot(e.ticker, e.price_info)
            self.set_analysis_visuals(e.screenshot_b64, e.pattern_regions)
            self._set_report_content(e.report, e.screenshot_b64, e.pattern_regions)
            self._rebuild_tabs()
            self._switch_nav(0)

    # ─────────────────────────────────────────────────────────────────────────
    # News
    # ─────────────────────────────────────────────────────────────────────────

    def set_news(self, news_items: list[dict], ticker: str = ""):
        """Populate the news tab with article cards."""
        self._current_news = news_items

        # Update title
        count = len(news_items)
        breaking = sum(1 for n in news_items if str(n.get("freshness", "")).lower() == "breaking")
        fresh = sum(1 for n in news_items if str(n.get("freshness", "")).lower() in ("breaking", "fresh"))
        if ticker:
            label = f"News — {ticker} ({count} articles • {fresh} fresh • {breaking} breaking)"
        else:
            label = f"News ({count} articles • {fresh} fresh • {breaking} breaking)"
        self._news_title.setText(label)

        # Clear existing cards (keep the stretch at bottom)
        self._clear_layout_widgets(self._news_list_lay, preserve=(self._no_news_lbl,))

        if not news_items:
            self._no_news_lbl.show()
            return

        self._no_news_lbl.hide()

        for article in news_items:
            card = _mk_news_card(article)
            self._news_list_lay.insertWidget(
                self._news_list_lay.count() - 1, card
            )

    def set_agent_positions(self, payload: dict, ticker: str = ""):
        self._agent_positions = payload or {}
        source = str(self._agent_positions.get("source", "")).strip().lower()
        is_live = source == "mirofish-live"

        # Header subtitle
        if is_live:
            self._agents_subtitle.setText("Live MiroFish simulation")
        elif source == "local-swarm":
            self._agents_subtitle.setText("Local agent swarm")
        else:
            self._agents_subtitle.setText("Agent sentiment")

        # Push consensus to chart HUD
        if hasattr(self, "_chart_widget") and self._chart_widget:
            try:
                self._chart_widget.set_mirofish_payload(self._agent_positions)
            except Exception:
                pass

        count = len((self._agent_positions.get("agents") or []))
        label = f"Agents \u2014 {ticker} ({count} views)" if ticker else f"Agents ({count} views)"
        self._agents_title.setText(label)
        self._clear_layout_widgets(self._agents_list_lay, preserve=(self._no_agents_lbl,))

        if not payload or not payload.get("agents"):
            self._no_agents_lbl.show()
            return

        self._no_agents_lbl.hide()

        consensus   = str(payload.get("consensus", "neutral")).lower()
        conf        = int(payload.get("consensus_confidence", 0) or 0)
        votes       = payload.get("votes") or {}
        guidance    = str(payload.get("guidance", ""))
        action      = str(payload.get("consensus_action", "Wait"))
        summary_data = payload.get("summary") or {}
        top_signals = payload.get("top_signals") or []
        tone_color  = SUCCESS if consensus == "bullish" else DANGER if consensus == "bearish" else WARNING

        bullish_votes  = int(votes.get("bullish", 0) or 0)
        bearish_votes  = int(votes.get("bearish", 0) or 0)
        neutral_votes  = int(votes.get("neutral", 0) or 0)
        total_votes    = max(1, bullish_votes + bearish_votes + neutral_votes)
        dir_total      = max(1, bullish_votes + bearish_votes)
        buy_pct        = int(round(bullish_votes * 100 / dir_total))
        sell_pct       = 100 - buy_pct

        def _ins(w):
            self._agents_list_lay.insertWidget(self._agents_list_lay.count() - 1, w)

        # ── 1. SOURCE BANNER ─────────────────────────────────────────────
        banner = QWidget()
        if is_live:
            banner.setStyleSheet(
                "QWidget{background:#E8F5E9;border:1.5px solid #34C759;border-radius:8px;}"
            )
            dot_col, banner_txt = "#2E7D32", "LIVE MIROFISH SIMULATION"
        else:
            banner.setStyleSheet(
                f"QWidget{{background:#FFF3E0;border:1.5px solid {WARNING};border-radius:8px;}}"
            )
            dot_col, banner_txt = WARNING, "LOCAL AGENT SWARM  (MiroFish offline)"
        blay = QHBoxLayout(banner)
        blay.setContentsMargins(12, 8, 12, 8)
        blay.setSpacing(8)
        dot_lbl = QLabel("\u25cf")
        dot_lbl.setStyleSheet(f"color:{dot_col};font-size:16px;background:transparent;border:none;")
        blay.addWidget(dot_lbl)
        banner_lbl = QLabel(banner_txt)
        banner_lbl.setStyleSheet(
            f"color:{dot_col};font-size:12px;font-weight:700;background:transparent;border:none;"
        )
        blay.addWidget(banner_lbl, 1)
        if is_live:
            sim_id = str(payload.get("simulation_id", ""))[:14]
            if sim_id:
                sid_lbl = QLabel(f"sim {sim_id}")
                sid_lbl.setStyleSheet(
                    f"color:{TEXT2};font-size:10px;background:transparent;border:none;"
                )
                blay.addWidget(sid_lbl)
        _ins(banner)

        # ── 2. CONSENSUS CARD ────────────────────────────────────────────
        sc = QWidget()
        sc.setStyleSheet(
            f"QWidget{{background:{SURFACE};border:1px solid {tone_color};border-radius:12px;}}"
        )
        slay = QVBoxLayout(sc)
        slay.setContentsMargins(14, 12, 14, 12)
        slay.setSpacing(8)

        # Top row: text left, donut right
        trow = QHBoxLayout()
        trow.setSpacing(12)
        lc = QVBoxLayout()
        lc.setSpacing(4)

        con_lbl = QLabel(f"{consensus.upper()}   {conf}% confidence")
        con_lbl.setStyleSheet(
            f"font-size:16px;font-weight:800;color:{tone_color};background:transparent;border:none;"
        )
        lc.addWidget(con_lbl)

        act_lbl = QLabel(f"Recommended action:  {action}")
        act_lbl.setStyleSheet(
            f"font-size:12px;font-weight:600;color:{TEXT};background:transparent;border:none;"
        )
        lc.addWidget(act_lbl)

        vt_lbl = QLabel(
            f"Bulls {bullish_votes}    Bears {bearish_votes}    Neutral {neutral_votes}"
        )
        vt_lbl.setStyleSheet(
            f"font-size:11px;color:{TEXT2};background:transparent;border:none;"
        )
        lc.addWidget(vt_lbl)

        # Proportional vote bar (bull / bear / neutral)
        bar_wrap = QWidget()
        bar_wrap.setFixedHeight(10)
        bar_wrap.setStyleSheet("background:transparent;border:none;")
        bar_hlay = QHBoxLayout(bar_wrap)
        bar_hlay.setContentsMargins(0, 0, 0, 0)
        bar_hlay.setSpacing(2)
        bull_p = int(round(bullish_votes * 100 / total_votes))
        bear_p = int(round(bearish_votes * 100 / total_votes))
        neut_p = max(0, 100 - bull_p - bear_p)
        for col, pct in [(SUCCESS, bull_p), (DANGER, bear_p), (BORDER, neut_p)]:
            if pct > 0:
                seg = QWidget()
                seg.setFixedHeight(10)
                seg.setStyleSheet(f"background:{col};border-radius:4px;border:none;")
                bar_hlay.addWidget(seg, pct)
        lc.addWidget(bar_wrap)

        trow.addLayout(lc, 1)

        # Donut + labels
        donut_lbl = QLabel()
        donut_lbl.setFixedSize(84, 84)
        donut_lbl.setPixmap(
            self._build_votes_donut_pixmap(
                buy_pct=buy_pct, sell_pct=sell_pct,
                neutral_votes=neutral_votes, size=80,
            )
        )
        donut_lbl.setStyleSheet("background:transparent;border:none;")
        donut_txt = QLabel(f"Bull {buy_pct}%\nBear {sell_pct}%")
        donut_txt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        donut_txt.setStyleSheet(
            f"font-size:10px;color:{TEXT2};background:transparent;border:none;"
        )
        dw = QWidget()
        dw.setStyleSheet("background:transparent;border:none;")
        dwl = QVBoxLayout(dw)
        dwl.setContentsMargins(0, 0, 0, 0)
        dwl.setSpacing(2)
        dwl.addWidget(donut_lbl, 0, Qt.AlignmentFlag.AlignCenter)
        dwl.addWidget(donut_txt, 0, Qt.AlignmentFlag.AlignCenter)
        trow.addWidget(dw, 0, Qt.AlignmentFlag.AlignTop)
        slay.addLayout(trow)

        # Stats grid
        atr    = summary_data.get("atr_pct", 0)
        vol    = summary_data.get("vol_ratio", 0)
        chg    = summary_data.get("change_pct", 0)
        beta   = summary_data.get("beta", 0)
        unstab = summary_data.get("instability", 0)

        def _fmt(v):
            try:
                return f"{float(v):+.2f}" if isinstance(v, (int, float)) else str(v)
            except Exception:
                return str(v)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(6)
        for k, v in [("ATR%", atr), ("Vol x", vol), ("Chg%", chg), ("Beta", beta), ("Risk", unstab)]:
            sw = QWidget()
            sw.setStyleSheet(f"background:{BG};border-radius:6px;border:none;")
            sl = QVBoxLayout(sw)
            sl.setContentsMargins(5, 4, 5, 4)
            sl.setSpacing(1)
            vl_ = QLabel(_fmt(v))
            vl_.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl_.setStyleSheet(
                f"font-size:12px;font-weight:700;color:{TEXT};background:transparent;border:none;"
            )
            kl_ = QLabel(k)
            kl_.setAlignment(Qt.AlignmentFlag.AlignCenter)
            kl_.setStyleSheet(
                f"font-size:9px;color:{TEXT2};background:transparent;border:none;"
            )
            sl.addWidget(vl_)
            sl.addWidget(kl_)
            stats_row.addWidget(sw, 1)
        slay.addLayout(stats_row)

        if guidance:
            g_lbl = QLabel(guidance)
            g_lbl.setWordWrap(True)
            g_lbl.setStyleSheet(
                f"font-size:11px;color:{TEXT2};background:transparent;border:none;"
            )
            slay.addWidget(g_lbl)
        _ins(sc)

        # ── 3. NEWS INFLUENCE ────────────────────────────────────────────
        news_items = list(getattr(self, "_current_news", None) or [])
        if news_items:
            nc = QWidget()
            nc.setStyleSheet(
                f"QWidget{{background:{SURFACE};border:1px solid {BORDER};border-radius:10px;}}"
            )
            nl = QVBoxLayout(nc)
            nl.setContentsMargins(12, 10, 12, 10)
            nl.setSpacing(4)

            pos_c = sum(1 for a in news_items if str(a.get("sentiment","")).lower() == "positive")
            neg_c = sum(1 for a in news_items if str(a.get("sentiment","")).lower() == "negative")
            neu_c = len(news_items) - pos_c - neg_c

            nh = QLabel(f"News Analyzed  ({len(news_items)} articles)")
            nh.setStyleSheet(
                f"font-size:12px;font-weight:700;color:{TEXT};background:transparent;border:none;"
            )
            nl.addWidget(nh)

            ns = QLabel(
                f"Positive: {pos_c}    Negative: {neg_c}    Neutral: {neu_c}"
            )
            ns.setStyleSheet(
                f"font-size:11px;color:{TEXT2};background:transparent;border:none;"
            )
            nl.addWidget(ns)

            for art in news_items[:5]:
                s = str(art.get("sentiment", "")).lower()
                col = SUCCESS if s == "positive" else DANGER if s == "negative" else TEXT2
                title = str(art.get("title", ""))[:90]
                src_  = str(art.get("source", ""))
                a_lbl = QLabel(f"\u2022 [{src_}]  {title}")
                a_lbl.setWordWrap(True)
                a_lbl.setStyleSheet(
                    f"font-size:10px;color:{col};background:transparent;border:none;"
                )
                nl.addWidget(a_lbl)
            _ins(nc)

        # ── 4. SIGNALS ───────────────────────────────────────────────────
        if top_signals:
            sg = QWidget()
            sg.setStyleSheet(
                f"QWidget{{background:{SURFACE};border:1px solid {BORDER};border-radius:10px;}}"
            )
            slg = QVBoxLayout(sg)
            slg.setContentsMargins(12, 10, 12, 10)
            slg.setSpacing(4)
            sh = QLabel("Signals Referenced by Agents")
            sh.setStyleSheet(
                f"font-size:12px;font-weight:700;color:{TEXT};background:transparent;border:none;"
            )
            slg.addWidget(sh)
            for sig in top_signals[:6]:
                bull = sig.get("bullish")
                col = SUCCESS if bull is True else DANGER if bull is False else WARNING
                short = str(sig.get("short","")).strip()
                txt = str(sig.get("type","Signal"))
                if short:
                    txt += f"  \u2014  {short}"
                lbl = QLabel(txt)
                lbl.setWordWrap(True)
                lbl.setStyleSheet(
                    f"font-size:11px;color:{col};background:transparent;border:none;"
                )
                slg.addWidget(lbl)
            _ins(sg)

        # ── 5. AGENT CARDS ───────────────────────────────────────────────
        agents = self._augment_agent_views(payload)
        if agents:
            ah = QLabel(f"Agent Views  ({len(agents)})")
            ah.setStyleSheet(
                f"font-size:12px;font-weight:700;color:{TEXT};padding:4px 0;"
                "background:transparent;border:none;"
            )
            _ins(ah)

        for agent in agents:
            stance     = str(agent.get("stance","neutral")).lower()
            score      = float(agent.get("score", 0.0) or 0.0)
            confidence = int(agent.get("confidence", 0) or 0)
            color      = SUCCESS if stance == "bullish" else DANGER if stance == "bearish" else WARNING

            card = QWidget()
            card.setStyleSheet(
                f"QWidget{{background:{SURFACE};border:1px solid {BORDER};"
                f"border-left:4px solid {color};border-radius:8px;}}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(3)

            # Name row + badge
            hr = QHBoxLayout()
            hr.setSpacing(8)
            nm = QLabel(agent.get("name","Agent"))
            nm.setStyleSheet(
                f"font-size:12px;font-weight:700;color:{TEXT};background:transparent;border:none;"
            )
            bdg = QLabel(f" {stance.title()}  {confidence}% ")
            bdg.setStyleSheet(
                f"font-size:10px;font-weight:700;color:white;background:{color};"
                "border-radius:4px;padding:1px 6px;border:none;"
            )
            hr.addWidget(nm)
            hr.addStretch()
            hr.addWidget(bdg)
            cl.addLayout(hr)

            # Profile
            horizon = str(agent.get("horizon","")).strip()
            profile = str(agent.get("profile","")).strip()
            if horizon or profile:
                pt = f"{horizon}  \u2022  {profile}" if horizon and profile else (horizon or profile)
                pl = QLabel(pt)
                pl.setWordWrap(True)
                pl.setStyleSheet(
                    f"font-size:10px;color:{TEXT2};background:transparent;border:none;"
                )
                cl.addWidget(pl)

            # Confidence bar
            bar = QWidget()
            bar.setFixedHeight(4)
            stop = min(0.99, max(0.01, confidence / 100))
            bar.setStyleSheet(
                f"background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
                f"stop:0 {color},stop:{stop:.2f} {color},"
                f"stop:{stop:.2f} {BORDER},stop:1 {BORDER});"
                "border-radius:2px;border:none;"
            )
            cl.addWidget(bar)

            # Reason
            reason = str(agent.get("reason","")).strip()
            if reason:
                rl = QLabel(reason)
                rl.setWordWrap(True)
                rl.setStyleSheet(
                    f"font-size:11px;color:{TEXT};background:transparent;border:none;"
                )
                cl.addWidget(rl)

            # Playbook
            playbook = str(agent.get("playbook","")).strip()
            if playbook:
                pb = QLabel(f"Playbook: {playbook}")
                pb.setWordWrap(True)
                pb.setStyleSheet(
                    f"font-size:10px;color:{TEXT2};background:transparent;border:none;"
                )
                cl.addWidget(pb)

            _ins(card)

    def _build_votes_donut_pixmap(self, buy_pct: int, sell_pct: int, neutral_votes: int = 0, size: int = 88) -> QPixmap:
        buy = max(0, min(100, int(buy_pct)))
        sell = max(0, min(100, int(sell_pct)))
        total = max(1, buy + sell)
        buy_angle = 360.0 * (buy / total)

        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        pad = 3
        box = (pad, pad, size - pad, size - pad)

        draw.pieslice(box, -90, -90 + buy_angle, fill=SUCCESS)
        draw.pieslice(box, -90 + buy_angle, 270, fill=DANGER)

        # Subtle ring to indicate neutral presence without taking directional percentage space.
        if neutral_votes > 0:
            draw.ellipse(box, outline=BORDER, width=2)

        hole = max(16, size // 3)
        center = size // 2
        inner = (center - hole, center - hole, center + hole, center + hole)
        bg_rgb = tuple(int(BG[i : i + 2], 16) for i in (1, 3, 5))
        draw.ellipse(inner, fill=(*bg_rgb, 255))

        return self._pil_to_pixmap(img)

    @staticmethod
    def _calc_stance(score: float) -> str:
        if score >= 0.2:
            return "bullish"
        if score <= -0.2:
            return "bearish"
        return "neutral"

    @staticmethod
    def _calc_confidence(score: float) -> int:
        base = 45 + int(min(1.0, abs(score)) * 50)
        return max(45, min(95, base))

    def _augment_agent_views(self, payload: dict) -> list[dict]:
        agents = [a for a in (payload.get("agents") or []) if isinstance(a, dict)]
        if len(agents) >= 12:
            return agents

        summary = payload.get("summary") or {}
        consensus_score = float(payload.get("consensus_score", 0.0) or 0.0)
        vol_ratio = float(summary.get("vol_ratio", 1.0) or 1.0)
        instability = float(summary.get("instability", 0.0) or 0.0)
        news_pos = float(summary.get("news_pos", 0.0) or 0.0)
        news_neg = float(summary.get("news_neg", 0.0) or 0.0)
        news_edge = (news_pos - news_neg) / max(1.0, news_pos + news_neg)

        extras = [
            {
                "name": "Flow Arbiter",
                "horizon": "Intraday",
                "profile": "Weights liquidity regime against instability to avoid weak tape.",
                "score": (consensus_score * 0.45) + ((vol_ratio - 1.0) * 0.35) - (instability * 0.25),
                "reason": f"Volume regime {vol_ratio:.2f}x with instability {instability:.2f}.",
                "playbook": "Trade with flow only when directional momentum is confirmed.",
            },
            {
                "name": "Macro Drift",
                "horizon": "Swing",
                "profile": "Favors persistent directional pressure over short-lived spikes.",
                "score": (consensus_score * 0.8) - (instability * 0.15),
                "reason": f"Consensus drift {consensus_score:+.2f} adjusted for instability.",
                "playbook": "Hold winners while structure persists; cut if trend quality degrades.",
            },
            {
                "name": "Sentiment Mapper",
                "horizon": "Event windows",
                "profile": "Maps headline polarity to execution bias.",
                "score": (news_edge * 0.75) + (consensus_score * 0.25),
                "reason": f"News edge {news_edge:+.2f} from +{news_pos:.1f}/-{news_neg:.1f} cues.",
                "playbook": "Prefer entries only when sentiment and technicals point same direction.",
            },
            {
                "name": "Position Sizer",
                "horizon": "Risk overlay",
                "profile": "Adjusts aggressiveness by volatility and confidence.",
                "score": (consensus_score * 0.5) - (instability * 0.35) + ((vol_ratio - 1.0) * 0.1),
                "reason": f"Balances consensus {consensus_score:+.2f} against instability {instability:.2f}.",
                "playbook": "Increase size only if conviction rises and instability remains contained.",
            },
        ]

        existing = {str(a.get("name", "")).strip().lower() for a in agents}
        for ex in extras:
            nkey = str(ex.get("name", "")).strip().lower()
            if nkey in existing:
                continue
            score = float(ex.get("score", 0.0) or 0.0)
            ex["stance"] = self._calc_stance(score)
            ex["confidence"] = self._calc_confidence(score)
            agents.append(ex)
            existing.add(nkey)
            if len(agents) >= 12:
                break

        return agents

    # ─────────────────────────────────────────────────────────────────────────
    # Chat
    # ─────────────────────────────────────────────────────────────────────────

    def _on_chat_send_btn(self):
        """Send button handler — clears input before submit to avoid double-fire."""
        text = self._chat_input.toPlainText().strip()
        if text:
            self._chat_input.clear()
            self._on_chat_submit(text)

    def _on_chat_submit(self, text: str):
        if not text:
            return
        self.append_chat_message("user", text)
        self.chat_requested.emit(text)

    def append_chat_message(self, role: str, text: str):
        bubble = self._mk_bubble(role, text)
        count = self._chat_msgs_lay.count()
        self._chat_msgs_lay.insertWidget(count - 1 if count > 0 else 0, bubble)
        QTimer.singleShot(50, lambda: self._chat_scroll.verticalScrollBar().setValue(
            self._chat_scroll.verticalScrollBar().maximum()
        ))

    def _mk_bubble(self, role: str, text: str) -> QWidget:
        is_user = role == "user"
        wrapper = QWidget()
        wrapper.setStyleSheet("background:transparent;")
        wl = QHBoxLayout(wrapper)
        wl.setContentsMargins(4, 0, 4, 0)
        wl.setSpacing(0)

        frame = QFrame()
        frame.setMaximumWidth(380)
        frame.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        if is_user:
            frame.setStyleSheet(f"QFrame {{ background:{ACCENT}; border-radius:14px 14px 4px 14px; }}")
        else:
            frame.setStyleSheet(
                f"QFrame {{ background:{SURFACE}; border:1px solid {BORDER}; "
                f"border-radius:4px 14px 14px 14px; }}"
            )

        fl = QVBoxLayout(frame)
        fl.setContentsMargins(12, 8, 12, 8)

        lbl = QLabel()
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setOpenExternalLinks(True)
        lbl.setStyleSheet(
            f"background:transparent; border:none; "
            f"color:{'white' if is_user else TEXT}; font-size:13px; line-height:1.5;"
        )
        if is_user:
            lbl.setText(text.replace("\n", "<br>"))
        else:
            lbl.setText(self._md_simple(text))

        fl.addWidget(lbl)

        if is_user:
            wl.addStretch()
            wl.addWidget(frame)
        else:
            wl.addWidget(frame)
            wl.addStretch()

        return wrapper

    def _md_simple(self, s: str) -> str:
        """Lightweight markdown->HTML for chat bubbles (headers, lists, links, fenced code)."""

        def _inline(text: str) -> str:
            text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            text = re.sub(
                r'\[(.+?)\]\((https?://[^\)]+)\)',
                rf'<a href="\2" style="color:{ACCENT};text-decoration:underline;">\1</a>',
                text,
            )
            text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
            text = re.sub(r'\*(.+?)\*', r'<i>\1</i>', text)
            text = re.sub(
                r'`([^`]+)`',
                f'<code style="background:{ACCENTBG};color:{ACCENT};padding:1px 4px;border-radius:3px;">\\1</code>',
                text,
            )
            return text

        lines = (s or "").split("\n")
        out: list[str] = []
        in_code = False
        in_ul = False
        code_lines: list[str] = []

        def flush_list():
            nonlocal in_ul
            if in_ul:
                out.append("</ul>")
                in_ul = False

        def flush_code():
            nonlocal in_code, code_lines
            if not in_code:
                return
            code_text = "\n".join(code_lines)
            code_html = code_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            out.append(
                f'<pre style="background:{BG};border:1px solid {BORDER};border-radius:8px;padding:8px;'
                f'margin:6px 0;white-space:pre-wrap;word-break:break-word;">{code_html}</pre>'
            )
            in_code = False
            code_lines = []

        for raw in lines:
            line = raw.rstrip("\r")

            if line.strip().startswith("```"):
                if in_code:
                    flush_code()
                else:
                    flush_list()
                    in_code = True
                    code_lines = []
                continue

            if in_code:
                code_lines.append(line)
                continue

            if re.match(r'^\s*[-*] ', line):
                if not in_ul:
                    out.append('<ul style="margin:6px 0 8px 0;padding-left:18px;">')
                    in_ul = True
                item = re.sub(r'^\s*[-*]\s+', '', line)
                out.append(f"<li>{_inline(item)}</li>")
                continue

            flush_list()

            if not line.strip():
                out.append('<div style="height:6px;"></div>')
            elif line.startswith("### "):
                out.append(f'<div style="font-size:13px;font-weight:700;color:{ACCENT};margin:4px 0;">{_inline(line[4:])}</div>')
            elif line.startswith("## "):
                out.append(f'<div style="font-size:14px;font-weight:700;color:{TEXT};margin:6px 0 4px 0;">{_inline(line[3:])}</div>')
            elif line.startswith("# "):
                out.append(f'<div style="font-size:15px;font-weight:700;color:{TEXT};margin:8px 0 5px 0;">{_inline(line[2:])}</div>')
            else:
                out.append(f"<div>{_inline(line)}</div>")

        flush_list()
        flush_code()
        return "".join(out)

    def set_chat_context(self, ticker: str):
        self._chat_title.setText(f"Chat — {ticker}")

    def clear_chat(self):
        while self._chat_msgs_lay.count() > 1:
            item = self._chat_msgs_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _clear_layout_widgets(self, layout: QVBoxLayout, preserve: tuple[QWidget, ...] = ()):
        for i in reversed(range(layout.count())):
            item = layout.itemAt(i)
            widget = item.widget()
            if widget is None or widget in preserve:
                continue
            layout.takeAt(i)
            widget.deleteLater()

    def set_chat_thinking(self, thinking: bool):
        self._typing_lbl.setVisible(thinking)
        self._chat_input.setEnabled(not thinking)

    # ─────────────────────────────────────────────────────────────────────────
    # History view
    # ─────────────────────────────────────────────────────────────────────────

    def _rebuild_history_list(self):
        self._clear_layout_widgets(self._hist_list_lay, preserve=(self._no_hist_lbl,))

        if not self._history:
            self._no_hist_lbl.show()
            return
        self._no_hist_lbl.hide()

        by_date: dict[str, list[tuple[int, HistoryEntry]]] = {}
        for i, e in enumerate(self._history):
            d = e.date or "Unknown Date"
            by_date.setdefault(d, []).append((i, e))

        for date_key in reversed(list(by_date.keys())):
            dlbl = QLabel(date_key)
            dlbl.setStyleSheet(
                f"font-size:11px;font-weight:700;color:{TEXT2};"
                f"background:transparent;border:none;padding:4px 0 2px 0;"
            )
            self._hist_list_lay.insertWidget(self._hist_list_lay.count() - 1, dlbl)
            for gi, entry in reversed(by_date[date_key]):
                card = self._mk_history_card(gi, entry)
                self._hist_list_lay.insertWidget(self._hist_list_lay.count() - 1, card)

    def _mk_history_card(self, idx: int, entry: HistoryEntry) -> QWidget:
        card = QWidget()
        card.setStyleSheet(
            f"QWidget {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:10px; }}"
            f"QWidget:hover {{ border-color:{ACCENT}; }}"
        )
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)

        info = QVBoxLayout()
        info.setSpacing(2)
        tl = QLabel(entry.ticker)
        tl.setStyleSheet(
            f"font-size:14px;font-weight:700;color:{TEXT};background:transparent;border:none;"
        )
        pl = QLabel(entry.price_info or "")
        pl.setStyleSheet(f"font-size:11px;color:{TEXT2};background:transparent;border:none;")
        info.addWidget(tl); info.addWidget(pl)

        tslbl = QLabel(entry.timestamp)
        tslbl.setStyleSheet(f"font-size:11px;color:{TEXT2};background:transparent;border:none;")
        tslbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        vbtn = QPushButton("View")
        vbtn.setFixedSize(54, 28)
        vbtn.setStyleSheet(
            f"QPushButton {{ background:{ACCENTBG}; color:{ACCENT}; border:1px solid {ACCENT}; "
            f"border-radius:8px; font-size:12px; font-weight:600; }}"
            f"QPushButton:hover {{ background:{ACCENT}; color:white; }}"
        )
        vbtn.clicked.connect(lambda _, i=idx: self._show_entry(i))

        ubtn = QPushButton("Update")
        ubtn.setFixedSize(66, 28)
        ubtn.setToolTip(f"Refresh the saved {entry.ticker} session using current live market data")
        ubtn.setStyleSheet(
            f"QPushButton {{ background:{SURFACE}; color:{TEXT}; border:1px solid {BORDER}; "
            f"border-radius:8px; font-size:12px; font-weight:600; }}"
            f"QPushButton:hover {{ background:{ACCENTBG}; border-color:{ACCENT}; color:{ACCENT}; }}"
        )
        ubtn.clicked.connect(lambda _, t=entry.ticker: self._refresh_history_entry(t))

        row.addLayout(info, 1)
        row.addWidget(tslbl)
        row.addWidget(ubtn)
        row.addWidget(vbtn)
        return card

    def _refresh_history_entry(self, ticker: str):
        self._switch_nav(0)
        self.set_status(f"Refreshing saved session — {ticker}...")
        self.session_refresh_requested.emit(ticker)

    def _clear_history(self):
        self._history.clear()
        self._active_idx = -1
        self._save_history()
        self._rebuild_tabs()
        self._rebuild_history_list()
        self._ticker_lbl.setText("TradeWatch")
        self._price_ticker = ""
        self._analyzed_price_info = ""
        self._live_price_info = ""
        if hasattr(self, "_header_ticker_input"):
            self._header_ticker_input.clear()
        self._price_lbl.setText("Load a ticker in Chart, then click Analyze")
        self.clear_analysis_visuals()
        self._set_report_content("# No analyses\n\nClick **▶ Analyze Now** to start.")

    # ─────────────────────────────────────────────────────────────────────────
    # Persistence
    # ─────────────────────────────────────────────────────────────────────────

    def _save_history(self):
        try:
            with open(os.path.abspath(HISTORY_FILE), "w", encoding="utf-8") as f:
                json.dump([asdict(e) for e in self._history], f, indent=2)
        except Exception as ex:
            print(f"[History] Save error: {ex}")

    def _load_history(self):
        try:
            path = os.path.abspath(HISTORY_FILE)
            if not os.path.exists(path):
                return
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self._history = [HistoryEntry(**d) for d in data if isinstance(d, dict)]
            if self._history:
                self._active_idx = len(self._history) - 1
                self._rebuild_tabs()
                self._show_entry(self._active_idx)
        except Exception as ex:
            print(f"[History] Load error: {ex}")

    # ─────────────────────────────────────────────────────────────────────────
    # Public API
    # ─────────────────────────────────────────────────────────────────────────

    def set_status(self, text: str):
        self._status_lbl.setText(text)

    def get_selected_ticker(self) -> str:
        if hasattr(self, "_header_ticker_input"):
            typed = self._header_ticker_input.text().strip().upper()
            if typed:
                return typed
        if hasattr(self, "_chart_widget") and self._chart_widget:
            return self._chart_widget.selected_ticker()
        return ""

    def set_price_snapshot(self, ticker: str, analyzed_price_info: str, current_price_info: str | None = None):
        self._price_ticker = ticker
        self._analyzed_price_info = analyzed_price_info or ""
        self._live_price_info = current_price_info or ""
        self._refresh_price_label()
        if hasattr(self, "_header_ticker_input") and ticker:
            self._header_ticker_input.setText(ticker.upper())
        # Keep the chart widget pre-loaded with the latest ticker
        if ticker:
            self._chart_widget.load_ticker(ticker)

    def set_stock_context(self, stock_data: dict):
        if hasattr(self, "_chart_widget") and self._chart_widget:
            try:
                self._chart_widget.set_stock_context(stock_data or {})
            except Exception:
                pass

    def update_live_price(self, ticker: str, current_price_info: str):
        if ticker != self._price_ticker:
            return
        self._live_price_info = current_price_info or ""
        self._refresh_price_label()

    def _refresh_price_label(self):
        if self._analyzed_price_info and self._live_price_info:
            self._price_lbl.setText(
                f"Then: {self._analyzed_price_info}   •   Now: {self._live_price_info}"
            )
        elif self._analyzed_price_info:
            self._price_lbl.setText(f"Then: {self._analyzed_price_info}")
        else:
            self._price_lbl.setText("Load a ticker in Chart, then click Analyze")

    def set_analyzing(self, is_analyzing: bool):
        self._analyze_btn.setEnabled(not is_analyzing)
        self._analyze_btn.setText("⏳  Analyzing..." if is_analyzing else "▶  Analyze Now")

    def add_history_entry(
        self,
        ticker: str,
        price_info: str,
        report: str,
        screenshot_b64: str = "",
        pattern_regions: list[dict] | None = None,
    ):
        n = now_market()
        ts = format_market_clock(n)
        date = format_market_date(n)

        entry = HistoryEntry(
            ticker=ticker,
            price_info=price_info,
            report=report,
            timestamp=ts,
            date=date,
            screenshot_b64=screenshot_b64,
            pattern_regions=pattern_regions or [],
        )

        for i, e in enumerate(self._history):
            if e.ticker == ticker:
                self._history[i] = entry
                self._active_idx = i
                self._show_entry(i)
                self._save_history()
                self.set_analyzing(False)
                self.set_status(f"Updated — {ticker}")
                self.set_chat_context(ticker)
                return

        self._history.append(entry)
        if len(self._history) > MAX_HISTORY:
            self._history.pop(0)
            if self._active_idx > 0:
                self._active_idx -= 1

        self._active_idx = len(self._history) - 1
        self._show_entry(self._active_idx)
        self._save_history()
        self.set_analyzing(False)
        self.set_status(f"Done — {ticker}")
        self.set_chat_context(ticker)

    def show_error(self, message: str):
        self._set_report_content(f"## Error\n\n{message}")
        self.set_analyzing(False)
        self.set_status("Error — see report")
