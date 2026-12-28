"""
Real MiroFish backend bridge.

This module talks to an actual MiroFish-Offline backend API and converts
its agent interviews into the TradeWatch agent payload format.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
import queue
import threading
from typing import Any, Optional, Callable

import requests

from config import (
    MIROFISH_API_BASE,
    MIROFISH_REQUEST_TIMEOUT_SEC,
    MIROFISH_MAX_SETUP_WAIT_SEC,
    MIROFISH_MAX_INTERVIEW_WAIT_SEC,
    MIROFISH_SETUP_INLINE_WAIT_SEC,
)

_CACHE_PATH = os.path.join(os.path.dirname(__file__), "..", "history_mirofish_cache.json")
# Agents remember the news and prices they were created with, so don't reuse them for long.
_SIMULATION_MAX_AGE_SEC = 4 * 60 * 60
# One network and a few rounds keep the number of AI calls small.
_SIMULATION_PLATFORM = "reddit"
_SIMULATION_MAX_ROUNDS = 3
_SETUP_LOCK = threading.Lock()
_SETUP_JOBS: dict[str, dict[str, Any]] = {}


def _new_deadline(max_wait_sec: int) -> float:
    return time.monotonic() + max(1, int(max_wait_sec or 1))


def _remaining_sec(deadline: float) -> int:
    return max(0, int(deadline - time.monotonic()))


def _ensure_time_left(deadline: float, phase: str):
    if _remaining_sec(deadline) <= 0:
        raise TimeoutError(f"MiroFish timeout while {phase}")


def _notify(status_cb: Optional[Callable[[str], None]], message: str):
    try:
        if status_cb:
            status_cb(message)
    except Exception:
        pass


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _load_cache() -> dict:
    try:
        path = os.path.abspath(_CACHE_PATH)
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ticker_key(ticker: str) -> str:
    return str(ticker or "").strip().upper()


def _env_alive(simulation_id: str, deadline: Optional[float]) -> bool:
    """MiroFish answers interviews only after its rounds finish, while the environment stays open."""
    status = _api("POST", "/api/simulation/env-status", json={"simulation_id": simulation_id}, deadline=deadline)
    return bool((status.get("data") or {}).get("env_alive"))


def _try_get_cached_simulation(ticker: str, deadline: Optional[float], status_cb: Optional[Callable[[str], None]] = None) -> Optional[str]:
    entry = _load_cache().get(_ticker_key(ticker)) or {}
    sim_id = str(entry.get("simulation_id") or "").strip()
    if not sim_id or time.time() - _safe_float(entry.get("updated_at")) > _SIMULATION_MAX_AGE_SEC:
        return None
    try:
        if not _env_alive(sim_id, deadline):
            return None
    except Exception:
        return None
    _notify(status_cb, f"MiroFish: reusing simulation {sim_id}.")
    return sim_id


def _mark_setup_state(ticker: str, **fields):
    ticker_key = _ticker_key(ticker)
    with _SETUP_LOCK:
        st = _SETUP_JOBS.get(ticker_key, {}).copy()
        st.update(fields)
        _SETUP_JOBS[ticker_key] = st


def _get_setup_state(ticker: str) -> dict[str, Any]:
    with _SETUP_LOCK:
        return (_SETUP_JOBS.get(_ticker_key(ticker), {}) or {}).copy()


def _start_setup_job(
    ticker: str,
    stock_data: dict,
    signals: list[dict],
    news_items: list[dict],
    status_cb: Optional[Callable[[str], None]] = None,
):
    ticker_key = _ticker_key(ticker)
    with _SETUP_LOCK:
        existing = _SETUP_JOBS.get(ticker_key) or {}
        if existing.get("status") == "running":
            return

        _SETUP_JOBS[ticker_key] = {
            "status": "running",
            "started_at": int(time.time()),
            "simulation_id": "",
            "error": "",
        }

    def _worker():
        try:
            _notify(status_cb, f"MiroFish: warm-up started for {ticker_key}...")
            setup_deadline = _new_deadline(MIROFISH_MAX_SETUP_WAIT_SEC)
            simulation_id, _cache = _ensure_simulation(
                ticker=ticker_key,
                stock_data=stock_data,
                signals=signals,
                news_items=news_items,
                status_cb=status_cb,
                deadline=setup_deadline,
            )
            _mark_setup_state(
                ticker_key,
                status="completed",
                completed_at=int(time.time()),
                simulation_id=simulation_id,
                error="",
            )
            _notify(status_cb, f"MiroFish: warm-up ready ({simulation_id}).")
        except Exception as exc:
            _mark_setup_state(
                ticker_key,
                status="failed",
                completed_at=int(time.time()),
                error=str(exc),
            )
            _notify(status_cb, f"MiroFish warm-up failed: {exc}")

    threading.Thread(target=_worker, daemon=True).start()


def _wait_for_setup_ready(ticker: str, wait_sec: int) -> Optional[str]:
    deadline = time.monotonic() + max(0, int(wait_sec or 0))
    while time.monotonic() < deadline:
        st = _get_setup_state(ticker)
        status = str(st.get("status", "")).lower()
        if status == "completed":
            sim_id = str(st.get("simulation_id", "")).strip()
            if sim_id:
                return sim_id
            return None
        if status == "failed":
            return None
        time.sleep(0.35)
    return None


def _save_cache(cache: dict):
    try:
        path = os.path.abspath(_CACHE_PATH)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception:
        pass


def _api(method: str, path: str, deadline: Optional[float] = None, **kwargs) -> dict:
    base = MIROFISH_API_BASE.rstrip("/")
    url = f"{base}{path}"
    timeout = kwargs.pop("timeout", MIROFISH_REQUEST_TIMEOUT_SEC)
    if deadline is not None:
        _ensure_time_left(deadline, f"calling {path}")
        timeout = min(int(timeout), max(1, _remaining_sec(deadline)))
    timeout = max(1, int(timeout))

    result_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def _request_runner():
        try:
            resp = requests.request(method=method, url=url, timeout=timeout, **kwargs)
            result_q.put(("ok", resp))
        except Exception as exc:
            result_q.put(("err", exc))

    t = threading.Thread(target=_request_runner, daemon=True)
    t.start()
    t.join(timeout=timeout)
    if t.is_alive():
        raise TimeoutError(f"HTTP timeout after {timeout}s for {path}")

    kind, payload = result_q.get_nowait()
    if kind == "err":
        raise payload
    resp = payload
    if resp.status_code >= 400:
        body = ""
        try:
            body = (resp.text or "")[:1200]
        except Exception:
            body = ""
        raise RuntimeError(f"HTTP {resp.status_code} for {path}: {body}".strip())
    data = resp.json() if resp.content else {}
    if isinstance(data, dict) and data.get("success") is False:
        raise RuntimeError(str(data.get("error", "MiroFish API error")))
    return data if isinstance(data, dict) else {}


def _wait_task(task_id: str, timeout_sec: int, status_cb: Optional[Callable[[str], None]] = None, deadline: Optional[float] = None) -> dict:
    started = time.time()
    local_deadline = time.monotonic() + max(1, int(timeout_sec))
    beat = 0
    while True:
        if time.monotonic() >= local_deadline:
            raise TimeoutError(f"MiroFish task timed out: {task_id}")
        if deadline is not None:
            _ensure_time_left(deadline, f"waiting for task {task_id}")

        data = _api("GET", f"/api/graph/task/{task_id}", deadline=deadline)
        task = data.get("data") or {}
        status = str(task.get("status", "")).lower()
        if status in ("completed", "success"):
            return task
        if status in ("failed", "error"):
            raise RuntimeError(task.get("message") or task.get("error") or "MiroFish task failed")
        beat += 1
        if beat % 5 == 0:
            elapsed = int(time.time() - started)
            _notify(status_cb, f"MiroFish graph build in progress... {elapsed}s")
        sleep_for = 2.0
        if deadline is not None:
            sleep_for = min(sleep_for, max(0.1, float(_remaining_sec(deadline))))
        time.sleep(sleep_for)


def _build_doc_text(ticker: str, stock_data: dict, signals: list[dict], news_items: list[dict]) -> str:
    top_news = "\n".join(
        f"- {str(n.get('title', ''))[:120]} ({n.get('source', 'Unknown')})"
        for n in news_items[:6]
    )
    top_signals = "\n".join(
        f"- {str(s.get('type', 'Signal'))[:40]}: {str(s.get('short', s.get('value', '')) )[:120]}"
        for s in signals[:6]
    )

    return (
        f"Ticker: {ticker}\n"
        f"Price: {stock_data.get('price', 'N/A')}\n"
        f"Change%: {stock_data.get('change_pct', 'N/A')}\n"
        f"SMA20/SMA50/SMA200: {stock_data.get('sma20', 'N/A')}/{stock_data.get('sma50', 'N/A')}/{stock_data.get('sma200', 'N/A')}\n"
        f"ATR14: {stock_data.get('atr14', 'N/A')}\n"
        f"Volume: {stock_data.get('volume', 'N/A')}\n\n"
        "Technical signals:\n"
        f"{top_signals or '- none'}\n\n"
        "News headlines:\n"
        f"{top_news or '- none'}\n"
    )


def _build_compact_doc_text(ticker: str, stock_data: dict, signals: list[dict], news_items: list[dict]) -> str:
    """Ultra-light document for ontology retry when model/backend is unstable."""
    sig_chunks = []
    for s in signals[:3]:
        sig_type = str(s.get("type", "Signal"))[:32]
        sig_short = str(s.get("short", s.get("value", "")))[:64]
        sig_chunks.append(f"{sig_type}:{sig_short}")
    news_chunks = [str(n.get("title", ""))[:90] for n in news_items[:3]]

    return (
        f"Ticker={ticker};Price={stock_data.get('price', 'N/A')};Change={stock_data.get('change_pct', 'N/A')}%;"
        f"SMA20={stock_data.get('sma20', 'N/A')};SMA50={stock_data.get('sma50', 'N/A')};SMA200={stock_data.get('sma200', 'N/A')};"
        f"ATR14={stock_data.get('atr14', 'N/A')};Volume={stock_data.get('volume', 'N/A')}.\n"
        f"Signals: {' | '.join(sig_chunks) if sig_chunks else 'none'}.\n"
        f"News: {' | '.join(news_chunks) if news_chunks else 'none'}."
    )


def _ensure_simulation(
    ticker: str,
    stock_data: dict,
    signals: list[dict],
    news_items: list[dict],
    status_cb: Optional[Callable[[str], None]] = None,
    deadline: Optional[float] = None,
) -> tuple[str, dict]:
    cache = _load_cache()
    ticker_key = _ticker_key(ticker)
    cached_id = _try_get_cached_simulation(ticker_key, deadline, status_cb)
    if cached_id:
        return cached_id, cache

    doc_text = _build_doc_text(ticker_key, stock_data, signals, news_items)
    compact_doc = _build_compact_doc_text(ticker_key, stock_data, signals, news_items)
    project_name = f"TradeWatch {ticker_key}"
    requirement = (
        f"Create minimal robust ontology for {ticker_key} market sentiment simulation. "
        "Keep entities and relationships concise and stable."
    )

    def _generate_ontology(payload_text: str, payload_requirement: str, payload_context: str) -> dict:
        file_bytes = io.BytesIO(payload_text.encode("utf-8"))
        files = {"files": (f"{ticker_key}.txt", file_bytes, "text/plain")}
        form = {
            "simulation_requirement": payload_requirement,
            "project_name": project_name,
            "additional_context": payload_context,
        }
        return _api(
            "POST",
            "/api/graph/ontology/generate",
            files=files,
            data=form,
            timeout=MIROFISH_REQUEST_TIMEOUT_SEC,
            deadline=deadline,
        )

    print("[MiroFish] Step 1/5: Generating ontology...")
    _notify(status_cb, "MiroFish step 1/5: generating ontology...")
    if deadline is not None:
        _ensure_time_left(deadline, "generating ontology")
    try:
        # Use compact payload first for faster, more reliable ontology generation.
        ont = _generate_ontology(
            compact_doc,
            requirement,
            "Compact payload from TradeWatch for low-latency setup.",
        )
    except Exception as e:
        print(f"[MiroFish] Compact ontology generation failed, retrying full mode: {e}")
        _notify(status_cb, "MiroFish compact ontology failed, retrying full mode...")
        full_requirement = (
            f"Simulate market participant sentiment for {ticker_key}. "
            "Classify stance as bullish, bearish, or neutral with concise reasons."
        )
        if deadline is not None:
            _ensure_time_left(deadline, "retrying ontology generation")
        ont = _generate_ontology(
            doc_text,
            full_requirement,
            "Generated from live TradeWatch analysis snapshot.",
        )
    project_id = ((ont.get("data") or {}).get("project_id"))
    if not project_id:
        raise RuntimeError("MiroFish ontology generation did not return project_id")
    print(f"[MiroFish] Ontology ready. project_id={project_id}")
    _notify(status_cb, "MiroFish ontology ready.")

    print("[MiroFish] Step 2/5: Building graph...")
    _notify(status_cb, "MiroFish step 2/5: building graph...")
    bld = _api(
        "POST",
        "/api/graph/build",
        json={"project_id": project_id, "graph_name": project_name},
        timeout=MIROFISH_REQUEST_TIMEOUT_SEC,
        deadline=deadline,
    )
    task_id = ((bld.get("data") or {}).get("task_id"))
    if not task_id:
        raise RuntimeError("MiroFish graph build did not return task_id")
    print(f"[MiroFish] Graph build task queued: {task_id}")

    print("[MiroFish] Step 3/5: Waiting for graph build completion...")
    _notify(status_cb, "MiroFish step 3/5: waiting for graph build...")
    _wait_task(task_id, timeout_sec=MIROFISH_MAX_SETUP_WAIT_SEC, status_cb=status_cb, deadline=deadline)
    print("[MiroFish] Graph build complete.")
    _notify(status_cb, "MiroFish graph build complete.")

    proj = _api("GET", f"/api/graph/project/{project_id}", deadline=deadline)
    graph_id = ((proj.get("data") or {}).get("graph_id"))
    if not graph_id:
        raise RuntimeError("MiroFish project has no graph_id after build")
    print(f"[MiroFish] Graph ready. graph_id={graph_id}")
    _notify(status_cb, "MiroFish graph ready.")

    print("[MiroFish] Step 4/5: Creating simulation...")
    _notify(status_cb, "MiroFish step 4/5: creating simulation...")
    sim = _api(
        "POST",
        "/api/simulation/create",
        json={"project_id": project_id, "graph_id": graph_id},
        timeout=MIROFISH_REQUEST_TIMEOUT_SEC,
        deadline=deadline,
    )
    simulation_id = ((sim.get("data") or {}).get("simulation_id"))
    if not simulation_id:
        raise RuntimeError("MiroFish simulation create did not return simulation_id")
    print(f"[MiroFish] Simulation created: {simulation_id}")
    _notify(status_cb, f"MiroFish simulation created: {simulation_id}")

    print("[MiroFish] Preparing simulation memory...")
    _notify(status_cb, "MiroFish preparing simulation memory...")
    prep = _api(
        "POST",
        "/api/simulation/prepare",
        json={"simulation_id": simulation_id, "use_llm_for_profiles": False},
        timeout=MIROFISH_REQUEST_TIMEOUT_SEC,
        deadline=deadline,
    )
    prep_data = prep.get("data") or {}
    prep_task = prep_data.get("task_id")
    if not prep_data.get("already_prepared"):
        started = time.time()
        tick = 0
        while time.time() - started < MIROFISH_MAX_SETUP_WAIT_SEC:
            st = _api(
                "POST",
                "/api/simulation/prepare/status",
                json={"simulation_id": simulation_id, "task_id": prep_task},
                timeout=MIROFISH_REQUEST_TIMEOUT_SEC,
                deadline=deadline,
            )
            st_data = st.get("data") or {}
            status = str(st_data.get("status", "")).lower()
            if status in ("ready", "completed"):
                print("[MiroFish] Simulation preparation complete.")
                _notify(status_cb, "MiroFish simulation memory ready.")
                break
            if status in ("failed", "error"):
                raise RuntimeError(st_data.get("error") or st_data.get("message") or "MiroFish could not prepare the simulation")
            tick += 1
            if tick % 5 == 0:
                elapsed = int(time.time() - started)
                print(f"[MiroFish] Still preparing... status={status or 'pending'} elapsed={elapsed}s")
                _notify(status_cb, f"MiroFish preparing... {elapsed}s")
            sleep_for = 2.0
            if deadline is not None:
                sleep_for = min(sleep_for, max(0.1, float(_remaining_sec(deadline))))
            time.sleep(sleep_for)
        else:
            raise TimeoutError("MiroFish took too long to prepare the simulation")

    print("[MiroFish] Step 5/5: Starting simulation runtime...")
    _notify(status_cb, "MiroFish step 5/5: starting runtime...")
    _api(
        "POST",
        "/api/simulation/start",
        json={
            "simulation_id": simulation_id,
            "platform": _SIMULATION_PLATFORM,
            "max_rounds": _SIMULATION_MAX_ROUNDS,
            "enable_graph_memory_update": False,
            "force": False,
        },
        timeout=MIROFISH_REQUEST_TIMEOUT_SEC,
        deadline=deadline,
    )
    print("[MiroFish] Simulation runtime started.")
    _notify(status_cb, "MiroFish runtime started.")
    _wait_until_interviewable(simulation_id, status_cb, deadline)

    cache[ticker_key] = {
        "project_id": project_id,
        "graph_id": graph_id,
        "simulation_id": simulation_id,
        "updated_at": int(time.time()),
    }
    _save_cache(cache)
    return simulation_id, cache


def _wait_until_interviewable(
    simulation_id: str,
    status_cb: Optional[Callable[[str], None]] = None,
    deadline: Optional[float] = None,
):
    """Wait for the rounds to finish. Interviews sent before that are rejected."""
    if deadline is None:
        deadline = _new_deadline(MIROFISH_MAX_SETUP_WAIT_SEC)
    while not _env_alive(simulation_id, deadline):
        run = (_api("GET", f"/api/simulation/{simulation_id}/run-status", deadline=deadline).get("data") or {})
        if str(run.get("runner_status", "")).lower() in ("failed", "stopped"):
            raise RuntimeError(run.get("error") or "MiroFish simulation stopped before it finished")
        _notify(status_cb, f"MiroFish: round {run.get('current_round', 0)} of {run.get('total_rounds', '?')}...")
        _ensure_time_left(deadline, "running the simulation")
        time.sleep(min(2.0, max(0.1, float(_remaining_sec(deadline)))))


_ANSWER = re.compile(
    r"STANCE\s*=\s*(BULLISH|BEARISH|NEUTRAL)\s*;\s*CONF\s*=\s*(\d{1,3})\s*%?\s*;\s*REASON\s*=\s*(\S.*)",
    re.IGNORECASE | re.DOTALL,
)


def _parse_answer(text: str) -> Optional[tuple[str, int, str]]:
    """Read an agent's answer, or return None so a malformed one is never counted as a vote."""
    match = _ANSWER.search(text or "")
    if not match or int(match.group(2)) > 100:
        return None
    return match.group(1).lower(), int(match.group(2)), match.group(3).strip()


