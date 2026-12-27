import os
import unittest
from datetime import date, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_service.bars import Bar, bar_file, write_bars
from data_service.ingest import fetch_twelve_data_bars
from data_service.main import app


class BarsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        bar_dir = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"TRADEWATCH_BAR_DIR": bar_dir}))
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        )

    async def test_serves_only_requested_market_and_period_in_date_order(self) -> None:
        today = date.today()
        sample = {"open": 100, "high": 105, "low": 99, "close": 104, "volume": 123}
        write_bars(bar_file("ABC", "XNGS"), [
            Bar(date=today, **sample),
            Bar(date=today - timedelta(days=45), **sample),
            Bar(date=today - timedelta(days=1), **sample),
        ])
        write_bars(bar_file("ABC", "XTSE"), [
            Bar(date=today, **{**sample, "close": 102}),
        ])

        response = await self.client.get("/bars/abc?mic=xngs&period=1mo")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [
            {"date": (today - timedelta(days=1)).isoformat(), **sample},
            {"date": today.isoformat(), **sample},
        ])
        other_market = await self.client.get("/bars/ABC?mic=XTSE")
        self.assertEqual(other_market.json()[0]["close"], 102)

    async def test_reports_missing_stale_or_unreadable_data(self) -> None:
        self.assertEqual((await self.client.get("/bars/ABC")).status_code, 404)
        self.assertEqual((await self.client.get("/bars/ABC?interval=5m")).status_code, 422)
        path = bar_file("ABC", "XNGS")
        write_bars(path, [
            Bar(date=date(2000, 1, 3), open=100, high=105, low=99, close=104, volume=123),
        ])
        stale = await self.client.get("/bars/ABC")
        self.assertEqual(stale.status_code, 404)
        self.assertEqual(stale.json()["detail"], "No stored bars in the requested period.")
        path.write_text("not parquet")
        with self.assertLogs("data_service.main", level="ERROR"):
            self.assertEqual((await self.client.get("/bars/ABC")).status_code, 503)

    async def test_computes_signals_from_stored_bars_without_fetching(self) -> None:
        today = date.today()
        write_bars(bar_file("ABC", "XTSE"), [
            Bar(date=today - timedelta(days=44 - i), open=100 + i, high=102 + i,
                low=99 + i, close=101 + i, volume=1000)
            for i in range(45)
        ])

        with patch("analysis.pattern_detector.fetch_ohlcv", side_effect=AssertionError("Unexpected network fetch")):
            response = await self.client.get("/signals/abc?mic=xtse")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(set(payload), {"signals", "currentPrice"})
        self.assertEqual(payload["currentPrice"], 145)
        self.assertIn("RSI Overbought", {signal["type"] for signal in payload["signals"]})
        self.assertEqual((await self.client.get("/signals/ABC")).status_code, 404)

    async def test_signals_need_at_least_twenty_bars(self) -> None:
        write_bars(bar_file("ABC", "XNGS"), [
            Bar(date=date.today(), open=100, high=105, low=99, close=104, volume=123),
        ])
        response = await self.client.get("/signals/ABC")
        self.assertEqual(response.status_code, 404)
        self.assertIn("at least 20 bars", response.json()["detail"])

    def test_rejects_provider_response_for_wrong_exchange(self) -> None:
        request = httpx.Request("GET", "https://api.twelvedata.com/time_series")
        response = httpx.Response(200, request=request, json={
            "meta": {"symbol": "ABC", "mic_code": "XTSE", "interval": "1day"},
            "values": [{
                "datetime": "2026-01-02", "open": "100", "high": "105", "low": "99",
                "close": "104", "volume": "123",
            }],
        })
        with patch("data_service.ingest.httpx.get", return_value=response):
            with self.assertRaisesRegex(ValueError, "different ticker, venue, or interval"):
                fetch_twelve_data_bars("ABC", "XNGS", "test")
