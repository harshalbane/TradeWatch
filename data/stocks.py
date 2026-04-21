"""
Stock data module using yfinance.
Fetches real-time price, fundamentals, and technical indicator data.
"""

from typing import Optional
import io
import contextlib
import yfinance as yf
import pandas as pd

_YFINANCE_TIMEOUT = 15   # seconds before giving up on any yfinance network call


def _make_ticker(ticker: str) -> yf.Ticker:
    """Return a plain yf.Ticker and let yfinance manage its own HTTP session."""
    return yf.Ticker(ticker)


def _fmt_large(n) -> str:
    """Format large numbers as $1.2B / $340M / $5K."""
    if n is None or (isinstance(n, float) and pd.isna(n)):
        return "N/A"
    try:
        n = float(n)
        if n >= 1e12:
            return f"${n/1e12:.2f}T"
        if n >= 1e9:
            return f"${n/1e9:.2f}B"
        if n >= 1e6:
            return f"${n/1e6:.2f}M"
        if n >= 1e3:
            return f"${n/1e3:.1f}K"
        return f"${n:.2f}"
    except Exception:
        return "N/A"


def _safe(val, decimals: int = 2):
    """Return rounded value or 'N/A' for None/NaN."""
    if val is None:
        return "N/A"
    try:
        f = float(val)
        if pd.isna(f):
            return "N/A"
        return round(f, decimals)
    except Exception:
        return "N/A"


def get_live_price(ticker: str) -> dict:
    """Fetch a lightweight live price snapshot for a ticker using free yfinance data."""
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t = _make_ticker(ticker)

        price = prev_close = "N/A"

        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                fast = t.fast_info
            price = _safe(fast.get("lastPrice") or fast.get("regularMarketPrice"))
            prev_close = _safe(
                fast.get("previousClose")
                or fast.get("regularMarketPreviousClose")
            )
        except Exception:
            pass

        if price == "N/A" or prev_close == "N/A":
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                info = t.info
            price = _safe(info.get("currentPrice") or info.get("regularMarketPrice"))
            prev_close = _safe(info.get("previousClose") or info.get("regularMarketPreviousClose"))

        try:
            change = round(float(price) - float(prev_close), 2) if price != "N/A" and prev_close != "N/A" else "N/A"
            change_pct = round((float(change) / float(prev_close)) * 100, 2) if change != "N/A" else "N/A"
        except Exception:
            change = "N/A"
            change_pct = "N/A"

        return {
            "ticker": ticker.upper(),
            "price": price,
            "prev_close": prev_close,
            "change": change,
            "change_pct": change_pct,
        }
    except Exception as e:
        print(f"[StockData] Live price error for {ticker}: {e}")
        return {"ticker": ticker.upper(), "error": str(e)}


def get_stock_data(ticker: str) -> dict:
    """
    Fetch real-time and fundamental data for a ticker.
    Returns a dict with price, volume, fundamentals, and technical levels.
    """
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t = _make_ticker(ticker)
            info = t.info

        # Real-time price data
        price = _safe(info.get("currentPrice") or info.get("regularMarketPrice"))
        prev_close = _safe(info.get("previousClose") or info.get("regularMarketPreviousClose"))
        open_price = _safe(info.get("open") or info.get("regularMarketOpen"))
        day_high = _safe(info.get("dayHigh") or info.get("regularMarketDayHigh"))
        day_low = _safe(info.get("dayLow") or info.get("regularMarketDayLow"))
        volume = info.get("volume") or info.get("regularMarketVolume") or 0
        avg_volume = info.get("averageVolume") or info.get("averageDailyVolume10Day") or 0

        # Change
        try:
            change = round(float(price) - float(prev_close), 2) if price != "N/A" and prev_close != "N/A" else "N/A"
            change_pct = round((float(change) / float(prev_close)) * 100, 2) if change != "N/A" else "N/A"
        except Exception:
            change = "N/A"
            change_pct = "N/A"

        # Pull historical data for more technical levels
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            hist = t.history(period="1y", interval="1d")
        sma20 = sma50 = sma200 = None
        if not hist.empty and len(hist) > 20:
            sma20 = round(hist["Close"].rolling(20).mean().iloc[-1], 2)
        if not hist.empty and len(hist) > 50:
            sma50 = round(hist["Close"].rolling(50).mean().iloc[-1], 2)
        if not hist.empty and len(hist) > 200:
            sma200 = round(hist["Close"].rolling(200).mean().iloc[-1], 2)

        # 52-week high/low from history
        week52_high = round(hist["High"].max(), 2) if not hist.empty else _safe(info.get("fiftyTwoWeekHigh"))
        week52_low = round(hist["Low"].min(), 2) if not hist.empty else _safe(info.get("fiftyTwoWeekLow"))

        # Average True Range (14-day volatility measure)
        atr = None
        if not hist.empty and len(hist) > 14:
            high_low = hist["High"] - hist["Low"]
            high_close = (hist["High"] - hist["Close"].shift()).abs()
            low_close = (hist["Low"] - hist["Close"].shift()).abs()
            tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
            atr = round(tr.rolling(14).mean().iloc[-1], 2)

        return {
            "ticker": ticker.upper(),
            "price": price,
            "prev_close": prev_close,
            "open": open_price,
            "high": day_high,
            "low": day_low,
            "change": change,
            "change_pct": change_pct,
            "volume": int(volume) if volume else 0,
            "avg_volume": int(avg_volume) if avg_volume else 0,
            "week52_high": week52_high,
            "week52_low": week52_low,
            "market_cap": _fmt_large(info.get("marketCap")),
            "sector": info.get("sector", "N/A"),
            "industry": info.get("industry", "N/A"),
            "company_name": info.get("longName") or info.get("shortName", ticker),
            "pe_ratio": _safe(info.get("trailingPE")),
            "forward_pe": _safe(info.get("forwardPE")),
            "eps": _safe(info.get("trailingEps")),
            "beta": _safe(info.get("beta")),
            "dividend_yield": _safe(info.get("dividendYield"), 4),
            "short_float": _safe(info.get("shortPercentOfFloat"), 4),
            "sma20": sma20,
            "sma50": sma50,
            "sma200": sma200,
            "atr14": atr,
            "float_shares": _fmt_large(info.get("floatShares")),
            "shares_outstanding": _fmt_large(info.get("sharesOutstanding")),
            "next_earnings": info.get("earningsDate", "N/A"),
        }

    except Exception as e:
        print(f"[StockData] Error fetching {ticker}: {e}")
        return {"ticker": ticker, "error": str(e)}


def get_recent_history(ticker: str, period: str = "3mo", interval: str = "1d") -> pd.DataFrame:
    """Return OHLCV DataFrame for the given period."""
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t = _make_ticker(ticker)
            return t.history(period=period, interval=interval)
    except Exception as e:
        print(f"[StockData] History error for {ticker}: {e}")
        return pd.DataFrame()
