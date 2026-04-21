"""
Scratchpad logger — inspired by Dexter's scratchpad system.

Logs each analysis session to scratchpad/{date}.jsonl for debugging
and a full audit trail of prompts, responses, and decisions.
"""

import json
import os

from time_utils import now_market

SCRATCHPAD_DIR = os.path.join(os.path.dirname(__file__), "..", "scratchpad")


def _ensure_dir():
    os.makedirs(SCRATCHPAD_DIR, exist_ok=True)


def _path() -> str:
    return os.path.join(SCRATCHPAD_DIR, f"{now_market().strftime('%Y-%m-%d')}.jsonl")


def log(event_type: str, data: dict):
    """Append a structured log entry to today's scratchpad file."""
    try:
        _ensure_dir()
        entry = {
            "ts": now_market().isoformat(timespec="seconds"),
            "type": event_type,
            **data,
        }
        with open(_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str) + "\n")
    except Exception as e:
        print(f"[Scratchpad] Log error: {e}")


def log_ticker_detected(ticker: str, raw_response: str):
    log("ticker_detected", {
        "ticker": ticker,
        "raw_response": raw_response[:100],
    })


def log_chart_analysis(ticker: str, analysis: str):
    log("chart_analysis", {
        "ticker": ticker,
        "analysis_len": len(analysis),
        "preview": analysis[:300],
    })


def log_report(ticker: str, stock_data: dict, news_count: int, report: str):
    log("full_report", {
        "ticker": ticker,
        "price": stock_data.get("price"),
        "change_pct": stock_data.get("change_pct"),
        "news_count": news_count,
        "report_len": len(report),
        "preview": report[:300],
    })


def log_chat(ticker: str, user_message: str, response: str):
    log("chat", {
        "ticker": ticker,
        "user_message": user_message[:300],
        "response_len": len(response),
        "response_preview": response[:200],
    })


def log_news(ticker: str, sources: list[str], total: int):
    log("news_fetch", {
        "ticker": ticker,
        "sources": sources,
        "total_articles": total,
    })


def log_error(context: str, error: str):
    log("error", {
        "context": context,
        "error": str(error)[:500],
    })


def log_model_route(task: str, provider: str, model: str):
    log("model_route", {
        "task": task,
        "provider": provider,
        "model": model,
    })
