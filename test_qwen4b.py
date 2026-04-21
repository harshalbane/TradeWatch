#!/usr/bin/env python3
"""Test MiroFish with qwen3:4b model."""
import time
from analysis.mirofish_bridge import get_mirofish_positions

stock_data = {
    "price": 150,
    "change_pct": 1.5,
    "sma20": 148,
    "sma50": 145,
    "sma200": 140,
    "atr14": 2,
    "volume": 1000000,
    "avg_volume": 900000,
    "beta": 1.2,
}
signals = [{"type": "MA", "short": "Bullish"}]
news = [{"title": "Test news", "source": "Test"}]

print("Testing MiroFish with qwen3:4b...")
print("=" * 50)

start = time.time()
result = get_mirofish_positions("NVDA", stock_data, signals, news)
elapsed = time.time() - start

print()
if result:
    print(f"✓ SUCCESS in {elapsed:.1f} seconds")
    print(f"  Source: {result.get('source')}")
    print(f"  Consensus: {result.get('consensus')}")
    print(f"  Action: {result.get('consensus_action')}")
    print()
    print("MiroFish is now working! You should see 'Real MiroFish simulation' in TradeWatch")
else:
    print(f"✗ Failed after {elapsed:.1f} seconds (still too slow)")
    print("Need to either:")
    print("  1. Use an even smaller model (llama2:7b)")
    print("  2. Increase overall timeouts to 5+ minutes")
    print("  3. Simplify backend ontology generation code")
