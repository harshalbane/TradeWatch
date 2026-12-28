import logging
from typing import Any, Literal

import duckdb
import pandas as pd
from fastapi import HTTPException
from pydantic import ValidationError

from analysis.pattern_detector import detect_signals_from_bars
from data_service.bars import Bar, bar_file, read_bars

logger = logging.getLogger(__name__)
PERIOD_MONTHS = {"1mo": 1, "3mo": 3, "6mo": 6, "1y": 12}
Period = Literal["1mo", "3mo", "6mo", "1y"]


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


def to_frame(bars: list[Bar]) -> pd.DataFrame:
    return pd.DataFrame(
        [(b.open, b.high, b.low, b.close, b.volume) for b in bars],
        columns=["Open", "High", "Low", "Close", "Volume"],
        index=pd.DatetimeIndex([b.date for b in bars]),
    )


def detect_signals(bars: list[Bar]) -> dict[str, Any]:
    return detect_signals_from_bars(to_frame(bars))
