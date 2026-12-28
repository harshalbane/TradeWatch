import contextlib
import io
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import pandas as pd
import requests
from yfinance.exceptions import YFPricesMissingError, YFRateLimitError

from analysis import news
from data_service.bars import Bar, bar_file, write_bars
from data_service.ingest import fetch_twelve_data_bars
from data_service.main import app
from data_service.yahoo import market_session


class BarsTests(unittest.IsolatedAsyncioTestCase):
    def test_market_calendar_handles_early_close_holiday_and_preopen(self) -> None:
        wednesday, thursday, friday = date(2026, 11, 25), date(2026, 12, 24), date(2026, 11, 27)
        cases = [
            ("2026-11-27T17:59:00+00:00", friday, wednesday, True, False),
            ("2026-11-27T18:00:00+00:00", friday, wednesday, False, False),
            ("2026-11-27T18:20:00+00:00", friday, friday, False, True),
            ("2026-12-25T16:00:00+00:00", thursday, thursday, False, True),
            ("2026-12-28T14:29:00+00:00", thursday, thursday, False, True),
        ]
        for stamp, *expected in cases:
            with self.subTest(stamp=stamp):
                result = market_session(datetime.fromisoformat(stamp))
                self.assertEqual(
                    [result.sessionDate, result.completedSession, result.isMarketOpen, result.isSettled], expected
                )
        self.assertEqual(result.closesAt.isoformat(), "2026-12-24T18:00:00+00:00")

    async def asyncSetUp(self) -> None:
        bar_dir = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"TRADEWATCH_BAR_DIR": bar_dir}))
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost")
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
        with self.assertLogs("data_service.stored", level="ERROR"):
            self.assertEqual((await self.client.get("/bars/ABC")).status_code, 503)

    async def test_computes_signals_from_stored_bars_without_fetching(self) -> None:
        today = date.today()
        write_bars(bar_file("ABC", "XTSE"), [
            Bar(date=today - timedelta(days=44 - i), open=100 + i, high=102 + i,
                low=99 + i, close=101 + i, volume=1000)
            for i in range(45)
        ])

        with patch("yfinance.Ticker", side_effect=AssertionError("Unexpected network fetch")):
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

    async def test_intraday_detects_the_exchange_and_returns_only_the_latest_session(self) -> None:
        last = pd.Timestamp("2026-12-24 12:59", tz="America/New_York")
        frame = pd.DataFrame(
            [(10, 12, 9, 11, 5), (11, 13, 10, 12, 7)],
            columns=["Open", "High", "Low", "Close", "Volume"],
            index=[last - pd.DateOffset(days=1), last],
        )
        with patch("data_service.yahoo.yf.Ticker") as ticker:
            ticker.return_value.history.return_value = frame
            ticker.return_value.history_metadata = {
                "exchangeName": "NYQ", "fullExchangeName": "NYSE", "longName": "Example Inc.",
                "currency": "USD", "chartPreviousClose": 9,
            }
            response = await self.client.get("/internal/intraday/ABC")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {
                "mic": "XNYS", "name": "Example Inc.", "exchange": "NYSE",
                "sessionDate": "2026-12-24", "currency": "USD", "prevClose": 9,
                "candles": [{"time": int(last.timestamp()), "open": 11, "high": 13, "low": 10, "close": 12, "volume": 7}],
            })
            wrong = await self.client.get("/internal/intraday/ABC?mic=XNGS")
            self.assertEqual((wrong.status_code, wrong.json()["detail"]), (404, "ABC is listed on XNYS, not XNGS."))
            self.assertEqual((await self.client.get("/internal/intraday/ABC?mic=XTSE")).status_code, 422)
            self.assertEqual(ticker.call_count, 2)

    async def test_history_stores_completed_days_for_bars(self) -> None:
        completed = market_session(datetime.now(timezone.utc)).completedSession
        index = pd.DatetimeIndex([completed - timedelta(days=1), completed, completed + timedelta(days=1)],
                                 tz="America/New_York")
        frame = pd.DataFrame({"Open": 10.0, "High": 12.0, "Low": 9.0, "Close": [10.0, 11.0, 12.0],
                              "Volume": 100}, index=index)
        with patch("data_service.yahoo.yf.Ticker") as ticker:
            ticker.return_value.history.return_value = frame
            ticker.return_value.history_metadata = {"exchangeName": "NYQ"}
            response = await self.client.post("/internal/history/ABC")
            self.assertEqual(response.json(), {"mic": "XNYS", "through": completed.isoformat()})
            stored = (await self.client.get("/bars/ABC?mic=XNYS")).json()
            self.assertEqual([bar["close"] for bar in stored], [10, 11])

            ticker.return_value.history.side_effect = YFRateLimitError()
            with self.assertLogs("data_service.yahoo", level="WARNING"):
                response = await self.client.post("/internal/history/ABC")
                self.assertEqual(response.json(), {"mic": "XNYS", "through": None})
                self.assertEqual((await self.client.post("/internal/history/NEW")).status_code, 502)
            self.assertEqual((await self.client.get("/bars/ABC?mic=XNYS")).json(), stored)

            ticker.return_value.history.side_effect = YFPricesMissingError("NOPE", "")
            self.assertEqual((await self.client.post("/internal/history/NOPE")).status_code, 404)

    async def test_news_reads_yahoos_nested_format_and_drops_unsafe_links(self) -> None:
        def story(title: str, url: str) -> dict:
            return {"content": {"title": title, "summary": "S", "pubDate": "2026-12-24T18:30:00Z",
                                "provider": {"displayName": "Wire"}, "canonicalUrl": {"url": url}}}

        with patch("analysis.news.yf.Ticker") as ticker, patch.dict(os.environ, {"NEWS_API_KEY": "", "POLYGON_API_KEY": ""}):
            ticker.return_value.news = [story("Good story", "https://example.com/a"), story("Bad link", "javascript:alert(1)")]
            response = await self.client.get("/internal/news/ABC")
        self.assertEqual(response.json(), [{
            "title": "Good story", "summary": "S", "source": "Wire", "url": "https://example.com/a",
            "publishedAt": "2026-12-24T13:30:00-05:00", "sentiment": "",
        }])

    async def test_refuses_requests_addressed_to_another_domain(self) -> None:
        self.assertEqual((await self.client.get("/health")).status_code, 200)
        self.assertEqual((await self.client.get("/health", headers={"Host": "evil.example"})).status_code, 400)

    def test_news_keys_stay_out_of_urls_and_logs(self) -> None:
        for name, fetch in (("NEWS_API_KEY", news.fetch_newsapi_news), ("POLYGON_API_KEY", news.fetch_polygon_news)):
            sent = []

            def send(session, request, **kwargs):
                sent.append(request)
                response = requests.Response()
                response.status_code, response.url = 500, request.url
                return response

            log = io.StringIO()
            with self.subTest(name), patch.dict(os.environ, {name: "SECRET"}), \
                    patch("requests.Session.send", autospec=True, side_effect=send), contextlib.redirect_stdout(log):
                self.assertEqual(fetch("ABC"), [])
            self.assertNotIn("SECRET", sent[0].url + log.getvalue())
            self.assertIn("SECRET", str(sent[0].headers))
            self.assertIn("HTTP 500", log.getvalue())

    async def test_stats_and_agents_use_stored_bars_and_tolerate_missing_company_data(self) -> None:
        today = date.today()
        write_bars(bar_file("ABC", "XNYS"), [
            Bar(date=today - timedelta(days=59 - i), open=100 + i, high=102 + i, low=99 + i, close=101 + i, volume=1000)
            for i in range(60)
        ])
        with patch("data_service.research.yf.Ticker") as ticker:
            ticker.return_value.info = {"marketCap": 5e9, "trailingPE": "Infinity", "beta": None}
            company = (await self.client.get("/internal/stats/ABC?mic=XNYS")).json()
        self.assertEqual((company["marketCap"], company["pe"], company["beta"]), (5e9, None, None))
        self.assertEqual((company["sma20"], company["sma200"], company["atr14"]), (150.5, None, 3))
        self.assertEqual((company["week52High"], company["week52Low"], company["volume"]), (161, 99, 1000))

        for known in (company, None):
            response = await self.client.post("/internal/agents/ABC?mic=XNYS", json={
                "price": 160, "changePct": None, "stats": known, "news": [],
            })
            self.assertEqual(response.status_code, 200)
            board = response.json()
            self.assertEqual((board["source"], len(board["agents"])), ("local", 10))
            self.assertEqual(board["bullish"] + board["bearish"] + board["neutral"], 10)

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
