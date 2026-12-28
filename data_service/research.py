"""News, company statistics and rule-based agent positions, called only by the C# background worker."""

import logging
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import pandas as pd
import yfinance as yf
from curl_cffi.requests.exceptions import RequestException
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, FiniteFloat
from yfinance.exceptions import YFException

from analysis.agent_positions import build_agent_positions
from analysis.news import fetch_all_news
from data_service.bars import Bar
from data_service.stored import detect_signals, load_bars, to_frame
from data_service.yahoo import eastern, parse_request

router = APIRouter(prefix="/internal")
logger = logging.getLogger(__name__)
MAX_ARTICLES = 15
Stance = Literal["bullish", "bearish", "neutral"]


class Article(BaseModel):
    title: str
    summary: str
    source: str
    url: str
    publishedAt: datetime | None
    sentiment: str


class CompanyStats(BaseModel):
    sector: str | None
    industry: str | None
    marketCap: FiniteFloat | None
    pe: FiniteFloat | None
    forwardPe: FiniteFloat | None
    eps: FiniteFloat | None
    beta: FiniteFloat | None
    dividendYield: FiniteFloat | None
    volume: FiniteFloat | None
    averageVolume: FiniteFloat | None
    sma20: FiniteFloat | None
    sma50: FiniteFloat | None
    sma200: FiniteFloat | None
    atr14: FiniteFloat | None
    week52High: FiniteFloat | None
    week52Low: FiniteFloat | None


class AgentRequest(BaseModel):
    price: FiniteFloat
    changePct: FiniteFloat | None
    stats: CompanyStats | None
    news: list[Article]


class AgentPosition(BaseModel):
    name: str
    horizon: str
    profile: str
    stance: Stance
    confidence: int
    reason: str
    playbook: str


class AgentBoard(BaseModel):
    source: Literal["local"]
    consensus: Stance
    confidence: int
    bullish: int
    bearish: int
    neutral: int
    guidance: str
    agents: list[AgentPosition]


def number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if abs(result) != float("inf") and result == result else None


def technicals(bars: list[Bar]) -> dict[str, float | None]:
    """Levels from a year of stored bars. A level is None when there are too few bars for it."""
    frame = to_frame(bars)
    previous = frame["Close"].shift()
    true_range = pd.concat(
        [frame["High"] - frame["Low"], (frame["High"] - previous).abs(), (frame["Low"] - previous).abs()], axis=1
    ).max(axis=1)
    return {
        **{f"sma{n}": number(frame["Close"].rolling(n).mean().iloc[-1]) for n in (20, 50, 200)},
        "atr14": number(true_range.rolling(14).mean().iloc[-1]),
        "week52High": number(frame["High"].max()),
        "week52Low": number(frame["Low"].min()),
        "volume": number(frame["Volume"].iloc[-1]),
    }


@router.get("/news/{ticker}")
def news(ticker: str, company: str = "") -> list[Article]:
    ticker, _ = parse_request(ticker, None)
    articles = []
    for item in fetch_all_news(ticker.replace(".", "-"), company):
        url = item["url"]
        if urlsplit(url).scheme not in ("http", "https"):
            continue
        try:
            # The shared news module formats every source's date in US Eastern time.
            published = datetime.strptime(item["date"], "%Y-%m-%d %H:%M").replace(tzinfo=eastern)
        except ValueError:
            published = None
        articles.append(Article(title=item["title"], summary=item["summary"][:500], source=item["source"] or "Unknown",
                                url=url, publishedAt=published, sentiment=item["sentiment"] or ""))
    return articles[:MAX_ARTICLES]


@router.get("/stats/{ticker}")
def stats(ticker: str, mic: str) -> CompanyStats:
    ticker, listed = parse_request(ticker, mic)
    levels = technicals(load_bars(ticker, "1y", listed))
    try:
        info = yf.Ticker(ticker.replace(".", "-")).info
    except (YFException, RequestException, ValueError, KeyError) as exc:
        logger.warning("Yahoo company data failed for %s (%s).", ticker, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Yahoo company data is unavailable right now.") from exc
    return CompanyStats(
        sector=info.get("sector"),
        industry=info.get("industry"),
        marketCap=number(info.get("marketCap")),
        pe=number(info.get("trailingPE")),
        forwardPe=number(info.get("forwardPE")),
        eps=number(info.get("trailingEps")),
        beta=number(info.get("beta")) or number(info.get("beta3Year")),
        dividendYield=number(info.get("dividendYield")),
        averageVolume=number(info.get("averageVolume")),
        **levels,
    )


@router.post("/agents/{ticker}")
def agents(ticker: str, mic: str, request: AgentRequest) -> AgentBoard:
    """Score the rule-based personas from stored signals and the data the worker already fetched."""
    ticker, listed = parse_request(ticker, mic)
    detected = detect_signals(load_bars(ticker, "3mo", listed))
    if detected["error"] is not None:
        raise HTTPException(status_code=404, detail=detected["error"])
    company = request.stats
    board = build_agent_positions(
        ticker,
        {
            "price": request.price,
            "change_pct": request.changePct,
            "avg_volume": company and company.averageVolume,
            **({key: getattr(company, key) for key in ("sma20", "sma50", "sma200", "atr14", "volume", "beta")}
               if company else {}),
        },
        detected["signals"],
        [article.model_dump() for article in request.news],
    )
    return AgentBoard(
        source="local",
        consensus=board["consensus"],
        confidence=board["consensus_confidence"],
        guidance=board["guidance"],
        agents=board["agents"],
        **board["votes"],
    )
