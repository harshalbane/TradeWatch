"""Checks the MiroFish client against a fake server that follows the real one's rules."""

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from analysis import mirofish_bridge as bridge

GOOD = "STANCE=BULLISH;CONF=70;REASON=Holding support while bears lose control."


class FakeMiroFish(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.answers = [GOOD, "STANCE=BEARISH;CONF=55;REASON=Weak volume.", "I like it, 90 percent!", None]
        self.polls_until_alive = 2
        self.alive = False
        self.prepare_status = "ready"
        self.runner_status = "running"
        self.calls: list[tuple[str, dict]] = []

    def reply(self, path: str, body: dict) -> dict:
        name = path.rsplit("/", 1)[-1]
        if name == "generate":
            return {"project_id": "p"}
        if name == "build":
            return {"task_id": "t"}
        if name == "t":
            return {"status": "completed"}
        if name == "p":
            return {"graph_id": "g"}
        if name == "create":
            return {"simulation_id": "s"}
        if name == "prepare":
            return {"task_id": "t2"}
        if path.endswith("/prepare/status"):
            return {"status": self.prepare_status, "error": "model refused"}
        if name == "env-status":
            if any(path.endswith("/start") for path, _ in self.calls):
                self.polls_until_alive -= 1
                self.alive = self.alive or self.polls_until_alive < 0
            return {"env_alive": self.alive}
        if name == "run-status":
            return {"runner_status": self.runner_status, "error": "crashed", "current_round": 1, "total_rounds": 3}
        if name == "all":
            if not self.alive:
                raise ValueError("Simulation environment not running")
            return {"result": {"results": {
                f"reddit_{i}": {"agent_id": i, "platform": "reddit", "response": text}
                for i, text in enumerate(self.answers)
            }}}
        return {}


class Handler(BaseHTTPRequestHandler):
    server: FakeMiroFish

    def handle_request_body(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(raw) if self.headers.get("Content-Type") == "application/json" and raw else {}
        self.server.calls.append((self.path, body))
        try:
            code, payload = 200, {"success": True, "data": self.server.reply(self.path, body)}
        except ValueError as exc:
            code, payload = 400, {"success": False, "error": str(exc)}
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = handle_request_body

    def log_message(self, *args) -> None:
        pass


class MiroFishBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeMiroFish()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.cache = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cache.json"
        bridge._SETUP_JOBS.clear()
        for name, value in {
            "MIROFISH_API_BASE": f"http://127.0.0.1:{self.server.server_port}",
            "_CACHE_PATH": str(self.cache),
        }.items():
            self.enterContext(patch.object(bridge, name, value))
        self.enterContext(patch.object(bridge.time, "sleep", lambda _: threading.Event().wait(0.01)))
        self.messages: list[str] = []

    def ask(self) -> dict | None:
        with patch("builtins.print"), patch("traceback.print_exc"):
            return bridge.get_mirofish_positions("ABC", {"price": 12.5}, [], [], self.messages.append, max_wait_sec=20)

    def test_waits_for_the_simulation_and_counts_only_readable_answers(self) -> None:
        result = self.ask()
        self.assertIsNotNone(result, self.messages)
        self.assertEqual(result["votes"], {"bullish": 1, "bearish": 1, "neutral": 0})
        self.assertEqual(result["agents"][0]["stance"], "bullish")
        self.assertIn("2 gave unreadable answers", result["guidance"])

        sent = dict(self.server.calls)
        start = sent["/api/simulation/start"]
        self.assertEqual((start["platform"], start["max_rounds"], start["enable_graph_memory_update"]), ("reddit", 3, False))
        self.assertIn("Price=12.5", sent["/api/simulation/interview/all"]["prompt"])

    def test_reports_failure_instead_of_voting_when_no_answer_is_readable(self) -> None:
        self.server.answers = ["BULLISH", "", None]
        self.assertIsNone(self.ask())
        self.assertIn("none of the 3 agents gave a readable answer", self.messages[-1])

    def test_stops_when_preparation_or_the_run_fails(self) -> None:
        self.server.prepare_status = "failed"
        self.assertIsNone(self.ask())
        self.assertIn("MiroFish warm-up failed: model refused", self.messages)

        self.server.prepare_status, self.server.runner_status, self.server.polls_until_alive = "ready", "failed", 99
        self.assertIsNone(self.ask())
        self.assertIn("MiroFish warm-up failed: crashed", self.messages)

    def test_reuses_only_recent_simulations_that_still_answer(self) -> None:
        now = bridge.time.time()
        self.server.alive = True
        for age, expected in ((60, "s"), (bridge._SIMULATION_MAX_AGE_SEC + 60, None)):
            self.cache.write_text(json.dumps({"ABC": {"simulation_id": "s", "updated_at": now - age}}))
            self.assertEqual(bridge._try_get_cached_simulation("abc", None), expected)
        self.server.alive = False
        self.cache.write_text(json.dumps({"ABC": {"simulation_id": "s", "updated_at": now}}))
        self.assertIsNone(bridge._try_get_cached_simulation("ABC", None))


if __name__ == "__main__":
    unittest.main()
