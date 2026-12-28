"""
News fetcher module.
Pulls current and historical news from multiple sources:
1. yfinance built-in news feed (no key needed)
2. NewsAPI (newsapi.org) - requires free API key
3. Polygon.io (polygon.io) - optional, richer data + sentiment

Returns a unified list of {title, summary, date, source, url, sentiment, thumbnail, is_video} dicts.
"""

import os
import re
import io
import contextlib
from datetime import datetime, timedelta
from typing import Optional
import requests
import yfinance as yf

from analysis.market_time import (
    format_market_datetime,
    market_from_unix,
    now_market,
    parse_external_datetime,
)


_VIDEO_DOMAINS = ("youtube.com", "youtu.be", "vimeo.com", "cnbc.com/video", "bloomberg.com/video")


def _parse_timestamp(ts) -> str:
    """Convert Unix timestamp or ISO string to readable date."""
    try:
        if isinstance(ts, (int, float)):
            return format_market_datetime(market_from_unix(ts))
        parsed = parse_external_datetime(str(ts))
        return format_market_datetime(parsed) if parsed else str(ts)[:16]
    except Exception:
        return "N/A"


def _parse_article_dt(date_str: str) -> Optional[datetime]:
    try:
        parsed = parse_external_datetime(str(date_str))
        if parsed:
            return parsed
        return datetime.strptime(str(date_str)[:16], "%Y-%m-%d %H:%M")
    except Exception:
        return None


