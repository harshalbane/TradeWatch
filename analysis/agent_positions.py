"""
MiroFish-inspired local multi-agent stance engine.

Builds a small swarm of strategy personas that vote bullish/bearish/neutral
from the latest technical signals, trend context, and news sentiment.
"""

from __future__ import annotations

from typing import Any


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _signal_scores(signals: list[dict]) -> dict[str, float]:
    bulls = 0.0
    bears = 0.0

    for sig in signals:
        signal_type = str(sig.get("type", "")).lower()
        bullish = sig.get("bullish")

        weight = 1.0
        if "golden cross" in signal_type or "death cross" in signal_type:
            weight = 1.8
        elif "macd" in signal_type or "uptrend" in signal_type or "downtrend" in signal_type:
            weight = 1.4
        elif "volume" in signal_type:
            weight = 1.2

        if bullish is True:
            bulls += weight
        elif bullish is False:
            bears += weight

    total = max(1.0, bulls + bears)
    edge = (bulls - bears) / total
    return {
        "bulls": bulls,
        "bears": bears,
        "edge": edge,
    }


def _news_scores(news_items: list[dict]) -> dict[str, float]:
    pos = 0.0
    neg = 0.0

    bullish_tokens = (
        "beats",
        "upgrade",
        "surge",
        "rally",
        "growth",
        "strong",
        "bullish",
    )
    bearish_tokens = (
        "misses",
        "downgrade",
        "drop",
        "selloff",
        "weak",
        "bearish",
        "lawsuit",
    )

    for article in news_items[:25]:
        sentiment = str(article.get("sentiment", "")).strip().lower()
        title = str(article.get("title", "")).lower()
        summary = str(article.get("summary", "")).lower()
        blob = f"{title} {summary}"

        if sentiment in ("positive", "bullish"):
            pos += 1.2
        elif sentiment in ("negative", "bearish"):
            neg += 1.2

        if any(token in blob for token in bullish_tokens):
            pos += 0.4
        if any(token in blob for token in bearish_tokens):
            neg += 0.4

    total = max(1.0, pos + neg)
    edge = (pos - neg) / total
    return {
        "pos": pos,
        "neg": neg,
        "edge": edge,
    }


def _trend_scores(stock_data: dict) -> dict[str, float]:
    price = _safe_float(stock_data.get("price"))
    sma20 = _safe_float(stock_data.get("sma20"))
    sma50 = _safe_float(stock_data.get("sma50"))
    sma200 = _safe_float(stock_data.get("sma200"))
    change_pct = _safe_float(stock_data.get("change_pct"))

    above20 = 1.0 if sma20 > 0 and price > sma20 else -1.0 if sma20 > 0 else 0.0
    above50 = 1.0 if sma50 > 0 and price > sma50 else -1.0 if sma50 > 0 else 0.0
    above200 = 1.0 if sma200 > 0 and price > sma200 else -1.0 if sma200 > 0 else 0.0

    trend_edge = (above20 * 0.4) + (above50 * 0.35) + (above200 * 0.25)
    momentum_edge = max(-1.0, min(1.0, change_pct / 5.0))

    return {
        "trend_edge": trend_edge,
        "momentum_edge": momentum_edge,
        "change_pct": change_pct,
        "price": price,
        "sma20": sma20,
        "sma50": sma50,
        "sma200": sma200,
    }


def _risk_scores(stock_data: dict) -> dict[str, float]:
    price = max(0.0001, _safe_float(stock_data.get("price"), 0.0))
    atr = max(0.0, _safe_float(stock_data.get("atr14"), 0.0))
    volume = max(0.0, _safe_float(stock_data.get("volume"), 0.0))
    avg_volume = max(0.0, _safe_float(stock_data.get("avg_volume"), 0.0))
    beta = _safe_float(stock_data.get("beta"), 1.0)

    atr_pct = (atr / price) if price > 0 else 0.0
    vol_ratio = (volume / avg_volume) if avg_volume > 0 else 1.0

    # Higher value means more risk/instability.
    instability = min(1.0, (atr_pct * 8.0) + (max(0.0, vol_ratio - 1.0) * 0.3) + (max(0.0, beta - 1.0) * 0.25))
    return {
        "atr_pct": atr_pct,
        "vol_ratio": vol_ratio,
        "beta": beta,
        "instability": instability,
    }


def _stance(score: float) -> str:
    if score >= 0.2:
        return "bullish"
    if score <= -0.2:
        return "bearish"
    return "neutral"


