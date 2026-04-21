#!/usr/bin/env python3
"""Test MiroFish ontology endpoint."""
import requests
import io

url = "http://127.0.0.1:5001/api/graph/ontology/generate"
print(f"Testing {url}...")

file_content = b"Ticker: AAPL\nPrice: 150\nChange: +1.5%"
files = {"files": ("AAPL.txt", file_content, "text/plain")}
data = {
    "simulation_requirement": "Test requirement",
    "project_name": "Test Project",
    "additional_context": "Test context",
}

try:
    r = requests.post(url, files=files, data=data, timeout=15)
    print(f"Status: {r.status_code}")
    print(f"Response:\n{r.text}")
except Exception as e:
    print(f"Error: {type(e).__name__}: {e}")
    import traceback
    traceback.print_exc()