def diagnose_mirofish() -> dict[str, str]:
    """
    Run a quick diagnostic and return a dict of {check: status_string}.
    Called at startup (non-blocking) to surface the real failure reason.
    """
    results: dict[str, str] = {}

    # 1. Backend reachable?
    try:
        import requests as _req
        r = _req.get(f"{MIROFISH_API_BASE}/health", timeout=4)
        if r.status_code < 400:
            results["backend"] = f"OK ({MIROFISH_API_BASE})"
        else:
            results["backend"] = f"HTTP {r.status_code} — is run.py running?"
    except Exception as e:
        results["backend"] = f"UNREACHABLE — {type(e).__name__}: {e}"
        results["backend"] += (
            f"\n  Fix: run 'python MiroFish-Offline/backend/run.py' in a terminal."
        )
        # Continue checking -- user needs to know about Neo4j even if backend is down

    # 2. Neo4j reachable?
    try:
        import requests as _req
        neo = MIROFISH_API_BASE.replace("5001", "7474")  # Neo4j browser default
        r = _req.get(f"{neo}/", timeout=3)
        results["neo4j"] = "OK (port 7474 reachable)"
    except Exception as e:
        results["neo4j"] = (
            f"UNREACHABLE — {type(e).__name__}"
            "\n  Fix: docker run -d --name neo4j -p 7474:7474 -p 7687:7687"
            " -e NEO4J_AUTH=neo4j/mirofish neo4j:5.15-community"
        )

    # 3. Ollama reachable + required models present?
    try:
        import requests as _req
        r = _req.get("http://127.0.0.1:11434/api/tags", timeout=4)
        if r.status_code == 200:
            models = [m["name"] for m in (r.json().get("models") or [])]
            missing = []
            for needed in ("qwen2.5:32b", "nomic-embed-text"):
                found = any(needed.split(":")[0] in m for m in models)
                if not found:
                    missing.append(needed)
            if missing:
                results["ollama_models"] = (
                    f"Ollama OK but missing: {', '.join(missing)}"
                    f"\n  Fix: ollama pull {missing[0]}"
                )
            else:
                results["ollama_models"] = f"OK — {len(models)} model(s) loaded"
        else:
            results["ollama_models"] = f"Ollama HTTP {r.status_code}"
    except Exception as e:
        results["ollama_models"] = (
            f"Ollama UNREACHABLE — {type(e).__name__}"
            "\n  Fix: install Ollama from ollama.com and run 'ollama serve'"
        )

    # 4. MiroFish .env exists?
    import pathlib
    env_path = pathlib.Path(__file__).parent.parent / "MiroFish-Offline" / ".env"
    if env_path.exists():
        results["env_file"] = f"OK ({env_path})"
    else:
        example = env_path.parent / ".env.example"
        if example.exists():
            import shutil
            shutil.copy(str(example), str(env_path))
            results["env_file"] = f"Created from .env.example → {env_path}"
        else:
            results["env_file"] = f"MISSING — create {env_path}"

    return results