def _enrich_recency(article: dict) -> dict:
    """Attach machine-friendly recency fields used by UI sorting/display."""
    out = dict(article)
    dt = _parse_article_dt(out.get("date", ""))
    if not dt:
        out["published_ts"] = ""
        out["age_minutes"] = None
        out["freshness"] = "unknown"
        return out

    age_minutes = max(0, int((now_market() - dt).total_seconds() // 60))
    if age_minutes <= 30:
        freshness = "breaking"
    elif age_minutes <= 180:
        freshness = "fresh"
    elif age_minutes <= 1440:
        freshness = "today"
    else:
        freshness = "older"

    out["published_ts"] = dt.isoformat(timespec="minutes")
    out["age_minutes"] = age_minutes
    out["freshness"] = freshness
    return out


def _is_video(url: str) -> bool:
    """Detect if a URL points to a video."""
    url_lower = url.lower()
    return any(d in url_lower for d in _VIDEO_DOMAINS)


def _extract_thumbnail(item: dict) -> str:
    """Extract thumbnail URL from a yfinance news item."""
    try:
        resolutions = item.get("thumbnail", {}).get("resolutions", [])
        if resolutions:
            # Pick the smallest resolution for fast loading
            smallest = min(resolutions, key=lambda r: r.get("width", 9999))
            return smallest.get("url", "")
    except Exception:
        pass
    return ""


def _relevance_score(article: dict, ticker: str, company_name: str) -> float:
    """
    Score an article by relevance to the ticker.
    Higher score = more relevant. Used to sort results.
    """
    title = (article.get("title") or "").lower()
    summary = (article.get("summary") or "").lower()
    text = title + " " + summary

    score = 0.0
    ticker_lower = ticker.lower()
    company_lower = (company_name or "").lower()

    # Direct ticker mention in title is highest signal
    if ticker_lower in title:
        score += 3.0
    if company_lower and company_lower in title:
        score += 2.0

    # Mentions in body
    score += text.count(ticker_lower) * 0.5
    if company_lower:
        score += min(text.count(company_lower) * 0.3, 1.5)

    # Recency boost: articles from last 3 days rank higher
    try:
        date_str = article.get("date", "")
        if date_str and date_str != "N/A":
            article_dt = parse_external_datetime(date_str) or datetime.strptime(date_str[:16], "%Y-%m-%d %H:%M")
            age_hours = (now_market() - article_dt).total_seconds() / 3600
            if age_hours < 24:
                score += 2.0
            elif age_hours < 72:
                score += 1.0
    except Exception:
        pass

    # Positive sentiment boost
    sentiment = (article.get("sentiment") or "").lower()
    if sentiment in ("positive", "negative"):  # any explicit sentiment = more useful
        score += 0.5

    return score


def _build_newsapi_query(ticker: str, company_name: str) -> str:
    """
    Build a targeted NewsAPI query that goes beyond just the ticker symbol.
    Uses company name + ticker with boolean operators for better coverage.
    """
    parts = [f'"{ticker}"']
    if company_name and company_name not in ("N/A", ticker):
        # Use first two words of company name to avoid overly long queries
        words = company_name.split()[:2]
        name_fragment = " ".join(words)
        if len(name_fragment) > 3:
            parts.append(f'"{name_fragment}"')
    return " OR ".join(parts)


def _flatten_yahoo_item(item: dict) -> dict:
    """Yahoo now nests each story under "content"; map it back to the older flat fields."""
    content = item.get("content")
    if not isinstance(content, dict):
        return item
    link = content.get("canonicalUrl") or content.get("clickThroughUrl") or {}
    return {
        "title": content.get("title") or "",
        "summary": content.get("summary") or content.get("description") or "",
        "providerPublishTime": content.get("pubDate") or content.get("displayTime"),
        "publisher": (content.get("provider") or {}).get("displayName") or "Yahoo Finance",
        "link": link.get("url") or "",
        "thumbnail": content.get("thumbnail") or {},
    }


def fetch_yfinance_news(ticker: str) -> list[dict]:
    """
    Fetch news from yfinance's built-in news feed.
    No API key required. Includes thumbnail extraction and video detection.
    """
    try:
        t = yf.Ticker(ticker)
        # Yahoo often prints noisy 401/crumb errors to stderr; capture them to keep logs readable.
        with contextlib.redirect_stderr(io.StringIO()):
            raw_news = t.news or []
        results = []
        for item in map(_flatten_yahoo_item, raw_news[:20]):
            url = item.get("link", "")
            results.append({
                "title":     item.get("title", ""),
                "summary":   item.get("summary", "") or "",
                "date":      _parse_timestamp(item.get("providerPublishTime")),
                "source":    item.get("publisher", "Yahoo Finance"),
                "url":       url,
                "sentiment": "",
                "thumbnail": _extract_thumbnail(item),
                "is_video":  _is_video(url),
            })
        return results
    except Exception as e:
        msg = str(e)
        if "Invalid Crumb" in msg or "Unauthorized" in msg or "unable to access this feature" in msg:
            print(f"[News/yfinance] Skipped for {ticker}: Yahoo blocked this endpoint.")
        else:
            print(f"[News/yfinance] Error: {e}")
        return []


def _reason(error: Exception) -> str:
    """Describe a failed request without its URL or message, which could hold private details."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return f"HTTP {status}" if status else type(error).__name__


def fetch_newsapi_news(ticker: str, company_name: str = "") -> list[dict]:
    """
    Fetch news from NewsAPI.org using a smarter query string.
    Requires NEWS_API_KEY in environment.
    """
    api_key = os.getenv("NEWS_API_KEY")
    if not api_key:
        return []

    query = _build_newsapi_query(ticker, company_name)
    from_date = (now_market() - timedelta(days=14)).strftime("%Y-%m-%d")

    try:
        resp = requests.get(
            "https://newsapi.org/v2/everything",
            params={
                "q":        query,
                "from":     from_date,
                "sortBy":   "relevancy",   # relevancy > publishedAt for quality
                "language": "en",
                "pageSize": 30,
            },
            headers={"X-Api-Key": api_key},
            timeout=10,
        )
        if resp.status_code in (426, 429, 401, 403):
            return []
        resp.raise_for_status()
        articles = resp.json().get("articles", [])
        results = []
        for a in articles:
            # Filter out removed/[Removed] articles
            title = a.get("title", "") or ""
            if "[Removed]" in title or not title.strip():
                continue
            url = a.get("url", "")
            results.append({
                "title":     title,
                "summary":   a.get("description", "") or a.get("content", "") or "",
                "date":      _parse_timestamp(a.get("publishedAt")),
                "source":    a.get("source", {}).get("name", "NewsAPI"),
                "url":       url,
                "sentiment": "",
                "thumbnail": a.get("urlToImage", ""),
                "is_video":  _is_video(url),
            })
        return results
    except Exception as e:
        print(f"[News/NewsAPI] Failed: {_reason(e)}")
        return []


def fetch_polygon_news(ticker: str) -> list[dict]:
    """
    Fetch news from Polygon.io.
    Requires POLYGON_API_KEY in environment.
    Returns articles with sentiment data when available.
    """
    api_key = os.getenv("POLYGON_API_KEY")
    if not api_key:
        return []

    try:
        resp = requests.get(
            "https://api.polygon.io/v2/reference/news",
            params={
                "ticker":  ticker,
                "limit":   25,
                "sort":    "published_utc",
                "order":   "desc",
            },
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        resp.raise_for_status()
        items = resp.json().get("results", [])
        results = []
        for item in items:
            url = item.get("article_url", "")
            # Extract sentiment from insights array if present
            sentiment = ""
            insights = item.get("insights", [])
            if insights:
                for ins in insights:
                    if ins.get("ticker", "").upper() == ticker.upper():
                        sentiment = ins.get("sentiment", "")
                        break
                if not sentiment and insights:
                    sentiment = insights[0].get("sentiment", "")

            # Publisher info
            pub = item.get("publisher", {})
            source = pub.get("name", "Polygon") if isinstance(pub, dict) else "Polygon"

            results.append({
                "title":     item.get("title", ""),
                "summary":   item.get("description", "") or "",
                "date":      _parse_timestamp(item.get("published_utc")),
                "source":    source,
                "url":       url,
                "sentiment": sentiment,
                "thumbnail": pub.get("logo_url", "") if isinstance(pub, dict) else "",
                "is_video":  _is_video(url),
            })
        return results
    except Exception as e:
        print(f"[News/Polygon] Failed: {_reason(e)}")
        return []


def deduplicate(articles: list[dict]) -> list[dict]:
    """
    Remove duplicate articles using normalized title matching.
    Strips punctuation and common words before comparing.
    """
    seen = set()
    result = []
    _noise = re.compile(r"[^\w\s]")
    for a in articles:
        raw_title = a.get("title", "")
        # Normalize: lowercase, strip punctuation, take first 8 words
        normalized = " ".join(_noise.sub("", raw_title.lower()).split()[:8])
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(a)
    return result


def fetch_all_news(ticker: str, company_name: str = "") -> list[dict]:
    """
    Aggregate news from all available sources.
    Returns a deduplicated list sorted by relevance + recency.
    """
    all_articles: list[dict] = []
    sources_used: list[str] = []

    yf_news = fetch_yfinance_news(ticker)
    if yf_news:
        all_articles.extend(yf_news)
        sources_used.append(f"yfinance({len(yf_news)})")

    if os.getenv("NEWS_API_KEY"):
        na_news = fetch_newsapi_news(ticker, company_name)
        if na_news:
            all_articles.extend(na_news)
            sources_used.append(f"newsapi({len(na_news)})")

    if os.getenv("POLYGON_API_KEY"):
        poly_news = fetch_polygon_news(ticker)
        if poly_news:
            all_articles.extend(poly_news)
            sources_used.append(f"polygon({len(poly_news)})")

    unique = deduplicate(all_articles)
    unique = [_enrich_recency(a) for a in unique]

    # Sort by a blend of recency + relevance (prioritize timely trading context).
    unique.sort(
        key=lambda a: (
            -int(a.get("age_minutes", 10**9) if isinstance(a.get("age_minutes"), int) else 10**9),
            _relevance_score(a, ticker, company_name),
        ),
        reverse=True,
    )

    print(f"[News] {ticker}: {len(unique)} articles from {', '.join(sources_used) or 'no sources'}")
    return unique[:30]
