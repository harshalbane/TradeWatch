"""
Minimal stdio MCP client for a TradingView MCP server.

This module keeps the integration dependency-free by speaking JSON-RPC over
MCP stdio framing (Content-Length headers).
"""

from __future__ import annotations

import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
import asyncio
import inspect
from pathlib import Path
from typing import Any

try:
    from config import (
        TRADINGVIEW_MCP_ENABLED,
        TRADINGVIEW_MCP_COMMAND,
        TRADINGVIEW_MCP_ARGS,
        TRADINGVIEW_MCP_AUTO,
        TRADINGVIEW_MCP_TIMEOUT_SEC,
    )
except ModuleNotFoundError:
    # Allow running from subfolders (for quick local module tests).
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from config import (
        TRADINGVIEW_MCP_ENABLED,
        TRADINGVIEW_MCP_COMMAND,
        TRADINGVIEW_MCP_ARGS,
        TRADINGVIEW_MCP_AUTO,
        TRADINGVIEW_MCP_TIMEOUT_SEC,
    )


class TradingViewMCPError(RuntimeError):
    pass


def _run_maybe_async(value: Any) -> Any:
    if not inspect.isawaitable(value):
        return value

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(value)

    # If already inside an event loop, run the awaitable on a separate thread.
    result_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def _runner():
        try:
            result_q.put(("ok", asyncio.run(value)))
        except Exception as exc:  # pragma: no cover - defensive path
            result_q.put(("err", exc))

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout=30)
    if t.is_alive():
        raise TradingViewMCPError("Timed out waiting for async direct backend")

    kind, payload = result_q.get_nowait()
    if kind == "err":
        raise payload
    return payload


def _get_direct_backend():
    try:
        import tradingview_mcp.server as tv_server  # type: ignore
    except Exception:
        return None
    return getattr(tv_server, "mcp", None)


def _direct_list_tools() -> list[dict[str, Any]]:
    backend = _get_direct_backend()
    if backend is None:
        raise TradingViewMCPError("Direct tradingview_mcp backend is unavailable")

    tools = _run_maybe_async(backend.list_tools())
    normalized: list[dict[str, Any]] = []
    for t in tools:
        normalized.append(
            {
                "name": str(getattr(t, "name", "")),
                "description": str(getattr(t, "description", "") or ""),
                "inputSchema": getattr(t, "inputSchema", None),
            }
        )
    return normalized


def _direct_call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    backend = _get_direct_backend()
    if backend is None:
        raise TradingViewMCPError("Direct tradingview_mcp backend is unavailable")

    raw = _run_maybe_async(backend.call_tool(name=name, arguments=arguments or {}))
    text = ""

    if isinstance(raw, str):
        text = raw
    elif isinstance(raw, dict):
        text = json.dumps(raw, ensure_ascii=True, indent=2, default=str)
    elif isinstance(raw, (list, tuple)):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item.get("text") or ""))
                continue
            txt = getattr(item, "text", None)
            if txt:
                parts.append(str(txt))
            elif hasattr(item, "model_dump"):
                parts.append(json.dumps(item.model_dump(), ensure_ascii=True, indent=2, default=str))
            else:
                parts.append(str(item))
        text = "\n".join([p for p in parts if p]).strip()
    else:
        text = str(raw)

    if not text:
        text = json.dumps(raw, ensure_ascii=True, indent=2, default=str)

    return {
        "content": [{"type": "text", "text": text}],
        "_mode": "direct",
    }