def _print_diagnosis() -> bool:
    """Print MiroFish diagnostic. Returns True if backend is healthy."""
    diag = diagnose_mirofish()
    backend_ok = diag.get("backend", "").startswith("OK")
    if not backend_ok:
        # Write via buffer to avoid UnicodeEncodeError on Windows CP1252
        import sys

        def _w(text):
            try:
                sys.stdout.buffer.write((text + '\n').encode('utf-8', errors='replace'))
                sys.stdout.buffer.flush()
            except Exception:
                pass

        _w("")
        _w("[MiroFish Diagnosis]")
        for check, status in diag.items():
            ok = status.startswith("OK") or status.startswith("Created")
            marker = "[OK]" if ok else "[X] "
            for i, line in enumerate(status.splitlines()):
                prefix = f'  {marker} {check}: ' if i == 0 else '        '
                _w(prefix + line)
        _w("")
        _w("  >> To enable MiroFish, start Neo4j (Docker required):")
        _w("     docker run -d --name neo4j -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/mirofish neo4j:5.15-community")
        _w("  Then restart run.bat. Local-agent fallback active until then.")
        _w("")
    return backend_ok

def get_mirofish_positions(
    ticker: str,
    stock_data: dict,
    signals: list[dict],
    news_items: list[dict],
    status_cb: Optional[Callable[[str], None]] = None,
    max_wait_sec: Optional[int] = None,
) -> Optional[dict]:
    """
    Return real MiroFish-derived stance payload or None on any error.
    """
    try:
        deadline = _new_deadline(max_wait_sec or MIROFISH_MAX_SETUP_WAIT_SEC)
        print(f"[MiroFish] Starting: ticker={ticker}")
        _notify(status_cb, f"MiroFish: starting simulation for {ticker}...")
        # Quick health check with diagnosis on failure
        print(f"[MiroFish] Health check on {MIROFISH_API_BASE}/health...")
        _notify(status_cb, "MiroFish: health check...")
        try:
            _api("GET", "/health", timeout=5, deadline=deadline)
        except Exception as health_err:
            print(f"[MiroFish] Backend unreachable: {health_err}")
            _print_diagnosis()
            _notify(status_cb, "MiroFish offline — using local agents.")
            return None
        print(f"[MiroFish] Health OK")
        _notify(status_cb, "MiroFish: backend healthy.")

        simulation_id = _try_get_cached_simulation(ticker=ticker, deadline=deadline, status_cb=status_cb)
        if not simulation_id:
            _start_setup_job(
                ticker=ticker,
                stock_data=stock_data,
                signals=signals,
                news_items=news_items,
                status_cb=status_cb,
            )
            inline_wait = min(max(0, int(MIROFISH_SETUP_INLINE_WAIT_SEC)), max(1, _remaining_sec(deadline)))
            if inline_wait > 0:
                _notify(status_cb, f"MiroFish: warming up live simulation (waiting up to {inline_wait}s)...")
                simulation_id = _wait_for_setup_ready(ticker=ticker, wait_sec=inline_wait)

            if not simulation_id:
                st = _get_setup_state(ticker)
                st_status = str(st.get("status", "running")).lower()
                if st_status == "failed":
                    _notify(status_cb, f"MiroFish warm-up failed: {st.get('error', 'unknown error')}")
                else:
                    _notify(status_cb, "MiroFish warm-up still running; using local agents for now.")
                return None

        print(f"[MiroFish] Simulation ID: {simulation_id}")
        _notify(status_cb, f"MiroFish: simulation ready ({simulation_id}).")

        prompt = (
            f"Give your current view on {ticker}. "
            f"Latest data: {_build_compact_doc_text(ticker, stock_data, signals, news_items)} "
            "Reply with exactly this format on ONE line: "
            "STANCE=<BULLISH|BEARISH|NEUTRAL>;CONF=<0-100>;REASON=<your analysis in up to 60 words, "
            "covering price trend, key technical levels, momentum, and catalyst if any>."
        )

        print(f"[MiroFish] Calling interview...")
        _notify(status_cb, "MiroFish: running agent interviews...")
        _ensure_time_left(deadline, "running interviews")
        remaining = max(10, _remaining_sec(deadline))
        interview_timeout = min(MIROFISH_MAX_INTERVIEW_WAIT_SEC, remaining)
        interview = _api(
            "POST",
            "/api/simulation/interview/all",
            json={
                "simulation_id": simulation_id,
                "prompt": prompt,
                "platform": _SIMULATION_PLATFORM,
                "timeout": interview_timeout,
            },
            timeout=interview_timeout + 5,
            deadline=deadline,
        )
        print(f"[MiroFish] Interview response received")
        _notify(status_cb, "MiroFish: interview complete.")

        result = (((interview.get("data") or {}).get("result") or {}).get("results") or {})
        if not result:
            print(f"[MiroFish] No results in interview response")
            return None

        agents = []
        bullish = bearish = neutral = unreadable = 0
        for key, row in list(result.items())[:80]:
            if not isinstance(row, dict):
                continue
            aid = row.get("agent_id")
            platform = row.get("platform", "")
            answer = _parse_answer(str(row.get("response") or ""))
            if answer is None:
                unreadable += 1
                continue
            stance, conf, reason = answer
            if stance == "bullish":
                bullish += 1
            elif stance == "bearish":
                bearish += 1
            else:
                neutral += 1
            agents.append({
                "name": f"Agent {aid} ({platform})",
                "horizon": "MiroFish Simulation",
                "profile": "Live simulation persona",
                "score": 0.6 if stance == "bullish" else -0.6 if stance == "bearish" else 0.0,
                "reason": reason[:500],
                "stance": stance,
                "confidence": conf,
                "playbook": "Use with technical confirmation from chart structure.",
            })

        if not agents:
            raise RuntimeError(f"none of the {unreadable} agents gave a readable answer")
        if unreadable:
            _notify(status_cb, f"MiroFish: ignored {unreadable} unreadable answers.")

        total = len(agents)
        edge = (bullish - bearish) / total
        consensus = "bullish" if edge > 0.12 else "bearish" if edge < -0.12 else "neutral"
        consensus_conf = max(45, min(95, int(55 + abs(edge) * 40)))
        action = "Bias Buy" if consensus == "bullish" else "Bias Sell" if consensus == "bearish" else "Wait"

        return {
            "ticker": ticker,
            "source": "mirofish-live",
            "simulation_id": simulation_id,
            "consensus": consensus,
            "consensus_action": action,
            "consensus_score": round(edge, 3),
            "consensus_confidence": consensus_conf,
            "votes": {
                "bullish": bullish,
                "bearish": bearish,
                "neutral": neutral,
            },
            "summary": {
                "signal_bulls": 0,
                "signal_bears": 0,
                "news_pos": 0,
                "news_neg": 0,
                "change_pct": _safe_float(stock_data.get("change_pct")),
                "atr_pct": round((_safe_float(stock_data.get("atr14")) / max(0.0001, _safe_float(stock_data.get("price"), 1.0))) * 100, 2),
                "vol_ratio": round(_safe_float(stock_data.get("volume")) / max(1.0, _safe_float(stock_data.get("avg_volume"), 1.0)), 2),
                "beta": round(_safe_float(stock_data.get("beta"), 1.0), 2),
                "instability": round(abs(edge), 2),
            },
            "guidance": (
                f"Consensus from {len(agents)} MiroFish agents"
                + (f" ({unreadable} gave unreadable answers and were not counted)" if unreadable else "")
                + ". Confirm with your chart levels."
            ),
            "top_signals": [
                {
                    "type": "MiroFish Live Consensus",
                    "short": f"{consensus.title()} / {consensus_conf}% / sim {simulation_id}",
                    "bullish": True if consensus == "bullish" else False if consensus == "bearish" else None,
                }
            ],
            "agents": agents[:24],
        }
    except Exception as e:
        print(f"[MiroFish ERROR] {type(e).__name__}: {str(e)}")
        _notify(status_cb, f"MiroFish error: {type(e).__name__}: {str(e)}")
        import traceback
        traceback.print_exc()
        return None
