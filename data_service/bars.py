import os
import re
from datetime import date as Date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import duckdb
from pydantic import BaseModel, Field, FiniteFloat


class Bar(BaseModel):
    date: Date
    open: FiniteFloat
    high: FiniteFloat
    low: FiniteFloat
    close: FiniteFloat
    volume: Annotated[int, Field(ge=0, le=2**63 - 1)]


def normalize_instrument(ticker: str, mic: str) -> tuple[str, str]:
    ticker, mic = ticker.upper(), mic.upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,23}", ticker):
        raise ValueError("Invalid ticker.")
    if not re.fullmatch(r"[A-Z0-9]{4}", mic):
        raise ValueError("MIC must be a four-character market identifier.")
    return ticker, mic


def bar_dir() -> Path:
    return Path(os.environ.get("TRADEWATCH_BAR_DIR", "market-bars"))


def bar_file(ticker: str, mic: str) -> Path:
    ticker, mic = normalize_instrument(ticker, mic)
    return bar_dir() / mic / f"{ticker}.parquet"


def stored_mics(ticker: str) -> list[str]:
    return [path.parent.name for path in bar_dir().glob(f"*/{ticker}.parquet")]


def write_bars(path: Path, bars: list[Bar]) -> None:
    if not bars or len({bar.date for bar in bars}) != len(bars):
        raise ValueError("Expected non-empty daily bars with unique dates.")

    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish a complete snapshot in one rename so concurrent reads never see a partial file.
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with duckdb.connect() as db:
            db.execute("""
                CREATE TABLE bars (
                    date DATE, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume BIGINT
                )
            """)
            db.executemany(
                "INSERT INTO bars VALUES (?, ?, ?, ?, ?, ?)",
                [(b.date, b.open, b.high, b.low, b.close, b.volume) for b in bars],
            )
            db.execute("COPY (SELECT * FROM bars ORDER BY date) TO ? (FORMAT PARQUET)", [str(staged)])
        staged.replace(path)


def read_bars(path: Path, months: int) -> list[Bar]:
    # A list of paths tells DuckDB to open the exact file rather than treat the path as a glob.
    with duckdb.connect() as db:
        rows = db.execute("""
            SELECT date, open, high, low, close, volume
            FROM read_parquet(?)
            WHERE date BETWEEN current_date - to_months(?) AND current_date
            ORDER BY date
        """, [[str(path)], months]).fetchall()
    return [
        Bar(date=day, open=open_, high=high, low=low, close=close, volume=volume)
        for day, open_, high, low, close, volume in rows
    ]