def _confidence(score: float) -> int:
    # Map absolute score [0..1+] to [45..95]
    base = 45 + int(min(1.0, abs(score)) * 50)
    return max(45, min(95, base))


def build_agent_positions(
    ticker: str,
    stock_data: dict,
    signals: list[dict],
    news_items: list[dict],
) -> dict:
    sig = _signal_scores(signals)
    nws = _news_scores(news_items)
    trd = _trend_scores(stock_data)
    rsk = _risk_scores(stock_data)

    trend_score = (trd["trend_edge"] * 0.6) + (sig["edge"] * 0.4)
    mean_rev_score = (-trd["momentum_edge"] * 0.5) + (sig["edge"] * 0.5)
    news_score = (nws["edge"] * 0.75) + (sig["edge"] * 0.25)
    risk_score = (trd["trend_edge"] * 0.35) + (nws["edge"] * 0.2) + (sig["edge"] * 0.45)

    vol_signal = 0.0
    for s in signals:
        st = str(s.get("type", "")).lower()
        if "volume" in st or "bollinger" in st:
            bull = s.get("bullish")
            if bull is True:
                vol_signal += 0.35
            elif bull is False:
                vol_signal -= 0.35
    vol_score = (vol_signal * 0.5) + (trd["momentum_edge"] * 0.2) + (sig["edge"] * 0.3)

    breakout_score = (trd["trend_edge"] * 0.45) + (sig["edge"] * 0.45) + ((rsk["vol_ratio"] - 1.0) * 0.15)
    structure_score = (trd["trend_edge"] * 0.7) + (sig["edge"] * 0.2) - (rsk["instability"] * 0.15)
    momentum_score = (trd["momentum_edge"] * 0.65) + (sig["edge"] * 0.35)
    scalp_score = (trd["momentum_edge"] * 0.45) + ((rsk["vol_ratio"] - 1.0) * 0.35) + (sig["edge"] * 0.2)
    event_score = (nws["edge"] * 0.8) + (trd["momentum_edge"] * 0.2)

    # Build price context string used in several reason fields
    px    = trd["price"]
    s20   = trd["sma20"]
    s50   = trd["sma50"]
    s200  = trd["sma200"]
    chg   = trd["change_pct"]
    atrp  = rsk["atr_pct"] * 100
    volr  = rsk["vol_ratio"]
    beta_ = rsk["beta"]
    inst  = rsk["instability"]

    def _ma_txt(p, s, label):
        if s <= 0:
            return f"{label} N/A"
        rel = "above" if p > s else "below"
        diff_pct = abs(p - s) / s * 100 if s > 0 else 0
        return f"{label} ${s:.2f} ({rel} by {diff_pct:.1f}%)"

    def _sig_summary():
        bull_types = [s.get("type","") for s in signals if s.get("bullish") is True][:3]
        bear_types = [s.get("type","") for s in signals if s.get("bullish") is False][:3]
        parts = []
        if bull_types:
            parts.append(f"Bull signals: {', '.join(bull_types)}")
        if bear_types:
            parts.append(f"Bear signals: {', '.join(bear_types)}")
        return "; ".join(parts) if parts else "No strong technical signals"

    def _news_summary():
        top = [a.get("title","")[:50] for a in news_items[:3] if a.get("title")]
        return "; ".join(top) if top else "No recent news"

    agents = [
        {
            "name": "Trend Follower",
            "horizon": "Swing (days-weeks)",
            "profile": "Prioritizes MA structure and direction continuation. Trades in the direction of the dominant trend defined by SMA20/50/200 alignment.",
            "score": trend_score,
            "reason": (
                f"Price ${px:.2f} ({chg:+.2f}% today). "
                f"{_ma_txt(px, s20, 'SMA20')}; {_ma_txt(px, s50, 'SMA50')}; {_ma_txt(px, s200, 'SMA200')}. "
                f"Trend edge {trd['trend_edge']:+.2f}. {_sig_summary()}."
            ),
        },
        {
            "name": "Mean Reversion",
            "horizon": "Short swing (1-5 days)",
            "profile": "Looks for overstretched moves and snap-back setups. Fades extreme momentum when price is far from mean.",
            "score": mean_rev_score,
            "reason": (
                f"Daily move {chg:+.2f}% → momentum edge {trd['momentum_edge']:+.2f}. "
                f"ATR {atrp:.2f}% of price suggests {'high' if atrp > 3 else 'moderate' if atrp > 1.5 else 'low'} volatility. "
                f"Reversal signal balance {sig['edge']:+.2f}. "
                f"{'Overextended — watching for reversal.' if abs(chg) > 3 else 'No clear overextension yet.'}"
            ),
        },
        {
            "name": "News Hawk",
            "horizon": "Event-driven (intraday-days)",
            "profile": "Weights catalysts and headline sentiment first. News edge dominates when signal is strong.",
            "score": news_score,
            "reason": (
                f"News edge {nws['edge']:+.2f}: {int(nws['pos'])} positive vs {int(nws['neg'])} negative cues from {len(news_items)} articles. "
                f"Top stories: {_news_summary()}."
            ),
        },
        {
            "name": "Risk Manager",
            "horizon": "Portfolio guardrail",
            "profile": "Favors controlled exposure and confirmation before committing size. Reduces position in high-instability environments.",
            "score": risk_score,
            "reason": (
                f"Risk composite {risk_score:+.2f}. "
                f"ATR {atrp:.2f}%/day, vol {volr:.2f}x avg, beta {beta_:.2f}, instability {inst:.2f}. "
                f"{'Elevated risk — reduce size.' if inst > 0.5 else 'Risk within normal range — normal sizing OK.'} "
                f"Trend {trd['trend_edge']:+.2f}, news {nws['edge']:+.2f}."
            ),
        },
        {
            "name": "Volatility Trader",
            "horizon": "Intraday-swing",
            "profile": "Responds to compression/expansion cycles and volume regime shifts. Targets breakouts from low-vol consolidations.",
            "score": vol_score,
            "reason": (
                f"Volume {volr:.2f}x average — {'elevated participation' if volr > 1.5 else 'normal flow' if volr > 0.8 else 'thin tape'}. "
                f"Vol/Bollinger signal {vol_signal:+.2f}. Momentum {trd['momentum_edge']:+.2f}. "
                f"ATR {atrp:.2f}% — {'wide bars, large moves expected' if atrp > 3 else 'normal range'}."
            ),
        },
        {
            "name": "Breakout Hunter",
            "horizon": "Intraday-2 days",
            "profile": "Targets price expansion through resistance/support with volume confirmation. Requires both structural edge and participation.",
            "score": breakout_score,
            "reason": (
                f"Breakout score {breakout_score:+.2f}. "
                f"Trend edge {trd['trend_edge']:+.2f}, tech signals {sig['edge']:+.2f}, vol {volr:.2f}x. "
                f"{_sig_summary()}. "
                f"{'Volume confirms breakout thesis.' if volr > 1.3 else 'Volume not yet confirming — wait for expansion.'}"
            ),
        },
        {
            "name": "Structure Guardian",
            "horizon": "Swing (days)",
            "profile": "Defends against trading against market structure. Avoids entries when MA stack is misaligned or instability is high.",
            "score": structure_score,
            "reason": (
                f"Structure score {structure_score:+.2f}. "
                f"MA alignment: {_ma_txt(px, s20, 'SMA20')}, {_ma_txt(px, s50, 'SMA50')}. "
                f"Instability {inst:.2f} ({'high — avoid size' if inst > 0.6 else 'manageable'}). "
                f"{'Trend stack intact — structure favorable.' if trd['trend_edge'] > 0.3 else 'Weak trend stack — caution.' if trd['trend_edge'] < -0.3 else 'Mixed MA alignment.'}"
            ),
        },
        {
            "name": "Momentum Chaser",
            "horizon": "Intraday",
            "profile": "Follows immediate directional acceleration. Enters on confirmed momentum and exits when rate of change fades.",
            "score": momentum_score,
            "reason": (
                f"Daily momentum {chg:+.2f}% → edge {trd['momentum_edge']:+.2f}. "
                f"Tech signal edge {sig['edge']:+.2f}. "
                f"{'Strong directional momentum — chase with tight stop.' if abs(trd['momentum_edge']) > 0.5 else 'Weak momentum — wait for acceleration before entry.'}"
            ),
        },
        {
            "name": "Liquidity Scout",
            "horizon": "Scalping",
            "profile": "Identifies high-probability scalp windows from volume spikes and momentum alignment. Exits quickly when edge fades.",
            "score": scalp_score,
            "reason": (
                f"Scalp score {scalp_score:+.2f}. "
                f"Vol {volr:.2f}x avg → {'good liquidity window' if volr > 1.2 else 'thin — wider spreads expected'}. "
                f"ATR {atrp:.2f}%/day → avg candle ~${px * atrp / 100:.2f}. "
                f"Momentum {trd['momentum_edge']:+.2f}. {'Scalp conditions favorable.' if volr > 1.1 and abs(trd['momentum_edge']) > 0.2 else 'Marginal scalp setup.'}"
            ),
        },
        {
            "name": "Catalyst Sniper",
            "horizon": "News windows",
            "profile": "Acts fast when narrative direction aligns with tape direction. Fades or amplifies based on news + price agreement.",
            "score": event_score,
            "reason": (
                f"Catalyst edge {nws['edge']:+.2f} (pos {int(nws['pos'])} / neg {int(nws['neg'])}). "
                f"Momentum {trd['momentum_edge']:+.2f}. "
                f"{'News and price aligned — strong catalyst setup.' if nws['edge'] * trd['momentum_edge'] > 0 else 'News and price diverging — conflicted setup, wait for resolution.'} "
                f"Top: {_news_summary()[:80]}."
            ),
        },
    ]

    bullish_votes = 0
    bearish_votes = 0
    neutral_votes = 0

    for agent in agents:
        score = float(agent["score"])
        stance = _stance(score)
        conf = _confidence(score)
        agent["stance"] = stance
        agent["confidence"] = conf
        # Build level-specific playbook using SMA levels
        support_level   = max(v for v in [s20, s50, s200] if 0 < v < px) if any(0 < v < px for v in [s20, s50, s200]) else (px * 0.98)
        resistance_level = min(v for v in [s20, s50, s200] if v > px) if any(v > px for v in [s20, s50, s200]) else (px * 1.02)
        stop_level = support_level * 0.995 if stance == "bullish" else resistance_level * 1.005
        if stance == "bullish":
            agent["playbook"] = (
                f"Entry: pullback toward ${support_level:.2f} support. "
                f"Target: ${resistance_level:.2f} resistance. "
                f"Stop: below ${stop_level:.2f} (SMA break)."
            )
        elif stance == "bearish":
            agent["playbook"] = (
                f"Entry: failed rally near ${resistance_level:.2f}. "
                f"Target: ${support_level:.2f} support. "
                f"Stop: above ${stop_level:.2f} (reclaim + hold)."
            )
        else:
            agent["playbook"] = (
                f"Wait: watch ${support_level:.2f} (support) and ${resistance_level:.2f} (resistance). "
                f"Enter on confirmed break/reclaim of either level."
            )
        if stance == "bullish":
            bullish_votes += 1
        elif stance == "bearish":
            bearish_votes += 1
        else:
            neutral_votes += 1

    avg_score = sum(float(a["score"]) for a in agents) / max(1, len(agents))
    consensus = _stance(avg_score)
    consensus_conf = _confidence(avg_score)

    if consensus == "bullish":
        guidance = "Bias long setups; prefer pullback entries with invalidation below support."
    elif consensus == "bearish":
        guidance = "Bias defensive/short setups; avoid chasing weak bounces into resistance."
    else:
        guidance = "Mixed board; wait for confirmation before directional exposure."

    top_signals = []
    for s in signals[:8]:
        top_signals.append({
            "type": str(s.get("type", "Signal")),
            "short": str(s.get("short", "")),
            "bullish": s.get("bullish"),
        })

    if consensus == "bullish":
        consensus_action = "Bias Buy"
    elif consensus == "bearish":
        consensus_action = "Bias Sell"
    else:
        consensus_action = "Wait"

    return {
        "ticker": ticker,
        "source": "local-swarm",
        "consensus": consensus,
        "consensus_action": consensus_action,
        "consensus_score": round(avg_score, 3),
        "consensus_confidence": consensus_conf,
        "votes": {
            "bullish": bullish_votes,
            "bearish": bearish_votes,
            "neutral": neutral_votes,
        },
        "summary": {
            "signal_bulls": round(sig["bulls"], 2),
            "signal_bears": round(sig["bears"], 2),
            "news_pos": round(nws["pos"], 2),
            "news_neg": round(nws["neg"], 2),
            "change_pct": round(trd["change_pct"], 2),
            "atr_pct": round(rsk["atr_pct"] * 100, 2),
            "vol_ratio": round(rsk["vol_ratio"], 2),
            "beta": round(rsk["beta"], 2),
            "instability": round(rsk["instability"], 2),
        },
        "guidance": guidance,
        "top_signals": top_signals,
        "agents": agents,
    }
