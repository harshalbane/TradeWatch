import logging
from typing import Literal

import duckdb
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, FiniteFloat, ValidationError

from analysis.pattern_detector import detect_signals_from_bars
from data_service.bars import Bar, bar_file, read_bars
from data_service.yahoo import router as yahoo_router

app = FastAPI(title="TradeWatch Data Service")
app.include_router(yahoo_router)
logger = logging.getLogger(__name__)
PERIOD_MONTHS = {"1mo": 1, "3mo": 3, "6mo": 6, "1y": 12}
Period = Literal["1mo", "3mo", "6mo", "1y"]


class Signal(BaseModel):
    type: str
    icon: str
    bullish: bool | None
    value: str
    short: str
    explanation: str
    action: str


class SignalsResponse(BaseModel):
    signals: list[Signal]
    currentPrice: FiniteFloat


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/bars/{ticker}")
def bars(
    ticker: str,
    period: Period = "3mo",
    interval: Literal["1d"] = "1d",
    mic: str = "XNGS",
) -> list[Bar]:
    return load_bars(ticker, period, mic)


def load_bars(ticker: str, period: Period, mic: str) -> list[Bar]:
    try:
        path = bar_file(ticker, mic)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        path.stat()
        result = read_bars(path, PERIOD_MONTHS[period])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="No stored bars for this ticker and exchange.") from exc
    except (OSError, duckdb.Error, ValidationError) as exc:
        logger.exception("Could not read stored bars: %s", path)
        raise HTTPException(status_code=503, detail="Stored bars could not be read.") from exc
    if not result:
        raise HTTPException(status_code=404, detail="No stored bars in the requested period.")
    return result


@app.get("/signals/{ticker}")
def signals(
    ticker: str,
    period: Period = "3mo",
    interval: Literal["1d"] = "1d",
    mic: str = "XNGS",
) -> SignalsResponse:
    stored = load_bars(ticker, period, mic)
    frame = pd.DataFrame(
        [(b.open, b.high, b.low, b.close, b.volume) for b in stored],
        columns=["Open", "High", "Low", "Close", "Volume"],
        index=pd.DatetimeIndex([b.date for b in stored]),
    )
    result = detect_signals_from_bars(frame)
    if result["error"] is not None:
        raise HTTPException(status_code=404, detail=result["error"])
    return SignalsResponse.model_validate({
        "signals": result["signals"],
        "currentPrice": result["current_price"],
    })
