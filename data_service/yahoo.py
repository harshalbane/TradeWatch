import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd
import yfinance as yf
from curl_cffi.requests.exceptions import RequestException
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, FiniteFloat
from yfinance.exceptions import YFException, YFTickerMissingError

from data_service.bars import Bar, bar_file, normalize_instrument, stored_mics, write_bars

router = APIRouter(prefix="/internal")
logger = logging.getLogger(__name__)
eastern = ZoneInfo("America/New_York")
MIC_BY_YAHOO_EXCHANGE = {
    "NMS": "XNGS", "NGM": "XNMS", "NCM": "XNCM", "NYQ": "XNYS", "PCX": "ARCX", "ASE": "XASE", "BTS": "BATS",
}
# Yahoo can revise the closing candles for a while after the bell.
SETTLE_TIME = timedelta(minutes=20)
calendar = xcals.get_calendar("XNYS")


class MinuteBar(BaseModel):
    time: int
    open: FiniteFloat
    high: FiniteFloat
    low: FiniteFloat
    close: FiniteFloat
    volume: int


class MinuteSession(BaseModel):
    mic: str
    name: str | None
    exchange: str | None
    sessionDate: date
    currency: str
    prevClose: FiniteFloat | None
    candles: list[MinuteBar]


class History(BaseModel):
    mic: str
    through: date | None


class MarketSession(BaseModel):
    sessionDate: date
    completedSession: date
    isMarketOpen: bool
    isSettled: bool
    closesAt: datetime


def market_session(now: datetime) -> MarketSession:
    day = pd.Timestamp(now.astimezone(eastern).date())
    session = calendar.date_to_session(day, direction="previous")
    if now < calendar.session_open(session):
        session = calendar.previous_session(session)
    close = calendar.session_close(session)
    settled = now >= close + SETTLE_TIME
    completed = session if settled else calendar.previous_session(session)
    return MarketSession(sessionDate=session.date(), completedSession=completed.date(),
                         isMarketOpen=now < close, isSettled=settled, closesAt=close.to_pydatetime())


@router.get("/us-market-session")
def us_market_session() -> MarketSession:
    return market_session(datetime.now(eastern))


def parse_request(ticker: str, mic: str | None) -> tuple[str, str | None]:
    try:
        ticker, checked = normalize_instrument(ticker, mic or "XNYS")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if mic is None:
        return ticker, None
    if checked not in MIC_BY_YAHOO_EXCHANGE.values():
        raise HTTPException(status_code=422, detail=f"Live data covers US exchanges only, not {checked}.")
    return ticker, checked


def fetch(ticker: str, mic: str | None, **query: str | bool) -> tuple[pd.DataFrame, dict, str]:
    """Load Yahoo candles and identify the listing exchange from the same response."""
    try:
        stock = yf.Ticker(ticker.replace(".", "-"))
        frame = stock.history(auto_adjust=False, timeout=8, raise_errors=True, **query)
        metadata = stock.history_metadata if not frame.empty else {}
    except YFTickerMissingError as exc:
        raise HTTPException(status_code=404, detail=f"Yahoo has no data for {ticker}.") from exc
    except (YFException, RequestException, ValueError, KeyError) as exc:
        logger.warning("Yahoo request failed for %s (%s).", ticker, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Yahoo is unavailable right now.") from exc

    frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
    if frame.empty:
        raise HTTPException(status_code=404, detail=f"Yahoo has no data for {ticker}.")
    listed = MIC_BY_YAHOO_EXCHANGE.get(metadata.get("exchangeName"))
    if listed is None:
        raise HTTPException(status_code=404, detail=f"{ticker} is not listed on a supported US exchange.")
    if mic not in (None, listed):
        raise HTTPException(status_code=404, detail=f"{ticker} is listed on {listed}, not {mic}.")
    return frame, metadata, listed


@router.get("/intraday/{ticker}")
def intraday(ticker: str, mic: str | None = None) -> MinuteSession:
    ticker, mic = parse_request(ticker, mic)
    frame, metadata, listed = fetch(ticker, mic, period="1d", interval="1m", prepost=False)
    currency = metadata.get("currency")
    if not currency:
        raise HTTPException(status_code=502, detail="Yahoo did not report a currency.")
    days = frame.index.tz_convert(eastern).date
    frame = frame[days == days[-1]]
    return MinuteSession(
        mic=listed,
        name=metadata.get("longName") or metadata.get("shortName"),
        exchange=metadata.get("fullExchangeName"),
        sessionDate=days[-1],
        currency=currency,
        prevClose=metadata.get("chartPreviousClose"),
        candles=[
            MinuteBar(time=int(row.Index.timestamp()), open=row.Open, high=row.High, low=row.Low, close=row.Close,
                      volume=0 if pd.isna(row.Volume) else int(row.Volume))
            for row in frame.itertuples()
        ],
    )


@router.post("/history/{ticker}")
def refresh_history(ticker: str, mic: str | None = None) -> History:
    """Store Yahoo's completed daily bars so /bars and /signals can serve them."""
    ticker, mic = parse_request(ticker, mic)
    try:
        frame, _, listed = fetch(ticker, mic, period="2y", interval="1d")
    except HTTPException as exc:
        known = [mic] if mic else stored_mics(ticker)
        if exc.status_code == 502 and len(known) == 1:
            return History(mic=known[0], through=None)
        raise
    completed = market_session(datetime.now(eastern)).completedSession
    bars = [
        Bar(date=row.Index.date(), open=row.Open, high=row.High, low=row.Low, close=row.Close,
            volume=0 if pd.isna(row.Volume) else int(row.Volume))
        for row in frame.itertuples()
        if row.Index.date() <= completed
    ]
    if not bars:
        raise HTTPException(status_code=404, detail=f"{ticker} has no completed trading days yet.")
    try:
        write_bars(bar_file(ticker, listed), bars)
    except OSError as exc:
        logger.exception("Could not store daily bars for %s on %s.", ticker, listed)
        raise HTTPException(status_code=503, detail="Daily bars could not be stored.") from exc
    return History(mic=listed, through=bars[-1].date)
