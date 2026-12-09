"""QA harness for Hearthside.

Runs against an isolated copy of the stack (default /tmp/hs-qa) so the real memory, reminders
and documents are never touched. It starts/stops the stack, connects a Socket.IO client the way
her page and the Telegram adapter do, records every turn's events, and calls the gateway routes
with the X-Hearthside-Action guard.

Never prints or stores config/settings.json or config/mcp_servers.json: the only fields read are
the persona name, and the user name/city -- used to redact them out of every transcript.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(os.environ.get("QA_ROOT", "/tmp/hs-qa"))
REPO = Path(os.environ.get("QA_REPO", "/home/adam/Documents/Code/Hearthside"))
BRAIN = os.environ.get("QA_BRAIN", "http://127.0.0.1:4328")
CHAT = os.environ.get("QA_CHAT", "http://127.0.0.1:4329")
EMBED = os.environ.get("QA_EMBED", "http://127.0.0.1:4331")
TTS = os.environ.get("QA_TTS", "http://127.0.0.1:4330")
ORIGIN = CHAT
PORTS = (4328, 4329, 4330, 4331)

OUT = REPO / "qa" / "out"
TRANSCRIPTS = OUT / "transcripts"
LOGS_OUT = OUT / "logs"
SHOTS = OUT / "shots"
for folder in (TRANSCRIPTS, LOGS_OUT, SHOTS):
    folder.mkdir(parents=True, exist_ok=True)

# ── secrets and personal data ────────────────────────────────────────────────────────────────
_SECRET_PATTERNS = [
    re.compile(r"nvapi-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"nvcf-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"hf_[A-Za-z0-9]{12,}"),
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{25,}\b"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}"),
]


def _app_fields() -> dict:
    """Only 'app' (persona_name / user_name / city), never the whole document."""
    try:
        doc = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8-sig"))
        app = doc.get("app") or {}
        return {k: str(app.get(k) or "") for k in ("persona_name", "user_name", "city")}
    except (OSError, ValueError):
        return {}


APP = _app_fields()
PERSONA = APP.get("persona_name") or "Companion"


def redact(value):
    """Every string that looks like a key, a token, a mail, or the user's own name/city."""
    if isinstance(value, str):
        text = value
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub("[redacted]", text)
        for key in ("user_name", "city"):
            needle = APP.get(key) or ""
            if len(needle) >= 2:
                text = re.sub(re.escape(needle), "[user]", text, flags=re.IGNORECASE)
        return text
    if isinstance(value, dict):
        return {redact(k): redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


# ── HTTP ─────────────────────────────────────────────────────────────────────────────────────
def http(method, url, payload=None, headers=None, timeout=90):
    """(status, parsed body). A JSON body is parsed; anything else comes back as text."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        req.add_header(name, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            status = response.status
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        status = error.code
    try:
        return status, json.loads(body) if body.strip()[:1] in ("{", "[") else body
    except ValueError:
        return status, body


def get(path, via_gateway=True, timeout=60):
    return http("GET", (CHAT if via_gateway else BRAIN) + path, timeout=timeout)


def act(path, payload, action, via_gateway=True, timeout=180):
    """A guarded write: the gateway wants Origin + the action header; the brain only the header."""
    headers = {"X-Hearthside-Action": action}
    if via_gateway:
        headers["Origin"] = ORIGIN
        url = CHAT + path
    else:
        url = BRAIN + path
    return http("POST", url, payload, headers=headers, timeout=timeout)


# ── the stack ───────────────────────────────────────────────────────────────────────────────
def _listeners():
    try:
        out = subprocess.run(["ss", "-ltn"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    found = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4:
            tail = parts[3].rsplit(":", 1)[-1]
            if tail.isdigit():
                found.add(int(tail))
    return found


def health(timeout=3):
    """{brain: bool, chat: bool, embedder: bool}."""
    result = {}
    for name, url in (("brain", BRAIN + "/api/health"), ("chat", CHAT + "/health"),
                      ("embedder", EMBED + "/health")):
        try:
            status, body = http("GET", url, timeout=timeout)
            result[name] = status == 200
        except Exception:
            result[name] = False
    return result


def wait_health(seconds=300, require=("brain", "chat")):
    deadline = time.monotonic() + seconds
    last = {}
    while time.monotonic() < deadline:
        last = health()
        if all(last.get(name) for name in require):
            return last
        time.sleep(2)
    return last


def start(wait=300):
    log = open(ROOT / "data" / "logs" / "qa-launcher-console.log", "ab")
    subprocess.Popen(["./hearthside.sh", "start"], cwd=str(ROOT), stdin=subprocess.DEVNULL,
                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    return wait_health(wait)


def stop(timeout=120):
    subprocess.run(["./hearthside.sh", "stop"], cwd=str(ROOT), stdin=subprocess.DEVNULL,
                   capture_output=True, text=True, timeout=timeout)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if not (set(PORTS) & _listeners()):
            return True
        time.sleep(1)
    return False


def leftover_pids():
    try:
        out = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in out.splitlines():
        match = re.search(r":(\d+)\s.*pid=(\d+)", line)
        if match and int(match.group(1)) in PORTS:
            found[int(match.group(1))] = int(match.group(2))
    return found


def force_clean():
    """Last resort for the harness only (a leftover port would block the next start)."""
    for pid in leftover_pids().values():
        subprocess.run(["kill", "-9", str(pid)], capture_output=True)
    time.sleep(2)
    return not (set(PORTS) & _listeners())


def restart(wait=300):
    stop()
    force_clean()
    return start(wait)


def settings_path():
    return ROOT / "config" / "settings.json"


def patch_settings(mutate):
    """Apply a change to the isolated settings.json without ever echoing it."""
    doc = json.loads(settings_path().read_text(encoding="utf-8-sig"))
    mutate(doc)
    tmp = settings_path().with_suffix(".json.qa")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, settings_path())


def mcp_servers():
    return json.loads((ROOT / "config" / "mcp_servers.json").read_text(encoding="utf-8-sig")).get("mcpServers") or {}


def patch_mcp(mutate):
    doc = json.loads((ROOT / "config" / "mcp_servers.json").read_text(encoding="utf-8-sig"))
    servers = doc.get("mcpServers") or {}
    mutate(servers)
    tmp = (ROOT / "config" / "mcp_servers.json.qa")
    tmp.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, ROOT / "config" / "mcp_servers.json")


def log_text(name):
    path = ROOT / "data" / "logs" / name
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def log_names():
    try:
        return sorted(path.name for path in (ROOT / "data" / "logs").iterdir() if path.suffix == ".log")
    except OSError:
        return []


# ── the Socket.IO stage (the same `message` path the Telegram adapter uses) ──────────────────
CONTRACT_MARKERS = [
    "[[SAY]]", "[[SAY_CONTINUE]]", "[[THINK]]", "[[THINK_MORE]]", "[[SFX:", "【", "】",
    "[ANALYSIS]", "[GUIDANCE]", "<HINT>", "<PLAN>", "<SPEAK>", "{", "}",
]
EMOTION_TAG = re.compile(r"\[[a-z]+_[a-z0-9]+\]")


class Recorder:
    """Every event of every turn, with monotonic timestamps."""

    def __init__(self):
        self.lock = threading.Lock()
        self.turns = {}

    def _turn(self, turn_id):
        return self.turns.setdefault(turn_id, {"events": [], "surface_chunks": [], "deep_chunks": [],
                                               "started": time.monotonic()})

    def register(self, turn_id):
        with self.lock:
            entry = self._turn(turn_id)
            entry["started"] = time.monotonic()
            return entry

    def handler(self, event):
        def handle(payload=None):
            payload = payload if isinstance(payload, dict) else {}
            turn_id = payload.get("turn_id")
            with self.lock:
                entry = self._turn(turn_id)
                entry["events"].append({"event": event, "data": payload, "t": time.monotonic()})
                if event == "surface_chunk":
                    entry["surface_chunks"].append(payload.get("text") or "")
                elif event == "deep_chunk":
                    entry["deep_chunks"].append(payload.get("text") or "")
        return handle

    def events(self, turn_id, event=None):
        with self.lock:
            entry = self.turns.get(turn_id) or {"events": [], "started": time.monotonic(),
                                                "surface_chunks": [], "deep_chunks": []}
            return [item for item in entry["events"] if event is None or item["event"] == event]

    def has(self, turn_id, event):
        return bool(self.events(turn_id, event))

    def entry(self, turn_id):
        with self.lock:
            return self.turns.get(turn_id) or {"events": [], "started": time.monotonic(),
                                               "surface_chunks": [], "deep_chunks": []}


class Stage:
    """One Socket.IO client. `channel=None` is her page; a channel name is the messenger adapter."""

    EVENTS = ("begin", "surface_chunk", "surface_done", "deep_chunk", "deep_done", "end", "error")

    def __init__(self, channel=None, url=None):
        import socketio

        self.channel = channel
        self.rec = Recorder()
        self.sio = socketio.Client(reconnection=False, request_timeout=30)
        for event in self.EVENTS:
            self.sio.on(event, self.rec.handler(event))
        self.url = url or BRAIN

    def connect(self, wait_timeout=15):
        auth = {"channel": self.channel} if self.channel else None
        self.sio.connect(self.url, auth=auth, transports=["websocket", "polling"], wait_timeout=wait_timeout)
        return self

    def close(self):
        try:
            self.sio.disconnect()
        except Exception:
            pass

    def send(self, text, voice=True, context="", turn_id=None, extra=None):
        """Emit one `message`; returns (turn_id, t0)."""
        turn_id = turn_id or str(uuid.uuid4())
        self.rec.register(turn_id)
        payload = {"text": text, "turn_id": turn_id}
        if not voice:
            payload["voice"] = False
        if self.channel:
            payload["channel"] = self.channel
        if context:
            payload["context"] = context
        if extra:
            payload.update(extra)
        t0 = time.monotonic()
        self.sio.emit("message", payload)
        return turn_id, t0

    def wait(self, turn_id, timeout=180, idle=75):
        """Wait for `end` (or `error`+`end`). Returns the turn result dict."""
        deadline = time.monotonic() + timeout
        last_change = time.monotonic()
        seen = 0
        while time.monotonic() < deadline:
            events = self.rec.events(turn_id)
            if len(events) != seen:
                seen, last_change = len(events), time.monotonic()
            if self.rec.has(turn_id, "end"):
                break
            if time.monotonic() - last_change > idle:
                break
            time.sleep(0.1)
        result = self.result(turn_id)
        if self.channel is None and result.get("ended"):
            # the page tells the brain its audio started (protect) and then drained (speech_done):
            # those two are what make the memory writer archive the turn
            try:
                self.sio.emit("protect", {})
                time.sleep(0.2)
                self.sio.emit("speech_done", {"turn_id": turn_id})
            except Exception:
                pass
        return result

    def result(self, turn_id):
        entry = self.rec.entry(turn_id)
        events = entry["events"]
        started = entry["started"]

        def first(event):
            for item in events:
                if item["event"] == event:
                    return item
            return None

        def last(event):
            found = None
            for item in events:
                if item["event"] == event:
                    found = item
            return found

        surface_done = (last("surface_done") or {}).get("data") or {}
        deep_done = (last("deep_done") or {}).get("data") or {}
        errors = [item["data"].get("message") for item in events if item["event"] == "error"]
        t_surface = (first("surface_done") or {}).get("t")
        t_deep = (first("deep_done") or {}).get("t")
        t_end = (last("end") or {}).get("t")
        return {
            "turn_id": turn_id,
            "surface": surface_done.get("reply") or "",
            "surface_raw": surface_done.get("raw") or "",
            "mode": surface_done.get("mode"),
            "tone": surface_done.get("tone"),
            "status": surface_done.get("status"),
            "reply_lang": surface_done.get("reply_lang") or (first("begin") or {}).get("data", {}).get("reply_lang"),
            "deep_speech": deep_done.get("speech") or "",
            "deep_thought": deep_done.get("thought") or "",
            "deep_raw": deep_done.get("raw") or "",
            "segments": deep_done.get("segments") or [],
            "errors": errors,
            "ended": bool(t_end),
            "ms_surface": round((t_surface - started) * 1000) if t_surface else None,
            "ms_deep": round((t_deep - started) * 1000) if t_deep else None,
            "ms_end": round((t_end - started) * 1000) if t_end else None,
            "event_names": [item["event"] for item in events],
        }

    def collect_open(self, seconds=5.0):
        """Watch for a turn she starts herself (no message sent)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            time.sleep(0.2)
        with self.rec.lock:
            return {tid: entry for tid, entry in self.rec.turns.items()}


def visible_text(result):
    """Every string a user would see or hear in a turn."""
    parts = [result.get("surface") or "", result.get("deep_speech") or ""]
    for segment in result.get("segments") or []:
        if isinstance(segment, dict):
            parts.append(str(segment.get("text") or segment.get("speech") or ""))
        else:
            parts.append(str(segment))
    return "\n".join(part for part in parts if part)


def tts_text(result):
    """What the voice server would be asked to say: the deep segments without their leading tag."""
    lines = []
    for segment in result.get("segments") or []:
        text = segment.get("text") if isinstance(segment, dict) else str(segment)
        if not text:
            continue
        lines.append(EMOTION_TAG.sub("", text, count=1).strip())
    return "\n".join(lines) or (result.get("deep_speech") or "")


def marker_leaks(text):
    return [marker for marker in CONTRACT_MARKERS if marker in (text or "")]


def save_transcript(name, payload):
    payload = redact(payload)
    payload.setdefault("saved_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
    path = TRANSCRIPTS / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def summary(result, limit=400):
    """A short, redacted evidence excerpt for the report."""
    pieces = []
    if result.get("surface"):
        pieces.append("surface: " + result["surface"])
    if result.get("deep_speech"):
        pieces.append("deep: " + result["deep_speech"])
    if result.get("errors"):
        pieces.append("errors: " + " | ".join(str(e) for e in result["errors"]))
    text = " / ".join(pieces)
    text = redact(" ".join(text.split()))
    return text[:limit]


def one_turn(stage, text, name=None, voice=True, timeout=180, extra=None):
    turn_id, _ = stage.send(text, voice=voice, extra=extra)
    result = stage.wait(turn_id, timeout=timeout)
    if name:
        save_transcript(name, {"input": text, "result": result})
    return result


if __name__ == "__main__":
    print(json.dumps({"root": str(ROOT), "health": health(), "persona": PERSONA,
                      "ports": sorted(_listeners() & set(PORTS))}, ensure_ascii=False))
