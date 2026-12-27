import argparse
import os
from datetime import date as Date
from time import perf_counter

import duckdb
import httpx
from pydantic import BaseModel, Field, ValidationError

from data_service.bars import Bar, bar_file, normalize_instrument, write_bars


class TwelveDataBar(Bar):
    date: Date = Field(validation_alias="datetime")


class TwelveDataMeta(BaseModel):
    symbol: str
    mic_code: str
    interval: str


class TwelveDataSeries(BaseModel):
    meta: TwelveDataMeta
    values: list[TwelveDataBar] = Field(min_length=1)


def fetch_twelve_data_bars(ticker: str, mic: str, key: str) -> list[Bar]:
    try:
        response = httpx.get(
            "https://api.twelvedata.com/time_series",
            headers={"Authorization": f"apikey {key}"},
            params={"symbol": ticker, "mic_code": mic, "interval": "1day", "outputsize": 366},
            timeout=15.0,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ValueError(f"Twelve Data returned HTTP {exc.response.status_code}. Check access and quota.") from None
    except httpx.RequestError as exc:
        raise ValueError(f"Twelve Data request failed ({type(exc).__name__}).") from None

    try:
        payload = response.json()
    except ValueError:
        raise ValueError("Twelve Data returned a response that was not JSON.") from None
    if isinstance(payload, dict) and payload.get("status") == "error":
        code = payload.get("code")
        detail = f" (code {code})" if isinstance(code, int) else ""
        raise ValueError(f"Twelve Data rejected the request{detail}. Check symbol, venue, access and quota.")
    try:
        series = TwelveDataSeries.model_validate(payload)
    except ValidationError:
        raise ValueError("Twelve Data returned missing or invalid daily bars.") from None
    if (series.meta.symbol, series.meta.mic_code, series.meta.interval) != (ticker, mic, "1day"):
        raise ValueError("Twelve Data returned a different ticker, venue, or interval.")

    return list(series.values)


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh a local daily Parquet snapshot from Twelve Data.")
    parser.add_argument("ticker")
    parser.add_argument("--mic", required=True, help="Exact exchange MIC (e.g. XNGS for AAPL).")
    args = parser.parse_args()
    key = os.environ.get("TWELVE_DATA_API_KEY")
    if not key:
        parser.error("Set TWELVE_DATA_API_KEY locally. Use 'demo' for the public AAPL/XNGS sample.")

    try:
        ticker, mic = normalize_instrument(args.ticker, args.mic)
        started = perf_counter()
        bars = fetch_twelve_data_bars(ticker, mic, key)
        elapsed = perf_counter() - started
        path = bar_file(ticker, mic)
        write_bars(path, bars)
    except (ValueError, OSError, duckdb.Error) as exc:
        parser.exit(1, f"Import failed: {exc}\n")

    print(f"Saved {len(bars)} daily bars through {max(b.date for b in bars)} to {path} (fetch: {elapsed:.2f}s).")


if __name__ == "__main__":
    main()
