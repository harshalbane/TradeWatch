"""
Central config — read from environment / .env file.
Import this anywhere to get typed config values.
"""

import os
from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
NEWS_API_KEY: str = os.getenv("NEWS_API_KEY", "")
POLYGON_API_KEY: str = os.getenv("POLYGON_API_KEY", "")

CAPTURE_INTERVAL: int = int(os.getenv("CAPTURE_INTERVAL", "15"))
WINDOW_TITLE: str = os.getenv("WINDOW_TITLE", "thinkorswim")

# Claude model to use
CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-6")

# LLM provider: anthropic | ollama
AI_PROVIDER: str = os.getenv("AI_PROVIDER", "anthropic").strip().lower()

# Ollama settings
OLLAMA_HOST: str = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
OLLAMA_VISION_MODEL: str = os.getenv("OLLAMA_VISION_MODEL", "qwen3-vl:8b")
OLLAMA_TEXT_MODEL: str = os.getenv("OLLAMA_TEXT_MODEL", OLLAMA_VISION_MODEL)
OLLAMA_TIMEOUT_SEC: int = int(os.getenv("OLLAMA_TIMEOUT_SEC", "120"))

# Real MiroFish backend integration (optional)
MIROFISH_ENABLED: bool = os.getenv("MIROFISH_ENABLED", "1") in {"1", "true", "TRUE", "yes", "YES"}
MIROFISH_API_BASE: str = os.getenv("MIROFISH_API_BASE", "http://127.0.0.1:5001")
MIROFISH_REQUEST_TIMEOUT_SEC: int = int(os.getenv("MIROFISH_REQUEST_TIMEOUT_SEC", "300"))
MIROFISH_MAX_SETUP_WAIT_SEC: int = int(os.getenv("MIROFISH_MAX_SETUP_WAIT_SEC", "600"))
MIROFISH_MAX_INTERVIEW_WAIT_SEC: int = int(os.getenv("MIROFISH_MAX_INTERVIEW_WAIT_SEC", "300"))
MIROFISH_ANALYSIS_MAX_WAIT_SEC: int = int(os.getenv("MIROFISH_ANALYSIS_MAX_WAIT_SEC", "35"))
MIROFISH_SETUP_INLINE_WAIT_SEC: int = int(os.getenv("MIROFISH_SETUP_INLINE_WAIT_SEC", "8"))

# Live trading refresh controls
LIVE_PATTERN_REFRESH_SEC: int = int(os.getenv("LIVE_PATTERN_REFRESH_SEC", "20"))
LIVE_AGENT_REFRESH_SEC: int = int(os.getenv("LIVE_AGENT_REFRESH_SEC", "180"))

# Optional OpenCLAW handoff
OPENCLAW_ENABLED: bool = os.getenv("OPENCLAW_ENABLED", "0") in {"1", "true", "TRUE", "yes", "YES"}
OPENCLAW_CMD: str = os.getenv("OPENCLAW_CMD", "openclaw")
OPENCLAW_THINKING: str = os.getenv("OPENCLAW_THINKING", "low")

# TradingView MCP integration (optional)
TRADINGVIEW_MCP_ENABLED: bool = os.getenv("TRADINGVIEW_MCP_ENABLED", "1") in {"1", "true", "TRUE", "yes", "YES"}
TRADINGVIEW_MCP_AUTO: bool = os.getenv("TRADINGVIEW_MCP_AUTO", "1") in {"1", "true", "TRUE", "yes", "YES"}
TRADINGVIEW_MCP_COMMAND: str = os.getenv("TRADINGVIEW_MCP_COMMAND", "uvx")
TRADINGVIEW_MCP_ARGS: str = os.getenv("TRADINGVIEW_MCP_ARGS", "tradingview-mcp-server")
TRADINGVIEW_MCP_TIMEOUT_SEC: int = int(os.getenv("TRADINGVIEW_MCP_TIMEOUT_SEC", "45"))
TRADINGVIEW_MCP_RUN_ON_ANALYSIS: bool = os.getenv("TRADINGVIEW_MCP_RUN_ON_ANALYSIS", "0") in {"1", "true", "TRUE", "yes", "YES"}
TRADINGVIEW_MCP_RUN_COMMANDS: str = os.getenv(
	"TRADINGVIEW_MCP_RUN_COMMANDS",
	"/tv-status;/tv-tools;/tv-price {ticker}",
)

# Max screenshot width (reduce to save tokens / cost)
MAX_SCREENSHOT_WIDTH: int = int(os.getenv("MAX_SCREENSHOT_WIDTH", "1920"))

# Screenshot JPEG quality (1-95)
SCREENSHOT_QUALITY: int = int(os.getenv("SCREENSHOT_QUALITY", "85"))
