"""In-process fake of the agent API the bridge speaks to (Hermes Runs API): a tiny threading HTTP server
with the documented shapes. Task words "APPROVE"/"SLOW" pick a scenario; so do FakeHermes.mismatch/.refuse."""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "test-key"


class _Base(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def _auth_ok(self) -> bool:
        return self.headers.get("Authorization") == f"Bearer {KEY}"

    def _json(self, status: int, doc) -> None:
        body = json.dumps(doc).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")      # no keep-alive: httpx must not reuse a socket this server closes
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        cached = getattr(self, "_cached_body", None)
        if cached is not None:
            return cached
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            doc = json.loads(raw or b"{}")
        except ValueError:
            doc = {}
        self._cached_body = doc if isinstance(doc, dict) else {}
        return self._cached_body


# ───────────────────────────── Hermes ─────────────────────────────

class FakeHermes:
    def __init__(self):
        self.runs: dict[str, dict] = {}
        self.mismatch: set[str] = set()      # session ids another Hermes home created (409 profile_mismatch)
        self.refuse = None                   # (status, code): refuse every new run, e.g. (429, "concurrent_run_limit")
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()

    def _emit(self, run: dict, name: str, data: dict):
        with self.lock:
            run["events"].append((name, data))

    def _work(self, run_id: str):
        run = self.runs[run_id]
        text = run["input"]
        time.sleep(0.1)
        self._emit(run, "tool.started", {"tool": "terminal", "preview": "echo hi"})
        if "SLOW" in text:
            for _ in range(30):
                if run["status"] == "cancelled":
                    self._emit(run, "run.cancelled", {})
                    return
                time.sleep(0.1)
        if "APPROVE" in text:
            run["status"] = "waiting_for_approval"
            run["pending_controls"] = [{"prompt_id": "p1", "execution_generation": 1, "kind": "approval",
                                        "text": "delete old-notes.txt?"}]
            self._emit(run, "approval.request", {"request_id": "p1", "tool": "terminal"})
            if not run["decided"].wait(5):
                run["status"] = "failed"
                self._emit(run, "run.failed", {"error": "approval timed out"})
                return
            run["pending_controls"] = []
            if run["choice"] != "once":
                run["status"] = "failed"
                self._emit(run, "run.failed", {"error": "BLOCKED: denied"})
                return
        self._emit(run, "tool.completed", {"tool": "terminal", "preview": "hi", "error": False})
        if "ASKCITY" in text:
            run["output"] = "I opened the map, but I need to know where you are.\n\nWhich city are you in?"
        elif text.startswith("Kyoto"):
            run["output"] = "Golden Dragon, Kyoto — 5 minutes away, open till 22:00."
        else:
            run["output"] = "approved-done" if "APPROVE" in text else "The answer is 4"
        run["status"] = "completed"
        self._emit(run, "run.completed", {"output": run["output"]})

    def _handler(self):
        fake = self

        class Handler(_Base):
            def do_POST(self):
                self._body()                       # consume the request first, or a 401 races the client's write
                if not self._auth_ok():
                    return self._json(401, {"error": "unauthorized"})
                parts = self.path.split("/")
                if self.path == "/v1/runs":
                    body = self._body()
                    if body.get("session_id") in fake.mismatch:
                        return self._json(409, {"error": {"code": "profile_mismatch",
                                                          "message": "this session belongs to another Hermes profile"}})
                    if fake.refuse:
                        status, code = fake.refuse
                        return self._json(status, {"error": {"code": code, "message": f"refused ({code})"}})
                    run_id = "run_" + uuid.uuid4().hex[:6]
                    fake.runs[run_id] = {"input": body.get("input", ""), "session_id": body.get("session_id"),
                                         "status": "running", "output": None, "events": [],
                                         "pending_controls": [], "decided": threading.Event(), "choice": None,
                                         "stopped": False, "instructions": body.get("instructions")}
                    threading.Thread(target=fake._work, args=(run_id,), daemon=True).start()
                    return self._json(200, {"run_id": run_id, "status": "started"})
                if len(parts) == 5 and parts[1] == "v1" and parts[2] == "runs":
                    run = fake.runs.get(parts[3])
                    if run is None:
                        return self._json(404, {"error": "no such run"})
                    if parts[4] == "approval":
                        body = self._body()
                        if body.get("request_id") != "p1" or body.get("execution_generation") != 1:
                            return self._json(409, {"error": "stale"})
                        run["choice"] = body.get("choice")
                        run["status"] = "running"
                        run["decided"].set()
                        return self._json(200, {"ok": True})
                    if parts[4] == "stop":
                        run["status"] = "cancelled"
                        return self._json(200, {"status": "stopping"})
                return self._json(404, {"error": "unknown"})

            def do_GET(self):
                if self.path == "/health":          # no auth, like the real one
                    return self._json(200, {"status": "ok", "platform": "hermes-agent", "version": "fake"})
                if not self._auth_ok():
                    return self._json(401, {"error": "unauthorized"})
                if self.path == "/health/detailed":
                    return self._json(200, {"gateway_running": True})
                parts = self.path.split("?")[0].split("/")
                if len(parts) >= 4 and parts[1] == "v1" and parts[2] == "runs":
                    run = fake.runs.get(parts[3])
                    if run is None:
                        return self._json(404, {"error": "no such run"})
                    if len(parts) == 4:
                        return self._json(200, {"object": "hermes.run", "run_id": parts[3], "status": run["status"],
                                                "output": run["output"], "pending_controls": run["pending_controls"],
                                                "usage": {"input_tokens": 1200, "output_tokens": 34, "total_tokens": 1234}})
                    if parts[4] == "events":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        sent = 0
                        deadline = time.time() + 20
                        while time.time() < deadline:
                            with fake.lock:
                                pending = run["events"][sent:]
                            for name, data in pending:
                                self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode("utf-8"))
                                self.wfile.flush()
                                sent += 1
                                if name.startswith("run."):
                                    return
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            time.sleep(0.05)
                        return
                return self._json(404, {"error": "unknown"})

        return Handler