def _encode_message(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def _read_message_blocking(stream) -> dict[str, Any]:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            raise TradingViewMCPError("MCP server closed the connection")
        line = line.decode("ascii", errors="ignore").strip()
        if not line:
            break
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    length_raw = headers.get("content-length")
    if not length_raw:
        raise TradingViewMCPError("MCP response missing Content-Length")
    try:
        length = int(length_raw)
    except ValueError as exc:
        raise TradingViewMCPError(f"Invalid Content-Length: {length_raw}") from exc

    body = stream.read(length)
    if not body or len(body) != length:
        raise TradingViewMCPError("Incomplete MCP response body")

    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise TradingViewMCPError("Failed to decode MCP JSON response") from exc


def _read_message_with_timeout(stream, timeout_sec: int) -> dict[str, Any]:
    result_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def _target():
        try:
            msg = _read_message_blocking(stream)
            result_q.put(("ok", msg))
        except Exception as exc:  # pragma: no cover - defensive path
            result_q.put(("err", exc))

    t = threading.Thread(target=_target, daemon=True)
    t.start()
    t.join(timeout=timeout_sec)
    if t.is_alive():
        raise TradingViewMCPError(f"Timed out waiting for MCP response ({timeout_sec}s)")

    kind, value = result_q.get_nowait()
    if kind == "err":
        raise value
    return value


def _build_command() -> list[str]:
    command = (TRADINGVIEW_MCP_COMMAND or "uvx").strip()
    if not command:
        raise TradingViewMCPError("TRADINGVIEW_MCP_COMMAND is empty")

    args_raw = (TRADINGVIEW_MCP_ARGS or "").strip()
    if command.lower() == "uvx" and not args_raw:
        raise TradingViewMCPError("Set TRADINGVIEW_MCP_ARGS to the package you want uvx to run.")
    args = shlex.split(args_raw, posix=False) if args_raw else []

    command_path = shutil.which(command)
    if command_path:
        return [command_path, *args]

    # Fallback: if uvx is unavailable, try launching the MCP server executable directly.
    if command.lower() == "uvx" and args:
        target = args[0].strip().strip('"')
        trailing_args = args[1:]
        alt_target = target[:-7] if target.endswith("-server") else ""

        target_path = shutil.which(target)
        if target_path:
            return [target_path, *trailing_args]
        if alt_target:
            alt_path = shutil.which(alt_target)
            if alt_path:
                return [alt_path, *trailing_args]

        root = Path(__file__).resolve().parents[1]
        venv_scripts = root / ".venv" / "Scripts"
        runtime_scripts = Path(sys.executable).resolve().parent
        candidate_dirs = [venv_scripts, runtime_scripts]
        seen: set[str] = set()

        for folder in candidate_dirs:
            key = str(folder).lower()
            if key in seen:
                continue
            seen.add(key)
            names: list[str] = [target, f"{target}.exe"]
            if alt_target:
                names.extend([alt_target, f"{alt_target}.exe"])
            for name in names:
                candidate = folder / name
                if candidate.exists():
                    return [str(candidate), *trailing_args]

    if Path(command).exists():
        return [command, *args]

    raise TradingViewMCPError(
        f"MCP command not found: {command}. Install it or set TRADINGVIEW_MCP_COMMAND."
    )


def _extract_text_content(result: dict[str, Any]) -> str:
    content = result.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if text:
                parts.append(str(text))
        if parts:
            return "\n".join(parts).strip()

    return json.dumps(result, ensure_ascii=True, indent=2)


class TradingViewMCPClient:
    def __init__(self, timeout_sec: int | None = None):
        self._timeout = timeout_sec or TRADINGVIEW_MCP_TIMEOUT_SEC
        self._proc: subprocess.Popen[bytes] | None = None
        self._next_id = int(time.time() * 1000)

    def __enter__(self) -> "TradingViewMCPClient":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def start(self):
        if self._proc is not None:
            return
        if not TRADINGVIEW_MCP_ENABLED:
            raise TradingViewMCPError("TradingView MCP is disabled. Set TRADINGVIEW_MCP_ENABLED=1 to enable it.")

        cmd = _build_command()
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
        except FileNotFoundError as exc:
            raise TradingViewMCPError(
                f"MCP command not found: {cmd[0]}. Install uv (or set TRADINGVIEW_MCP_COMMAND)."
            ) from exc

        self._initialize()

    def close(self):
        if self._proc is None:
            return
        try:
            self._proc.terminate()
            self._proc.wait(timeout=1)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        finally:
            self._proc = None

    def _next_request_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _send(self, payload: dict[str, Any]):
        if self._proc is None or self._proc.stdin is None:
            raise TradingViewMCPError("MCP process is not running")
        self._proc.stdin.write(_encode_message(payload))
        self._proc.stdin.flush()

    def _read_until_response(self, request_id: int) -> dict[str, Any]:
        if self._proc is None or self._proc.stdout is None:
            raise TradingViewMCPError("MCP process is not running")

        deadline = time.time() + self._timeout
        while True:
            remaining = max(1, int(deadline - time.time()))
            if remaining <= 0:
                raise TradingViewMCPError("Timed out waiting for MCP response")

            msg = _read_message_with_timeout(self._proc.stdout, remaining)
            if msg.get("id") == request_id:
                return msg

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = self._next_request_id()
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        self._send(payload)
        response = self._read_until_response(request_id)

        if "error" in response:
            error = response.get("error")
            raise TradingViewMCPError(f"MCP error for {method}: {error}")

        result = response.get("result")
        if not isinstance(result, dict):
            raise TradingViewMCPError(f"Unexpected MCP result for {method}")
        return result

    def _notify(self, method: str, params: dict[str, Any] | None = None):
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        self._send(payload)

    def _initialize(self):
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "tradewatch", "version": "1.0.0"},
            },
        )
        self._notify("notifications/initialized", {})

    def list_tools(self) -> list[dict[str, Any]]:
        result = self._request("tools/list", {})
        tools = result.get("tools", [])
        if not isinstance(tools, list):
            return []
        return [t for t in tools if isinstance(t, dict)]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        result = self._request("tools/call", {"name": name, "arguments": args})
        return result


