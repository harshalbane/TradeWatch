"""
Programmatic pattern and signal detector using yfinance OHLCV + ta library.
No AI required — runs instantly on local data.

Detects: RSI extremes, MACD crossovers, MA crossovers, volume spikes,
Bollinger Band signals, pivot support/resistance, candlestick patterns.
"""

from typing import Any, Dict, List, Optional
import io
import contextlib

import pandas as pd

try:
    import ta
    _TA_AVAILABLE = True
except ImportError:
    _TA_AVAILABLE = False


def _safe_float(val) -> Optional[float]:
    try:
        f = float(val)
        return None if pd.isna(f) else f
    except Exception:
        return None


def fetch_ohlcv(ticker: str, period: str = "3mo", interval: str = "1d") -> pd.DataFrame:
    """Fetch OHLCV data from yfinance and return a clean DataFrame."""
    import yfinance as yf

    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t = yf.Ticker(ticker)
            df = t.history(period=period, interval=interval, timeout=15)
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        return df
    except Exception as e:
        print(f"[PatternDetector] Error fetching {ticker}: {e}")
        return pd.DataFrame()


def detect_signals(ticker: str, period: str = "3mo", interval: str = "1d") -> Dict[str, Any]:
    """
    Detect technical signals and patterns for a ticker.

    Returns a dict with:
      - signals: list of signal dicts (type, icon, bullish, value, short, explanation, action)
      - df: OHLCV DataFrame with computed indicator columns
      - current_price: last close price
      - error: error message if data fetch failed
    """
    return detect_signals_from_bars(fetch_ohlcv(ticker, period=period, interval=interval))


