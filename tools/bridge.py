"""A personal task agent (Hermes Agent) as MCP tools — ask / status / answer / stop / health, one process each."""


from __future__ import annotations

import threading
import time
import uuid

import httpx


__version__ = "0.1.0"


# ── Minimal Server-Sent Events reader (httpx `iter_lines()` or a list).
def iter_sse(lines):
    """Yield (event_name, data) pairs; comment lines (`: keepalive`) are skipped, data lines joined."""
    event, data = None, []
    for raw in lines:
        if raw is None:
            continue
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.rstrip("\r\n")
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = None, []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield event, "\n".join(data)


# ── Job bookkeeping: states, event timeline, snapshots for `status`.
TERMINAL = ("done", "failed", "stopped")
STATES = ("running", "waiting_approval", "waiting_question") + TERMINAL


class Job:
    """One delegated task. Adapters append events; the brain reads snapshots by cursor."""

    def __init__(self, agent: str, task: str, context: str = ""):
        self.id = uuid.uuid4().hex[:8]
        self.agent = agent
        self.task = task
        self.context = context
        self.state = "running"
        self.step = ""            # latest progress label (shown under the avatar)
        self.result = None        # final report text (state == done)
        self.error = None         # failure text (state == failed)
        self.events: list[dict] = []
        self.pending: dict | None = None   # {"kind": approval|question, "id", "text", ...}
        self.handle: dict = {}    # adapter-private ids (run_id, thread_id, ...)
        self.created = time.time()
        self.updated = self.created
        self.lock = threading.RLock()

    def add(self, kind: str, text: str = "", **extra) -> dict:
        event = {"i": 0, "ts": round(time.time(), 3), "kind": kind, "text": (text or "")[:2000]}
        event.update({k: v for k, v in extra.items() if v is not None})
        with self.lock:
            event["i"] = len(self.events) + 1
            self.events.append(event)
            self.updated = time.time()
            if kind == "progress" and text:
                self.step = text[:160]
        return event

    def note(self, text: str, **extra) -> dict:
        """A progress step of the bridge's own, not something the agent said or did: `internal` keeps it
        in the transcript but off the paper doll's speech bubbles."""
        return self.add("progress", text, internal=True, **extra)

    def set_pending(self, kind: str, ident: str, text: str, **extra) -> dict:
        pending = {"kind": kind, "id": ident, "text": (text or "")[:1500]}
        pending.update({k: v for k, v in extra.items() if v is not None})
        with self.lock:
            self.pending = pending
            self.state = "waiting_approval" if kind == "approval" else "waiting_question"
            self.updated = time.time()
        self.add(kind, text, id=ident)
        return pending

    def clear_pending(self, note: str = ""):
        with self.lock:
            self.pending = None
            if not self.terminal:
                self.state = "running"
            self.updated = time.time()
        if note:
            self.note(note)

    def set_state(self, state: str, *, result=None, error=None):
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        with self.lock:
            self.state = state
            self.updated = time.time()
            if result is not None:
                self.result = result
            if error is not None:
                self.error = error
            if state in TERMINAL:
                self.pending = None
        if state in TERMINAL:
            self.add(state, self.result if state == "done" else (self.error or ""))

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    def snapshot(self, cursor: int = 0, limit: int = 60) -> dict:
        with self.lock:
            events = [e for e in self.events if e["i"] > cursor][:limit]
            new_cursor = events[-1]["i"] if events else max(cursor, len(self.events))
            doc = {"job": self.id, "agent": self.agent, "task": self.task[:300], "state": self.state,
                   "step": self.step, "pending": self.pending, "events": events, "cursor": new_cursor,
                   "started": round(self.created, 3), "updated": round(self.updated, 3)}
            if self.result is not None:
                doc["result"] = self.result
            if self.error:
                doc["error"] = self.error
            if self.handle.get("usage"):
                doc["usage"] = dict(self.handle["usage"])   # the agent's own LLM spend: {provider, model, input_tokens, output_tokens, runs}
            return doc

    def brief(self) -> dict:
        with self.lock:
            return {"job": self.id, "agent": self.agent, "task": self.task[:120], "state": self.state,
                    "step": self.step, "pending": self.pending, "updated": round(self.updated, 3)}


def _guarded(fn, job: Job):
    try:
        fn(job)
    except Exception as error:  # the worker must never die silently
        if not job.terminal:
            job.set_state("failed", error=f"{type(error).__name__}: {str(error)[:400]}")


def spawn(fn, job: Job) -> threading.Thread:
    thread = threading.Thread(target=_guarded, args=(fn, job), daemon=True, name=f"job-{job.id}")
    thread.start()
    return thread


class JobStore:
    def __init__(self, keep: int = 50):
        self.jobs: dict[str, Job] = {}
        self.order: list[str] = []
        self.keep = keep
        self.lock = threading.Lock()

    def start(self, adapter, task: str, context: str = "") -> Job:
        job = Job(adapter.name, task, context)
        with self.lock:
            self.jobs[job.id] = job
            self.order.append(job.id)
            while len(self.order) > self.keep:
                old = self.order.pop(0)
                stale = self.jobs.get(old)
                if stale is not None and stale.terminal:
                    self.jobs.pop(old, None)
                else:
                    self.order.append(old)
                    break
        spawn(adapter.run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id or "")

    def all(self) -> list[Job]:
        with self.lock:
            return [self.jobs[j] for j in self.order if j in self.jobs]


# ── Adapter contract: one agent's own API, translated into job events.
class Adapter:
    name = "agent"

    def run(self, job: Job) -> None:
        """Blocking: start the task and follow it until the job reaches a terminal state
        (or parks it as waiting_* and keeps following). Runs in a worker thread."""
        raise NotImplementedError

    def answer(self, job: Job, text: str = "", approval_id: str = "", approved: bool = True) -> str:
        """Resolve a pending approval/question, or continue the conversation with `text`."""
        raise NotImplementedError

    def stop(self, job: Job) -> str:
        raise NotImplementedError

    def health(self) -> dict:
        """Is the agent itself up and talking to us? {"ok", "reason", "detail", "url", "version"}; reason is
        ok / unreachable / timeout / unauthorized / http_error / error (Hermes adds "refused"). Never raises."""
        raise NotImplementedError


def probe(client: httpx.Client, url: str, headers: dict | None = None, timeout_s: float = 3.0):
    """One GET for a health probe: ("ok", response) or (reason, one-line detail). Never raises."""
    try:
        response = client.get(url, headers=headers or {}, timeout=httpx.Timeout(timeout_s))
    except httpx.ConnectError as error:
        return "unreachable", f"nothing answers at {url} ({str(error)[:80]})"
    except httpx.TimeoutException:
        return "timeout", f"no reply from {url} within {timeout_s:g}s"
    except Exception as error:
        return "error", f"{type(error).__name__}: {str(error)[:120]}"
    if response.status_code in (401, 403):
        return "unauthorized", f"{url} rejected our credentials (HTTP {response.status_code})"
    if response.status_code >= 400:
        return "http_error", f"{url} answered HTTP {response.status_code}"
    return "ok", response


def first_text(doc: dict, *keys: str, default: str = "") -> str:
    for key in keys:
        value = doc.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            nested = first_text(value, *keys)
            if nested:
                return nested
    return default
