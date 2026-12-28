from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, FiniteFloat

from data_service.bars import Bar
from data_service.research import router as research_router
from data_service.stored import Period, detect_signals, load_bars
from data_service.yahoo import router as yahoo_router

app = FastAPI(title="TradeWatch Data Service")
app.include_router(yahoo_router)
app.include_router(research_router)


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


@app.get("/signals/{ticker}")
def signals(
    ticker: str,
    period: Period = "3mo",
    interval: Literal["1d"] = "1d",
    mic: str = "XNGS",
) -> SignalsResponse:
    stored = load_bars(ticker, period, mic)
    result = detect_signals(stored)
    if result["error"] is not None:
        raise HTTPException(status_code=404, detail=result["error"])
    return SignalsResponse.model_validate({
        "signals": result["signals"],
        "currentPrice": result["current_price"],
    })