def detect_signals_from_bars(df: pd.DataFrame) -> Dict[str, Any]:
    """Run the existing signal calculations on chronologically ordered OHLCV bars."""
    if df.empty or len(df) < 20:
        return {
            "signals": [],
            "df": df,
            "current_price": None,
            "error": "Not enough data (need at least 20 bars).",
        }

    signals: List[Dict] = []
    close = df["Close"]
    high = df["High"]
    low = df["Low"]
    volume = df["Volume"]
    current_price = _safe_float(close.iloc[-1])

    # ── RSI ──────────────────────────────────────────────────────────────────
    if _TA_AVAILABLE:
        rsi_series = ta.momentum.RSIIndicator(close=close, window=14).rsi()
        df = df.copy()
        df["rsi"] = rsi_series
        rsi = _safe_float(rsi_series.iloc[-1])
        rsi_prev = _safe_float(rsi_series.iloc[-2]) if len(rsi_series) > 2 else None

        # Stochastic Oscillator
        stoch     = ta.momentum.StochasticOscillator(high=high, low=low, close=close, window=14, smooth_window=3)
        stoch_k   = stoch.stoch()
        stoch_d   = stoch.stoch_signal()
        df["stoch_k"] = stoch_k
        df["stoch_d"] = stoch_d
        sk   = _safe_float(stoch_k.iloc[-1])
        sk_p = _safe_float(stoch_k.iloc[-2]) if len(stoch_k) > 2 else None
        sd   = _safe_float(stoch_d.iloc[-1])
        sd_p = _safe_float(stoch_d.iloc[-2]) if len(stoch_d) > 2 else None

        if all(v is not None for v in [sk, sk_p, sd, sd_p]):
            if sk_p < sd_p and sk >= sd and sk < 30 and sd < 30:
                signals.append({
                    "type": "Stochastic Oversold Cross",
                    "icon": "↑", "bullish": True,
                    "value": f"%K {sk:.1f} crossed above %D {sd:.1f} (oversold zone)",
                    "short": "Stochastic %K crossing above %D below 30",
                    "explanation": (
                        "The Stochastic %K line just crossed above %D while both are below 30 — "
                        "a high-probability mean-reversion trigger. Stochastic compares the current "
                        "close to the high-low range over 14 periods; extreme readings show exhaustion. "
                        "%K crossing %D in oversold territory is more responsive to short-term price "
                        "swings than RSI and often leads price recovery by 1-2 bars."
                    ),
                    "action": "Consider a long entry on the next green candle. Stop below the recent swing low.",
                })
            elif sk_p > sd_p and sk <= sd and sk > 70 and sd > 70:
                signals.append({
                    "type": "Stochastic Overbought Cross",
                    "icon": "↓", "bullish": False,
                    "value": f"%K {sk:.1f} crossed below %D {sd:.1f} (overbought zone)",
                    "short": "Stochastic %K crossing below %D above 70",
                    "explanation": (
                        "The Stochastic %K line just crossed below %D while both are above 70 — "
                        "a high-probability short-side mean-reversion trigger. Stochastic measures "
                        "where the close sits within the 14-bar range; above 70 means buyers have "
                        "pushed to extremes. The %K/%D cross in overbought territory is more "
                        "responsive to short-term exhaustion than RSI alone."
                    ),
                    "action": "Watch for a red candle confirmation and consider scaling into a short position.",
                })
            elif sk < 20:
                signals.append({
                    "type": "Stochastic Oversold",
                    "icon": "↑", "bullish": True,
                    "value": f"%K {sk:.1f}, %D {sd:.1f}",
                    "short": "Stochastic below 20",
                    "explanation": (
                        "The Stochastic oscillator is below 20 — deeply oversold. Stochastic "
                        "compares the current close to the high-low range over 14 periods, making "
                        "it sensitive to short-term price extremes. Readings this low suggest "
                        "sellers have dominated recently and a mean-reversion bounce is possible. "
                        "Wait for %K to cross back above %D for a confirmed entry signal."
                    ),
                    "action": "No entry yet — wait for a %K/%D bullish cross or a bullish reversal candle.",
                })
            elif sk > 80:
                signals.append({
                    "type": "Stochastic Overbought",
                    "icon": "↓", "bullish": False,
                    "value": f"%K {sk:.1f}, %D {sd:.1f}",
                    "short": "Stochastic above 80",
                    "explanation": (
                        "The Stochastic oscillator is above 80 — deeply overbought. This indicates "
                        "buyers have pushed the close near the top of the 14-bar range repeatedly. "
                        "In trending markets the oscillator can stay overbought for extended periods, "
                        "so don't short on this signal alone. Wait for the %K/%D bearish cross."
                    ),
                    "action": "Avoid new longs. Watch for %K to cross below %D as a sell/short trigger.",
                })

        if rsi is not None:
            if rsi_prev is not None and rsi_prev < 30 and rsi >= 30:
                signals.append({
                    "type": "RSI Recovery Cross",
                    "icon": "↑", "bullish": True,
                    "value": f"RSI crossed above 30 ({rsi:.1f})",
                    "short": "RSI exiting oversold",
                    "explanation": (
                        "RSI just crossed back above 30, leaving oversold territory. "
                        "This is a classic mean-reversion entry trigger used in many strategies."
                    ),
                    "action": "RSI recovery is a buy trigger when confirmed by a bullish candle with volume.",
                })
            elif rsi_prev is not None and rsi_prev > 70 and rsi <= 70:
                signals.append({
                    "type": "RSI Overbought Exit",
                    "icon": "↓", "bullish": False,
                    "value": f"RSI crossed below 70 ({rsi:.1f})",
                    "short": "RSI leaving overbought",
                    "explanation": (
                        "RSI dropped back below 70, leaving overbought territory. "
                        "This is used as a sell or short-entry signal in momentum strategies."
                    ),
                    "action": "Watch for a break of recent support as a short entry trigger.",
                })
            elif rsi < 30:
                signals.append({
                    "type": "RSI Oversold",
                    "icon": "↑", "bullish": True,
                    "value": f"RSI {rsi:.1f}",
                    "short": "RSI below 30",
                    "explanation": (
                        f"RSI is {rsi:.1f} — deeply oversold. The stock has been sold hard. "
                        "This doesn't mean buy immediately, but it tells you a bounce is possible. "
                        "RSI can stay oversold in a strong downtrend, so wait for a reversal signal."
                    ),
                    "action": "Wait for a bullish candle (hammer, engulfing) before entering. Don't catch falling knives.",
                })
            elif rsi > 70:
                signals.append({
                    "type": "RSI Overbought",
                    "icon": "↓", "bullish": False,
                    "value": f"RSI {rsi:.1f}",
                    "short": "RSI above 70",
                    "explanation": (
                        f"RSI is {rsi:.1f} — overbought. The stock has been bought aggressively. "
                        "A pullback or consolidation is common here. Strong trends can stay "
                        "overbought for weeks, so don't short blindly."
                    ),
                    "action": "Avoid chasing. Look for pullback to SMA20 as a lower-risk entry.",
                })

    # ── MACD ─────────────────────────────────────────────────────────────────
    if _TA_AVAILABLE and len(close) > 26:
        macd_ind = ta.trend.MACD(close=close)
        macd_line = macd_ind.macd()
        macd_signal_line = macd_ind.macd_signal()
        df["macd"] = macd_line
        df["macd_signal"] = macd_signal_line
        df["macd_hist"] = macd_ind.macd_diff()

        m_curr = _safe_float(macd_line.iloc[-1])
        m_prev = _safe_float(macd_line.iloc[-2])
        s_curr = _safe_float(macd_signal_line.iloc[-1])
        s_prev = _safe_float(macd_signal_line.iloc[-2])

        if all(v is not None for v in [m_curr, m_prev, s_curr, s_prev]):
            if m_prev < s_prev and m_curr >= s_curr:
                signals.append({
                    "type": "MACD Bullish Cross",
                    "icon": "↑", "bullish": True,
                    "value": f"MACD {m_curr:.3f} > Signal {s_curr:.3f}",
                    "short": "MACD crossed above signal line",
                    "explanation": (
                        "The MACD line just crossed above the signal line. One of the most "
                        "widely-watched momentum signals. The cross below zero is more powerful "
                        "than one above zero, since it signals a true trend reversal."
                    ),
                    "action": "Look for a pullback entry rather than chasing. Buy the retest of the breakout level.",
                })
            elif m_prev > s_prev and m_curr <= s_curr:
                signals.append({
                    "type": "MACD Bearish Cross",
                    "icon": "↓", "bullish": False,
                    "value": f"MACD {m_curr:.3f} < Signal {s_curr:.3f}",
                    "short": "MACD crossed below signal line",
                    "explanation": (
                        "The MACD line just crossed below the signal line — short-term momentum "
                        "is turning bearish. This is stronger when it happens above the zero line. "
                        "It signals the prior uptrend is losing steam."
                    ),
                    "action": "Watch for a breakdown below recent support as a short entry trigger.",
                })

    # ── EMA 9/21 Cross ────────────────────────────────────────────────────────
    ema9  = close.ewm(span=9,  adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()
    df["ema9"]  = ema9
    df["ema21"] = ema21
    e9   = _safe_float(ema9.iloc[-1])
    e9p  = _safe_float(ema9.iloc[-2])
    e21  = _safe_float(ema21.iloc[-1])
    e21p = _safe_float(ema21.iloc[-2])

    if all(v is not None for v in [e9, e9p, e21, e21p]):
        if e9p < e21p and e9 >= e21:
            signals.append({
                "type": "EMA 9/21 Bullish Cross",
                "icon": "↑", "bullish": True,
                "value": f"EMA9 ${e9:.2f} crossed above EMA21 ${e21:.2f}",
                "short": "EMA9 crossed above EMA21",
                "explanation": (
                    "The 9-period EMA just crossed above the 21-period EMA — a fast, "
                    "day-trader-favored momentum signal. EMAs react faster to price changes "
                    "than SMAs because they weight recent closes more heavily, making the "
                    "9/21 cross ideal for scalping and intraday setups. This cross signals "
                    "that short-term momentum has shifted bullish and is widely used to time "
                    "entries in trending stocks."
                ),
                "action": f"Enter long near current price or on a pullback to EMA21 (${e21:.2f}). Stop below EMA21.",
            })
        elif e9p > e21p and e9 <= e21:
            signals.append({
                "type": "EMA 9/21 Bearish Cross",
                "icon": "↓", "bullish": False,
                "value": f"EMA9 ${e9:.2f} crossed below EMA21 ${e21:.2f}",
                "short": "EMA9 crossed below EMA21",
                "explanation": (
                    "The 9-period EMA just crossed below the 21-period EMA — a bearish short-term "
                    "momentum shift. Because EMAs weight recent price action more heavily than SMAs, "
                    "this cross reacts faster to selling pressure, making it a preferred signal for "
                    "day traders and scalpers. The cross below EMA21 suggests near-term sellers are "
                    "in control and a further pullback is likely."
                ),
                "action": f"Reduce long exposure. A bounce to EMA21 (${e21:.2f}) can be a short entry with a stop above EMA9.",
            })

    # ── Moving Average Position & Crossovers ─────────────────────────────────
    sma20 = close.rolling(20).mean()
    sma50 = close.rolling(50).mean() if len(close) > 50 else None
    sma200 = close.rolling(200).mean() if len(close) > 200 else None
    df["sma20"] = sma20
    if sma50 is not None:
        df["sma50"] = sma50
    if sma200 is not None:
        df["sma200"] = sma200

    s20 = _safe_float(sma20.iloc[-1])
    s20p = _safe_float(sma20.iloc[-2])
    s50 = _safe_float(sma50.iloc[-1]) if sma50 is not None else None
    s50p = _safe_float(sma50.iloc[-2]) if sma50 is not None else None
    s200 = _safe_float(sma200.iloc[-1]) if sma200 is not None else None

    if s20 is not None and s50 is not None and s20p is not None and s50p is not None:
        # Golden / Death cross
        if s20p < s50p and s20 >= s50:
            signals.append({
                "type": "Golden Cross",
                "icon": "↑", "bullish": True,
                "value": f"SMA20 ${s20:.2f} crossed above SMA50 ${s50:.2f}",
                "short": "SMA20 > SMA50 (Golden Cross)",
                "explanation": (
                    "A Golden Cross just formed — the 20-day MA crossed above the 50-day MA. "
                    "This is a major bullish signal watched by institutions. It means recent "
                    "momentum is now stronger than the longer trend."
                ),
                "action": "This is a swing trade signal. Enter on the next pullback to SMA20. Hold with SMA50 as your stop zone.",
            })
        elif s20p > s50p and s20 <= s50:
            signals.append({
                "type": "Death Cross",
                "icon": "↓", "bullish": False,
                "value": f"SMA20 ${s20:.2f} crossed below SMA50 ${s50:.2f}",
                "short": "SMA20 < SMA50 (Death Cross)",
                "explanation": (
                    "A Death Cross formed — the 20-day MA crossed below the 50-day MA. "
                    "This signals the short-term trend has weakened relative to the longer trend. "
                    "Often precedes further selling."
                ),
                "action": "Avoid new long positions. Dead-cat bounces to SMA20 can be short entries.",
            })
        # Price vs MAs
        if current_price is not None:
            if current_price > s20 and current_price > s50:
                signals.append({
                    "type": "Uptrend Structure",
                    "icon": "↑", "bullish": True,
                    "value": f"${current_price:.2f} > SMA20 ${s20:.2f} > SMA50 ${s50:.2f}",
                    "short": "Price above SMA20 and SMA50",
                    "explanation": (
                        "Price is above both the 20-day and 50-day moving averages — this is textbook "
                        "uptrend structure. Moving averages act as dynamic support. Pullbacks to SMA20 "
                        "are buying opportunities as long as SMA20 stays above SMA50."
                    ),
                    "action": "Buy dips to SMA20. Use SMA50 as your stop-loss level for swing trades.",
                })
            elif current_price < s20 and current_price < s50:
                signals.append({
                    "type": "Downtrend Structure",
                    "icon": "↓", "bullish": False,
                    "value": f"${current_price:.2f} < SMA20 ${s20:.2f} < SMA50 ${s50:.2f}",
                    "short": "Price below SMA20 and SMA50",
                    "explanation": (
                        "Price is below both moving averages — bearish structure. Rallies to SMA20 "
                        "often get sold. This is not a good setup for new longs unless you're "
                        "specifically catching a bottom with tight risk."
                    ),
                    "action": "Avoid longs until price reclaims SMA20. Rallies into SMA20 = potential short entries.",
                })

    if s200 is not None and current_price is not None:
        if current_price < s200 * 0.98:
            signals.append({
                "type": "Below SMA200",
                "icon": "⚠", "bullish": False,
                "value": f"${current_price:.2f} vs SMA200 ${s200:.2f}",
                "short": "Price below 200-day MA",
                "explanation": (
                    "Trading below the 200-day MA is long-term bearish. Most institutional money "
                    "won't buy a stock below the 200-day. If price rallies back to SMA200, that "
                    "level will act as major resistance."
                ),
                "action": "High risk for longs. The SMA200 is a ceiling if price bounces back toward it.",
            })

    # ── ADX Trend Strength ────────────────────────────────────────────────────
    if _TA_AVAILABLE and len(close) > 28:
        adx_ind = ta.trend.ADXIndicator(high=high, low=low, close=close, window=14)
        adx     = adx_ind.adx()
        adx_pos = adx_ind.adx_pos()   # +DI
        adx_neg = adx_ind.adx_neg()   # -DI
        df["adx"] = adx
        adx_val = _safe_float(adx.iloc[-1])
        adx_p   = _safe_float(adx_pos.iloc[-1])
        adx_n   = _safe_float(adx_neg.iloc[-1])

        if adx_val is not None:
            if adx_val > 25 and adx_p is not None and adx_n is not None:
                if adx_p > adx_n:
                    signals.append({
                        "type": "Strong Uptrend (ADX)",
                        "icon": "▶", "bullish": True,
                        "value": f"ADX {adx_val:.1f} | +DI {adx_p:.1f} > -DI {adx_n:.1f}",
                        "short": f"ADX {adx_val:.1f} — strong trend, bulls in control",
                        "explanation": (
                            "ADX is above 25 and +DI is above -DI, confirming a strong uptrend with "
                            "bullish directional momentum. ADX measures trend strength regardless of "
                            "direction — above 25 means a tradeable trend exists and pullbacks should "
                            "be bought rather than faded. The +DI/-DI comparison tells you which side "
                            "currently controls the trend."
                        ),
                        "action": "Trade pullbacks to EMA9/EMA21 as long entries. Avoid countertrend shorts in a high-ADX environment.",
                    })
                else:
                    signals.append({
                        "type": "Strong Downtrend (ADX)",
                        "icon": "▶", "bullish": False,
                        "value": f"ADX {adx_val:.1f} | -DI {adx_n:.1f} > +DI {adx_p:.1f}",
                        "short": f"ADX {adx_val:.1f} — strong trend, bears in control",
                        "explanation": (
                            "ADX is above 25 and -DI is above +DI, confirming a strong downtrend. "
                            "ADX readings above 25 signal a trending environment where breakout trades "
                            "and trend-following work well. Trying to catch bottoms against a high-ADX "
                            "downtrend is low-probability — bearish momentum is in control."
                        ),
                        "action": "Avoid long entries. Rallies to overhead EMAs or SMAs can be short entries with tight stops.",
                    })
            elif adx_val < 20:
                signals.append({
                    "type": "Weak Trend / Ranging (ADX)",
                    "icon": "↔", "bullish": None,
                    "value": f"ADX {adx_val:.1f} — no clear trend",
                    "short": f"ADX {adx_val:.1f} — range-bound market",
                    "explanation": (
                        "ADX is below 20, indicating a weak or absent trend — the market is "
                        "range-bound. In this environment, breakout trades fail frequently and "
                        "mean-reversion strategies (fade extremes, buy lows, sell highs) work best. "
                        "Avoid trend-following entries until ADX rises above 25. "
                        "Bollinger Band touches and oscillator extremes are more reliable here."
                    ),
                    "action": "Trade the range: buy near support, sell near resistance. Do not chase breakouts until ADX confirms.",
                })

    # ── Volume Spike ─────────────────────────────────────────────────────────
    avg_vol = volume.rolling(20).mean()
    curr_vol = _safe_float(volume.iloc[-1])
    avg_vol_val = _safe_float(avg_vol.iloc[-1])

    if curr_vol is not None and avg_vol_val is not None and avg_vol_val > 0:
        vol_ratio = curr_vol / avg_vol_val
        if vol_ratio >= 2.0:
            price_up = (_safe_float(close.iloc[-1]) or 0) >= (_safe_float(close.iloc[-2]) or 0)
            signals.append({
                "type": "Volume Spike",
                "icon": "↑" if price_up else "↓",
                "bullish": price_up,
                "value": f"{vol_ratio:.1f}x average volume",
                "short": f"Volume {vol_ratio:.1f}x above normal",
                "explanation": (
                    f"Today's volume is {vol_ratio:.1f}x the 20-day average. "
                    + (
                        "High volume on an up day = strong buyer conviction. Moves with volume are "
                        "more likely to continue. Institutions leave footprints through volume."
                        if price_up else
                        "High volume on a down day = aggressive selling or panic. This can signal "
                        "capitulation (the final flush before a reversal) or the start of a breakdown."
                    )
                ),
                "action": (
                    "Volume-backed breakouts are higher probability. Enter on retest of the breakout level."
                    if price_up else
                    "Watch for stabilization — if volume dries up and price holds, a bounce may form."
                ),
            })

    # ── OBV Trend ────────────────────────────────────────────────────────────
    if len(close) > 20:
        obv_series = (volume * close.diff().apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))).cumsum()
        df["obv"] = obv_series
        obv_sma = obv_series.rolling(20).mean()

        obv_curr = _safe_float(obv_series.iloc[-1])
        obv_ma   = _safe_float(obv_sma.iloc[-1])
        # Use slope over last 5 bars for divergence detection
        obv_5_ago   = _safe_float(obv_series.iloc[-6]) if len(obv_series) >= 6 else None
        price_5_ago = _safe_float(close.iloc[-6])      if len(close) >= 6    else None

        if all(v is not None for v in [obv_curr, obv_5_ago, price_5_ago, current_price]):
            obv_rising   = obv_curr > obv_5_ago
            price_rising = current_price > price_5_ago

            if obv_rising and not price_rising:
                signals.append({
                    "type": "OBV Bullish Divergence",
                    "icon": "↑", "bullish": True,
                    "value": f"OBV rising while price is flat/declining",
                    "short": "OBV leading price higher (bullish divergence)",
                    "explanation": (
                        "On-Balance Volume (OBV) is rising while price is flat or declining — a "
                        "classic bullish divergence. OBV accumulates volume on up-days and subtracts "
                        "it on down-days; when OBV leads price, institutions are quietly accumulating "
                        "shares without moving price yet. This divergence often precedes a price "
                        "breakout as smart money positions are absorbed."
                    ),
                    "action": "Watch for a price breakout above recent resistance as a confirmation entry. OBV is your early warning.",
                })
            elif not obv_rising and price_rising:
                signals.append({
                    "type": "OBV Bearish Divergence",
                    "icon": "↓", "bullish": False,
                    "value": f"OBV declining while price is flat/rising",
                    "short": "OBV diverging lower (bearish divergence)",
                    "explanation": (
                        "On-Balance Volume (OBV) is falling while price is flat or rising — a "
                        "bearish divergence. OBV tracks cumulative buying and selling pressure; "
                        "when it trends lower as price holds up, institutions are quietly distributing "
                        "shares into strength. This is an early warning that the current price level "
                        "may not be sustainable and a reversal could follow."
                    ),
                    "action": "Tighten stops on long positions. A break below recent support on rising OBV decline confirms the distribution.",
                })
            elif obv_curr is not None and obv_ma is not None and obv_curr > obv_ma and price_rising:
                signals.append({
                    "type": "OBV Bullish Confirmation",
                    "icon": "↑", "bullish": True,
                    "value": f"OBV above its 20-bar MA with rising price",
                    "short": "OBV confirms uptrend",
                    "explanation": (
                        "OBV is above its 20-bar moving average and price is also rising — volume "
                        "is confirming the uptrend. When both price and OBV trend together, the move "
                        "has conviction behind it. OBV above its MA means buying pressure has been "
                        "consistently stronger than selling pressure over the past month."
                    ),
                    "action": "Uptrend is volume-confirmed. Hold longs and buy pullbacks to EMA9/EMA21 while OBV stays above its MA.",
                })

    # ── Bollinger Bands ───────────────────────────────────────────────────────
    if _TA_AVAILABLE:
        bb = ta.volatility.BollingerBands(close=close, window=20, window_dev=2)
        bb_upper = bb.bollinger_hband()
        bb_lower = bb.bollinger_lband()
        bb_width = bb.bollinger_wband()
        df["bb_upper"] = bb_upper
        df["bb_lower"] = bb_lower
        df["bb_width"] = bb_width

        bbu = _safe_float(bb_upper.iloc[-1])
        bbl = _safe_float(bb_lower.iloc[-1])
        bbw_curr = _safe_float(bb_width.iloc[-1])
        bbw_avg = _safe_float(bb_width.rolling(50).mean().iloc[-1]) if len(bb_width) > 50 else None

        if bbu is not None and bbl is not None and current_price is not None:
            band_range = bbu - bbl
            if band_range > 0:
                pct = (current_price - bbl) / band_range
                if pct >= 0.95:
                    signals.append({
                        "type": "At Upper Bollinger Band",
                        "icon": "↓", "bullish": False,
                        "value": f"Price ${current_price:.2f} near upper band ${bbu:.2f}",
                        "short": "Touching upper Bollinger Band",
                        "explanation": (
                            "Price is at the upper Bollinger Band — 2 standard deviations above "
                            "the 20-day average. The stock is statistically extended. In a strong "
                            "trend, price can 'walk' this band; in ranges, it often reverses here."
                        ),
                        "action": "Don't short on this alone. Look for a bearish reversal candle at this level to confirm.",
                    })
                elif pct <= 0.05:
                    signals.append({
                        "type": "At Lower Bollinger Band",
                        "icon": "↑", "bullish": True,
                        "value": f"Price ${current_price:.2f} near lower band ${bbl:.2f}",
                        "short": "Touching lower Bollinger Band",
                        "explanation": (
                            "Price is at the lower Bollinger Band — oversold relative to its "
                            "recent range. Mean-reversion traders target a bounce back to the "
                            "middle band (SMA20). This is a setup, not a trigger."
                        ),
                        "action": f"Target SMA20 (${s20:.2f}) for a bounce. Stop loss below the band touch." if s20 else
                                  "Target the SMA20 (middle band) for a bounce trade.",
                    })

            if bbw_curr is not None and bbw_avg is not None and bbw_avg > 0:
                if bbw_curr < bbw_avg * 0.5:
                    signals.append({
                        "type": "Bollinger Squeeze",
                        "icon": "⚡", "bullish": None,
                        "value": f"Band width compressed ({bbw_curr:.2f} vs avg {bbw_avg:.2f})",
                        "short": "Volatility squeeze — breakout incoming",
                        "explanation": (
                            "The bands are in a tight squeeze — volatility is at a historically low level. "
                            "This is neutral by itself, but low volatility historically precedes explosive moves. "
                            "The squeeze does NOT tell you direction — you need another signal for that."
                        ),
                        "action": "Set price alerts above the upper band and below the lower band. Trade the breakout when it comes.",
                    })

    # ── ATR Volatility State ──────────────────────────────────────────────────
    if _TA_AVAILABLE and len(close) > 20:
        atr_series = ta.volatility.AverageTrueRange(high=high, low=low, close=close, window=14).average_true_range()
        df["atr14"] = atr_series
        atr_val = _safe_float(atr_series.iloc[-1])
        atr_avg = _safe_float(atr_series.rolling(50).mean().iloc[-1]) if len(atr_series) > 50 else None
        atr_pct = (atr_val / current_price * 100) if (atr_val and current_price) else None

        if atr_val is not None and atr_avg is not None and atr_avg > 0:
            atr_val_str = f"ATR ${atr_val:.2f}" + (f" ({atr_pct:.1f}% of price)" if atr_pct else "")
            if atr_val > atr_avg * 1.4:
                signals.append({
                    "type": "High Volatility (ATR)",
                    "icon": "⚡", "bullish": None,
                    "value": atr_val_str + f" vs 50-bar avg ${atr_avg:.2f}",
                    "short": "ATR elevated — wide stops required",
                    "explanation": (
                        "The 14-bar ATR is more than 40% above its 50-bar average — volatility is "
                        "expanded. ATR measures the average daily price range including gaps, making "
                        "it the standard tool for stop placement. Expanding ATR indicates momentum "
                        "and larger intraday swings; use 1.5-2× ATR for stop distances to avoid being "
                        "shaken out by normal price noise."
                    ),
                    "action": f"Widen stops to at least 1.5× ATR (${atr_val * 1.5:.2f} from entry). Reduce position size to compensate.",
                })
            elif atr_val < atr_avg * 0.6:
                signals.append({
                    "type": "Low Volatility Setup (ATR)",
                    "icon": "⚡", "bullish": None,
                    "value": atr_val_str + f" vs 50-bar avg ${atr_avg:.2f}",
                    "short": "ATR compressed — breakout watch",
                    "explanation": (
                        "The 14-bar ATR is more than 40% below its 50-bar average — volatility is "
                        "contracting. ATR contraction is the hallmark of a coil or squeeze before a "
                        "significant move. Breakouts from low-ATR environments often travel quickly "
                        "because stops are tight and momentum accelerates. This pairs well with a "
                        "Bollinger Squeeze signal."
                    ),
                    "action": f"Watch for a directional breakout. Place alerts above resistance and below support. Expected move could be 2-3× current ATR (${atr_val * 2:.2f}–${atr_val * 3:.2f}).",
                })

    # ── Pivot Support / Resistance ────────────────────────────────────────────
    if len(df) > 12 and current_price is not None:
        window = 5
        pivot_highs, pivot_lows = [], []
        high_arr = high.values
        low_arr = low.values

        for i in range(window, len(df) - window):
            h_val = high_arr[i]
            l_val = low_arr[i]
            if h_val == max(high_arr[i - window: i + window + 1]):
                pivot_highs.append(float(h_val))
            if l_val == min(low_arr[i - window: i + window + 1]):
                pivot_lows.append(float(l_val))

        # Nearest resistance above
        res_levels = sorted(set(p for p in pivot_highs if p > current_price * 1.005))
        if res_levels:
            nearest_r = res_levels[0]
            pct_r = (nearest_r - current_price) / current_price * 100
            if pct_r < 6:
                signals.append({
                    "type": "Resistance Nearby",
                    "icon": "⚠", "bullish": False,
                    "value": f"${nearest_r:.2f} ({pct_r:.1f}% above)",
                    "short": f"Resistance at ${nearest_r:.2f}",
                    "explanation": (
                        f"A pivot high (resistance) sits at ${nearest_r:.2f}, just {pct_r:.1f}% above. "
                        "This is where sellers previously overwhelmed buyers. Price approaching this "
                        "level needs strong volume to break through, otherwise expect a rejection."
                    ),
                    "action": f"Don't buy right before ${nearest_r:.2f}. Either wait for a confirmed breakout or short the rejection.",
                })

        # Nearest support below
        sup_levels = sorted(set(p for p in pivot_lows if p < current_price * 0.995), reverse=True)
        if sup_levels:
            nearest_s = sup_levels[0]
            pct_s = (current_price - nearest_s) / current_price * 100
            if pct_s < 6:
                signals.append({
                    "type": "Support Nearby",
                    "icon": "↑", "bullish": True,
                    "value": f"${nearest_s:.2f} ({pct_s:.1f}% below)",
                    "short": f"Support at ${nearest_s:.2f}",
                    "explanation": (
                        f"A pivot low (support) sits at ${nearest_s:.2f}, just {pct_s:.1f}% below. "
                        "This is where buyers previously stepped in strongly. On a pullback to this "
                        "level, watch for bullish candles as a buy signal."
                    ),
                    "action": f"${nearest_s:.2f} is your buy zone on pullbacks. Stop loss below this level.",
                })

    # ── Candlestick Patterns (last candle) ────────────────────────────────────
    if len(df) >= 2:
        o = _safe_float(df["Open"].iloc[-1])
        h_c = _safe_float(df["High"].iloc[-1])
        l_c = _safe_float(df["Low"].iloc[-1])
        c_v = _safe_float(df["Close"].iloc[-1])
        prev_o = _safe_float(df["Open"].iloc[-2])
        prev_c = _safe_float(df["Close"].iloc[-2])

        if all(v is not None for v in [o, h_c, l_c, c_v, prev_o, prev_c]):
            body = abs(c_v - o)
            total_range = (h_c - l_c) if h_c > l_c else 0.001
            lower_wick = min(o, c_v) - l_c
            upper_wick = h_c - max(o, c_v)

            # Hammer
            if lower_wick > body * 2 and upper_wick < body * 0.5 and body < total_range * 0.4:
                signals.append({
                    "type": "Hammer",
                    "icon": "↑", "bullish": True,
                    "value": f"Lower wick {lower_wick:.2f}, body {body:.2f}",
                    "short": "Hammer candle (last bar)",
                    "explanation": (
                        "The last bar is a hammer — small body near the top with a long lower wick. "
                        "Sellers pushed price down hard, but buyers rejected the lows and closed near "
                        "the high. This is a bullish reversal signal, strongest after a downtrend."
                    ),
                    "action": "Buy above the hammer high. Stop below the hammer low. Volume confirmation helps.",
                })

            # Shooting Star
            elif upper_wick > body * 2 and lower_wick < body * 0.5 and body < total_range * 0.4:
                signals.append({
                    "type": "Shooting Star",
                    "icon": "↓", "bullish": False,
                    "value": f"Upper wick {upper_wick:.2f}, body {body:.2f}",
                    "short": "Shooting star (last bar)",
                    "explanation": (
                        "The last bar is a shooting star — small body near the bottom with a long upper wick. "
                        "Buyers pushed price up hard, but sellers rejected the highs before close. "
                        "This is a bearish reversal signal, strongest after an uptrend."
                    ),
                    "action": "Short below the shooting star low. Stop above the wick high.",
                })

            # Bullish Engulfing
            if prev_c < prev_o and c_v > o:  # prev red, current green
                if c_v >= prev_o and o <= prev_c:  # full engulf
                    signals.append({
                        "type": "Bullish Engulfing",
                        "icon": "↑", "bullish": True,
                        "value": "Green candle fully engulfed prior red",
                        "short": "Bullish engulfing (last 2 bars)",
                        "explanation": (
                            "A green candle just fully engulfed a previous red candle. Buyers overwhelmed "
                            "sellers completely — this is one of the strongest two-candle reversal patterns. "
                            "Volume on the engulfing candle should be higher for the signal to be reliable."
                        ),
                        "action": "Buy above the engulfing candle high. Stop below the engulfing candle low.",
                    })

            # Bearish Engulfing
            elif prev_c > prev_o and c_v < o:  # prev green, current red
                if c_v <= prev_o and o >= prev_c:  # full engulf
                    signals.append({
                        "type": "Bearish Engulfing",
                        "icon": "↓", "bullish": False,
                        "value": "Red candle fully engulfed prior green",
                        "short": "Bearish engulfing (last 2 bars)",
                        "explanation": (
                            "A red candle just fully engulfed a previous green candle. Sellers overwhelmed "
                            "buyers completely. This is a strong two-candle reversal signal, especially "
                            "at resistance levels."
                        ),
                        "action": "Short below the engulfing candle low. Stop above the engulfing candle high.",
                    })

            # Doji — open ≈ close, signals indecision
            if body < total_range * 0.1 and total_range > 0:
                signals.append({
                    "type": "Doji",
                    "icon": "↔", "bullish": None,
                    "value": f"Body ${body:.2f} vs range ${total_range:.2f} (indecision)",
                    "short": "Doji candle — neither bulls nor bears won",
                    "explanation": (
                        "A Doji forms when open and close are nearly identical — neither bulls nor "
                        "bears won the session. After a strong trend, a Doji signals exhaustion and "
                        "a potential reversal. It requires a follow-through candle to confirm direction. "
                        "Dragonfly Doji (long lower wick) is bullish at support; Gravestone Doji "
                        "(long upper wick) is bearish at resistance."
                    ),
                    "action": "Wait for the next candle to confirm direction before entering. Doji alone is not an entry signal.",
                })

    # ── Morning Star / Evening Star (3-bar patterns) ──────────────────────────
    if len(df) >= 3:
        o1 = _safe_float(df["Open"].iloc[-3])
        c1 = _safe_float(df["Close"].iloc[-3])
        o2 = _safe_float(df["Open"].iloc[-2])
        c2 = _safe_float(df["Close"].iloc[-2])
        o3 = _safe_float(df["Open"].iloc[-1])
        c3 = _safe_float(df["Close"].iloc[-1])

        if all(v is not None for v in [o1, c1, o2, c2, o3, c3]):
            body1 = abs(c1 - o1)
            body2 = abs(c2 - o2)
            body3 = abs(c3 - o3)
            mid1  = (o1 + c1) / 2.0

            # Morning Star: bar1 red, bar2 small body, bar3 green closes above midpoint of bar1
            if c1 < o1 and body2 < body1 * 0.35 and c3 > o3 and c3 > mid1:
                signals.append({
                    "type": "Morning Star",
                    "icon": "↑", "bullish": True,
                    "value": f"3-bar reversal: red → doji → green (closed above bar1 midpoint ${mid1:.2f})",
                    "short": "Morning Star — 3-candle bullish reversal",
                    "explanation": (
                        "A Morning Star pattern has formed: a red candle, a small-bodied middle "
                        "candle showing indecision, and a green candle that closes above the midpoint "
                        "of the first bar. This is one of the highest-probability bullish reversal "
                        "signals in Japanese candlestick analysis. The gap or small middle candle "
                        "shows a transition of control from sellers to buyers."
                    ),
                    "action": f"Enter long above the third candle's high. Stop below the pattern low. Target: at least 1:2 risk/reward.",
                })

            # Evening Star: bar1 green, bar2 small body, bar3 red closes below midpoint of bar1
            elif c1 > o1 and body2 < body1 * 0.35 and c3 < o3 and c3 < mid1:
                signals.append({
                    "type": "Evening Star",
                    "icon": "↓", "bullish": False,
                    "value": f"3-bar reversal: green → doji → red (closed below bar1 midpoint ${mid1:.2f})",
                    "short": "Evening Star — 3-candle bearish reversal",
                    "explanation": (
                        "An Evening Star pattern has formed: a green candle, a small-bodied middle "
                        "candle showing hesitation, and a red candle that closes below the midpoint "
                        "of the first bar. This is among the highest-probability bearish reversal "
                        "signals in Japanese candlestick analysis. The transition candle shows "
                        "bulls losing control before sellers take over completely."
                    ),
                    "action": f"Enter short below the third candle's low. Stop above the pattern high. This pattern is strongest at resistance levels.",
                })

    # ── Three White Soldiers / Three Black Crows ──────────────────────────────
    if len(df) >= 3:
        tw_o1 = _safe_float(df["Open"].iloc[-3])
        tw_c1 = _safe_float(df["Close"].iloc[-3])
        tw_o2 = _safe_float(df["Open"].iloc[-2])
        tw_c2 = _safe_float(df["Close"].iloc[-2])
        tw_o3 = _safe_float(df["Open"].iloc[-1])
        tw_c3 = _safe_float(df["Close"].iloc[-1])

        if all(v is not None for v in [tw_o1, tw_c1, tw_o2, tw_c2, tw_o3, tw_c3]):
            # Three White Soldiers: 3 consecutive green candles, each closing higher
            if (tw_c1 > tw_o1 and tw_c2 > tw_o2 and tw_c3 > tw_o3 and
                    tw_c2 > tw_c1 and tw_c3 > tw_c2):
                signals.append({
                    "type": "Three White Soldiers",
                    "icon": "↑", "bullish": True,
                    "value": f"3 consecutive green closes: ${tw_c1:.2f} → ${tw_c2:.2f} → ${tw_c3:.2f}",
                    "short": "Three White Soldiers — strong bullish momentum",
                    "explanation": (
                        "Three consecutive green candles, each closing higher than the last — a "
                        "powerful continuation or breakout confirmation pattern. Three White Soldiers "
                        "after a downtrend signals institutional buying stepping in aggressively. "
                        "The pattern is strongest when each candle opens within the prior body and "
                        "closes near its high. Shorter bodies on the third candle (Advance Block) "
                        "weaken the signal and may indicate exhaustion."
                    ),
                    "action": "Strong momentum signal. Look for pullbacks to the first soldier's high as a continuation entry.",
                })

            # Three Black Crows: 3 consecutive red candles, each closing lower
            elif (tw_c1 < tw_o1 and tw_c2 < tw_o2 and tw_c3 < tw_o3 and
                    tw_c2 < tw_c1 and tw_c3 < tw_c2):
                signals.append({
                    "type": "Three Black Crows",
                    "icon": "↓", "bullish": False,
                    "value": f"3 consecutive red closes: ${tw_c1:.2f} → ${tw_c2:.2f} → ${tw_c3:.2f}",
                    "short": "Three Black Crows — strong bearish momentum",
                    "explanation": (
                        "Three consecutive red candles, each closing lower than the last — a "
                        "powerful bearish continuation or distribution pattern. Three Black Crows "
                        "after an uptrend signals aggressive institutional selling. This pattern "
                        "carries significant weight when the candles have large bodies and close "
                        "near their lows. Shorter bodies on the third candle may indicate "
                        "deceleration of selling."
                    ),
                    "action": "Bearish momentum confirmed. Avoid new longs. Rallies to the first crow's low can be short entry points.",
                })

    return {
        "signals": signals,
        "df": df,
        "current_price": current_price,
        "error": None,
    }