def list_tradingview_tools() -> list[dict[str, Any]]:
    try:
        with TradingViewMCPClient(timeout_sec=min(8, TRADINGVIEW_MCP_TIMEOUT_SEC)) as client:
            return client.list_tools()
    except TradingViewMCPError:
        return _direct_list_tools()


def call_tradingview_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    mode = "mcp-stdio"
    try:
        with TradingViewMCPClient(timeout_sec=min(8, TRADINGVIEW_MCP_TIMEOUT_SEC)) as client:
            result = client.call_tool(name=name, arguments=arguments)
    except TradingViewMCPError:
        result = _direct_call_tool(name=name, arguments=arguments)
        mode = "direct-python"

    return {
        "tool": name,
        "arguments": arguments or {},
        "result": result,
        "text": _extract_text_content(result),
        "mode": mode,
    }


def get_tradingview_runtime_status() -> dict[str, Any]:
    command = (TRADINGVIEW_MCP_COMMAND or "").strip() or "uvx"
    resolved_command = shutil.which(command)
    launch_ready = False
    launch_preview = ""
    try:
        launch_cmd = _build_command()
        launch_ready = True
        launch_preview = " ".join(launch_cmd)
    except Exception:
        launch_ready = False
        launch_preview = ""

    proxy_env_vars = ["PROXY_ENABLED", "PROXY_HOST", "PROXY_USERNAME_PREFIX", "PROXY_PASSWORD"]
    proxy_values = {k: os.getenv(k, "") for k in proxy_env_vars}
    proxy_enabled = proxy_values["PROXY_ENABLED"].strip().lower() in {"1", "true", "yes"}
    proxy_ready = bool(
        proxy_values["PROXY_HOST"].strip()
        and proxy_values["PROXY_USERNAME_PREFIX"].strip()
        and proxy_values["PROXY_PASSWORD"].strip()
    )

    openclaw_env = ["OPENCLAW_ENABLED", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"]
    openclaw_values = {k: os.getenv(k, "") for k in openclaw_env}
    openclaw_enabled = openclaw_values["OPENCLAW_ENABLED"].strip().lower() in {"1", "true", "yes"}
    openclaw_key_present = any(bool(openclaw_values[k].strip()) for k in openclaw_env[1:])

    status: dict[str, Any] = {
        "mcp": {
            "enabled": TRADINGVIEW_MCP_ENABLED,
            "auto_mode": TRADINGVIEW_MCP_AUTO,
            "command": command,
            "command_found": bool(resolved_command),
            "command_path": resolved_command or "",
            "launch_ready": launch_ready,
            "launch_command": launch_preview,
            "args": TRADINGVIEW_MCP_ARGS,
            "timeout_sec": TRADINGVIEW_MCP_TIMEOUT_SEC,
        },
        "direct_backend": {
            "available": _get_direct_backend() is not None,
        },
        "services": [
            {
                "name": "TradingView technical/screener",
                "required": True,
                "auth_required": False,
                "active": TRADINGVIEW_MCP_ENABLED,
                "notes": "Core indicator and screener tools via tradingview-ta/tradingview-screener",
            },
            {
                "name": "Yahoo Finance",
                "required": False,
                "auth_required": False,
                "active": TRADINGVIEW_MCP_ENABLED,
                "notes": "Used by yahoo_price/market snapshot style tools",
            },
            {
                "name": "Reddit public API",
                "required": False,
                "auth_required": False,
                "active": TRADINGVIEW_MCP_ENABLED,
                "notes": "Used by sentiment tools",
            },
            {
                "name": "RSS news feeds",
                "required": False,
                "auth_required": False,
                "active": TRADINGVIEW_MCP_ENABLED,
                "notes": "Reuters/CoinDesk/CoinTelegraph",
            },
            {
                "name": "Webshare proxy",
                "required": False,
                "auth_required": True,
                "active": proxy_enabled,
                "ready": proxy_ready,
                "notes": "Optional proxy for rate-limit resilience",
            },
            {
                "name": "OpenClaw cloud providers",
                "required": False,
                "auth_required": True,
                "active": openclaw_enabled,
                "ready": openclaw_key_present,
                "notes": "Only used if OpenClaw flow is enabled",
            },
        ],
    }

    try:
        with TradingViewMCPClient(timeout_sec=min(12, TRADINGVIEW_MCP_TIMEOUT_SEC)) as client:
            tools = client.list_tools()
            status["probe"] = {
                "ok": True,
                "tool_count": len(tools),
                "sample_tools": [str(t.get("name", "")) for t in tools[:8]],
            }
    except Exception as exc:
        status["probe"] = {
            "ok": False,
            "error": str(exc),
            "tool_count": 0,
            "sample_tools": [],
        }

    return status
