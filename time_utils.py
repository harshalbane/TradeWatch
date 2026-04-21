"""Time helpers for consistent US market timezone handling."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None

    class ZoneInfoNotFoundError(Exception):
        pass


MARKET_TZ_NAME = "America/New_York"
UTC = timezone.utc
_MARKET_TZ = None


def market_tz():
    """Return the stock market timezone, with a conservative fallback."""
    global _MARKET_TZ
    if _MARKET_TZ is not None:
        return _MARKET_TZ

    if ZoneInfo is not None:
        try:
            _MARKET_TZ = ZoneInfo(MARKET_TZ_NAME)
            return _MARKET_TZ
        except ZoneInfoNotFoundError:
            pass

    # Fallback only if tzdata is unavailable. This does not handle DST perfectly.
    _MARKET_TZ = timezone(timedelta(hours=-5), name="ET")
    return _MARKET_TZ


def now_market() -> datetime:
    """Return the current time in US Eastern market time."""
    return datetime.now(tz=market_tz())


def as_market_time(dt: datetime, assume_tz=UTC) -> datetime:
    """Convert any datetime to market time, assuming UTC for naive external timestamps."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=assume_tz)
    return dt.astimezone(market_tz())


def market_from_unix(ts: int | float) -> datetime:
    """Convert a Unix timestamp to market time."""
    return datetime.fromtimestamp(ts, tz=UTC).astimezone(market_tz())


def parse_external_datetime(value: str, assume_tz=UTC) -> datetime | None:
    """Parse an ISO-like external timestamp and convert it to market time."""
    if not value:
        return None

    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"

    parsers = (
        lambda: datetime.fromisoformat(text),
        lambda: datetime.strptime(text, "%Y-%m-%d %H:%M:%S"),
        lambda: datetime.strptime(text, "%Y-%m-%d %H:%M"),
    )

    for parser in parsers:
        try:
            return as_market_time(parser(), assume_tz=assume_tz)
        except Exception:
            continue
    return None


def format_market_datetime(dt: datetime) -> str:
    """Format a market-time datetime for display."""
    return dt.strftime("%Y-%m-%d %H:%M")


def format_market_clock(dt: datetime | None = None, include_zone: bool = True) -> str:
    """Format a market-time clock string like 9:30 AM ET."""
    current = dt or now_market()
    text = f"{current.hour % 12 or 12}:{current.strftime('%M')} {current.strftime('%p')}"
    return f"{text} ET" if include_zone else text


def format_market_date(dt: datetime | None = None) -> str:
    """Format a market-time date label."""
    current = dt or now_market()
    return current.strftime("%a %b %d").replace(" 0", " ")