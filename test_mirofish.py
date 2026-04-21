#!/usr/bin/env python3
"""Quick MiroFish debug script."""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from config import MIROFISH_ENABLED, MIROFISH_API_BASE
from analysis.mirofish_bridge import get_mirofish_positions

print(f"MIROFISH_ENABLED: {MIROFISH_ENABLED}")
print(f"MIROFISH_API_BASE: {MIROFISH_API_BASE}")
print()

# Test with minimal data
ticker = "AAPL"
stock_data = {
    "price": 150.0,
    "change_pct": 1.5,
    "sma20": 148.0,
    "sma50": 145.0,
    "sma200": 140.0,
    "atr14": 2.0,
    "volume": 1000000,
    "avg_volume": 900000,
    "beta": 1.2,
}
signals = [{"type": "MA_CROSS", "short": "Bullish"}]
news = [{"title": "Test news", "source": "Test"}]

print(f"Calling get_mirofish_positions({ticker})...")
result = get_mirofish_positions(ticker, stock_data, signals, news)
print(f"\nResult: {result is not None}")
if result:
    print(f"Source: {result.get('source')}")
    print(f"Consensus: {result.get('consensus')}")
else:
    print("Result is None")
