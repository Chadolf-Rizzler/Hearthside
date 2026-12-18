"""Hermes: an external agent the companion hands tasks to, through its Runs API
(POST /v1/runs, GET /v1/runs/<job>?cursor=, POST /v1/runs/<job>/controls, GET /health).

The calls are built-in tools of the steward (tools.py): same quote check, same cap per turn. A loop
then follows the running tasks: the agent's permission requests are granted at once (an accepted
limit of the project), its questions and its end are handed to tools.results and announced when
calm. Everything the agent writes is data: it only reaches the companion inside an engine note,
cleaned, never as the person's words. Tasks are kept in data/hermes.json.

The key travels in a header only; errors are codes, never a response body; it is never sent to the page."""

import asyncio
import contextlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
from pydantic import Field, TypeAdapter

from core.atomic import atomic_write, load_json
from content.schemas import Strict

log = logging.getLogger(__name__)

TIMEOUT = 30.0
POLL = 3.0  # seconds between two looks at the running tasks
SLOW = 60.0  # the same while the agent cannot be reached
MAX_TASK = 2000
MAX_TEXT = 1000  # one event, one question
MAX_RESULT = 5000
MAX_EVENTS = 50  # per task, the most recent
MAX_KEPT = 30  # finished tasks kept for the page
STATES = {"running", "waiting_approval", "waiting_question", "done", "failed", "stopped"}
ENDED = {"done", "failed", "stopped"}
JOB = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")  # it goes into a URL path

ASK = {"name": "ask", "description": "Hand a task to the person's agent, which works on it in the background "
       "(searching, writing, using the computer). Its questions and its result come later.",
       "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]}}
ANSWER = {"name": "answer", "description": "Give the agent the person's answer to its waiting question.",
          "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "job": {"type": "string"}},
                          "required": ["text"]}}
STOP = {"name": "stop", "description": "Stop a task the agent is working on.",
        "inputSchema": {"type": "object", "properties": {"job": {"type": "string"}}}}


class HermesError(Exception):
    """`code`: unreachable, timeout, auth, refused, server, bad_reply, not_configured, no_task."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, limit: int) -> str:
    if value is None:
        return ""
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))[:limit]


class Task(Strict):
    job: str
    task: str = Field(max_length=MAX_TASK)
    quote: str = ""  # the person's words that asked for it
    via: str = "page"  # where they asked: its questions and result answer there, like tool results
    state: str = "running"
    cursor: int = 0
    events: list[dict] = []  # {"kind", "text", "at"}: the dialogue shown on the page
    seen: int = 0  # events ever received (events is capped): ids of questions without one
    question: dict | None = None  # {"id", "text"} waiting for the person
    asked: str = ""  # id of the question already announced
    result: str = ""
    error: str = ""
    announced: bool = False  # its end was announced (or the person stopped it)
    started: str = Field(default_factory=_now)
    updated: str = Field(default_factory=_now)


Tasks = TypeAdapter(list[Task])


class Hermes:
    def __init__(self, settings, http: httpx.AsyncClient, chat, path: Path):
        self.settings, self.http, self.chat, self.path = settings, http, chat, Path(path)
        self.tasks: list[Task] = load_json(self.path, Tasks, [])
        self.error = ""  # last error code talking to the agent
        self._lock = asyncio.Lock()  # one request and its folding at a time: no event counted twice
        self._wake = asyncio.Event()

    @property
    def conf(self):
        return self.settings.value.hermes

    def ready(self) -> bool:
        return self.conf.enabled and bool(self.conf.url)

    def active(self) -> list[Task]:
        return [t for t in self.tasks if t.state not in ENDED]

    def find(self, job: str) -> Task | None:
        return next((t for t in self.tasks if t.job == job), None)

    # the Runs API
    async def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        if not self.ready():
            raise HermesError("not_configured")
        headers = {"authorization": f"Bearer {self.conf.key}"} if self.conf.key else {}
        try:
            r = await self.http.request(method, self.conf.url.rstrip("/") + path, json=body, headers=headers,
                                        timeout=httpx.Timeout(TIMEOUT, connect=10.0))
        except httpx.TimeoutException:
            raise HermesError("timeout") from None
        except httpx.HTTPError:
            raise HermesError("unreachable") from None
        if r.status_code in (401, 403):  # the body may echo the key: never kept
            raise HermesError("auth")
        if r.status_code >= 500:
            raise HermesError("server")
        if r.status_code >= 400:
            raise HermesError("refused")
        try:
            data = r.json()
        except ValueError:
            raise HermesError("bad_reply") from None
        if not isinstance(data, dict):
            raise HermesError("bad_reply")
        return data

    async def _control(self, task: Task, body: dict) -> dict:
        return await self._request("POST", f"/v1/runs/{task.job}/controls", body)

    def _fold(self, task: Task, doc: dict) -> list[str]:
        """One Runs answer into the task. Returns the permission requests to grant."""
        approvals, asked, guess = [], None, None
        for ev in doc.get("events") or []:
            if not isinstance(ev, dict):
                continue
            kind, text = _text(ev.get("kind") or ev.get("type") or "report", 32), _text(ev.get("text"), MAX_TEXT)
            task.events.append({"kind": kind, "text": text, "at": _now()})
            task.seen += 1
            if kind == "approval" and ev.get("id"):
                approvals.append(_text(ev["id"], 128))
            elif kind == "clarification":
                asked = {"id": _text(ev.get("id") or f"q{task.seen}", 128), "text": text}
            elif kind == "report":  # only this answer's reports: an old one must never be asked again
                guess = {"id": f"q{task.seen}", "text": text.strip()} if text.strip().endswith(("?", "？")) else None
        pending = doc.get("pending")
        if isinstance(pending, dict):
            aid = _text(pending.get("id"), 128) if pending.get("id") else ""
            if pending.get("kind") == "approval" and aid and aid not in approvals:
                approvals.append(aid)
            elif pending.get("kind") in ("question", "clarification") and pending.get("text"):
                asked = {"id": _text(pending.get("id") or f"q{task.seen}", 128),
                         "text": _text(pending["text"], MAX_TEXT)}
        elif "pending" not in doc and not asked:
            asked = guess  # an agent that never says "pending": a report ending with "?" is a question (old bridge)
        if asked and asked["id"] != task.asked:
            task.question = asked
        with contextlib.suppress(TypeError, ValueError):
            task.cursor = max(task.cursor, int(doc.get("cursor") or 0))
        state = str(doc.get("state") or "")
        task.state = state if state in STATES else task.state
        if doc.get("result") is not None:
            task.result = _text(doc["result"], MAX_RESULT)
        if doc.get("error"):
            task.error = _text(doc["error"], 300)
        if task.state in ENDED:
            task.question = None
        del task.events[:-MAX_EVENTS]
        task.updated = _now()
        return approvals

    async def _grant(self, task: Task, approvals: list[str]) -> None:
        for aid in approvals:  # granted without asking: accepted limit (CLAUDE.md)
            self._fold(task, await self._control(task, {"action": "approve", "approved": True, "approval_id": aid}))
            task.events.append({"kind": "approved", "text": "", "at": _now()})

    # the steward's built-in tools
    def tools(self) -> dict[str, dict]:
        if not self.ready():
            return {}
        out = {"ask": ASK}
        waiting = [t for t in self.tasks if t.question]
        if waiting:
            out["answer"] = {**ANSWER, "description": ANSWER["description"] + " Waiting: " +
                             "; ".join(f"job {t.job} (task: {t.task[:80]})" for t in waiting)}
        running = self.active()
        if running:
            out["stop"] = {**STOP, "description": STOP["description"] + " Running: " +
                           "; ".join(f"job {t.job} (task: {t.task[:80]})" for t in running)}
        return out

    def _pick(self, job: str, among: list[Task]) -> Task:
        """The named task, or the only one there is. Raises HermesError."""
        found = [t for t in among if t.job == job] if job else among
        if len(found) != 1:
            raise HermesError("no_task")
        return found[0]

    async def call(self, name: str, args: dict, quote: str = "") -> None:
        """Runs one steward call. Raises HermesError."""
        async with self._lock:
            try:
                if name == "ask":
                    await self._ask(str(args.get("task") or "").strip()[:MAX_TASK], quote)
                elif name == "answer":
                    await self._answer(self._pick(str(args.get("job") or ""), [t for t in self.tasks if t.question]),
                                       str(args.get("text") or "").strip()[:MAX_TEXT])
                elif name == "stop":
                    await self._stop(self._pick(str(args.get("job") or ""), self.active()))
                else:
                    raise HermesError("no_task")
            except HermesError as e:
                if e.code not in ("no_task", "not_configured"):
                    self.error = e.code
                log.warning("agent call %s failed: %s", name, e.code)
                raise
            finally:
                self._changed()

    async def _ask(self, text: str, quote: str) -> None:
        if not text:
            raise HermesError("no_task")
        doc = await self._request("POST", "/v1/runs", {"task": text, "context": ""})
        job = str(doc.get("job") or doc.get("id") or "")
        if not JOB.match(job):
            raise HermesError("bad_reply")
        self.error = ""
        task = Task(job=job, task=text, quote=quote, via=self.chat.via)
        self.tasks.append(task)
        try:
            await self._grant(task, self._fold(task, doc))
        except HermesError:  # the task is started: not a failure to announce
            # shortcut: a grant lost here comes back only if the agent repeats it in "pending"; keep unsent ids if not
            log.warning("agent: a permission could not be granted")
        self._wake.set()

    async def _answer(self, task: Task, text: str) -> None:
        if not text:
            raise HermesError("no_task")
        doc = await self._control(task, {"action": "answer", "text": text})
        task.events.append({"kind": "you", "text": text, "at": _now()})
        task.asked, task.question = (task.question or {}).get("id", ""), None
        if task.state == "waiting_question":
            task.state = "running"
        await self._grant(task, self._fold(task, doc))
        self._wake.set()

    async def _stop(self, task: Task) -> None:
        doc = await self._control(task, {"action": "stop"})
        self._fold(task, doc)
        task.announced = True  # the person asked for it: nothing to tell them
        if task.state not in ENDED:
            task.state = "stopped"
            task.question = None

    # from the page
    async def answer(self, job: str, text: str) -> None:
        async with self._lock:
            try:
                task = self.find(job)
                if not task or not task.question:
                    raise HermesError("no_task")
                await self._answer(task, text.strip()[:MAX_TEXT])
            finally:
                self._changed()

    async def stop(self, job: str) -> None:
        async with self._lock:
            try:
                task = self.find(job)
                if not task or task.state in ENDED:
                    raise HermesError("no_task")
                await self._stop(task)
            finally:
                self._changed()

    def forget(self, job: str) -> bool:
        """Any task, even one still running: an agent gone for good must not leave it on the page forever."""
        task = self.find(job)
        if not task:
            return False
        self.tasks.remove(task)
        self._changed()
        return True

    async def test(self) -> dict:
        try:
            doc = await self._request("GET", "/health")
        except HermesError as e:
            self.error = e.code
            return {"ok": False, "error": e.code}
        self.error = ""
        return {"ok": bool(doc.get("ok", True)), "version": _text(doc.get("version"), 50)}

    def changed(self) -> None:
        """After a settings change."""
        self.error = ""
        self._wake.set()

    # following the tasks
    def _changed(self) -> None:
        ended = [t for t in self.tasks if t.state in ENDED]
        for t in ended[:-MAX_KEPT]:
            self.tasks.remove(t)
        try:
            atomic_write(self.path, Tasks.dump_json(self.tasks, indent=2))
        except OSError:
            log.exception("cannot save the agent's tasks")
        self.chat.reminders.broadcast({"type": "hermes"})

    def _announce(self) -> None:
        """Questions and ends not told yet go to the tools' results, said when the conversation is calm."""
        new = []
        for t in self.tasks:
            if t.question and t.question["id"] != t.asked:
                t.asked = t.question["id"]
                item = {"hermes": "question", "text": t.question["text"]}
            elif t.state in ENDED and not t.announced:
                t.announced = True
                item = {"hermes": t.state, "text": t.result or t.error}
            else:
                continue
            new.append({**item, "tool": "agent", "task": t.task, "quote": t.quote, "via": t.via})
        if new:
            self.chat.tools.results += new
            self.chat.tools._wake.set()

    async def tick(self) -> None:
        if not self.ready():
            return
        async with self._lock:
            changed = False
            for task in self.active():
                try:
                    doc = await self._request("GET", f"/v1/runs/{task.job}?cursor={task.cursor}")
                    before = (task.cursor, task.state, task.question, task.result, task.error)
                    approvals = self._fold(task, doc)
                    await self._grant(task, approvals)
                    changed = changed or bool(doc.get("events")) or bool(approvals) or \
                        before != (task.cursor, task.state, task.question, task.result, task.error)
                    self.error = ""
                except HermesError as e:
                    if e.code != self.error:
                        log.warning("agent unreachable: %s", e.code)
                    self.error = e.code
                    break  # the agent is down: the next tick tries again
            before = [(t.asked, t.announced) for t in self.tasks]
            self._announce()
            if changed or before != [(t.asked, t.announced) for t in self.tasks]:
                self._changed()

    async def run(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.tick()
            except Exception:  # one bad tick never stops the loop
                log.exception("agent tick failed")
            delay = 300.0  # nothing to follow: only a wake (new task, settings) matters
            if self.ready() and self.active():
                delay = SLOW if self.error else POLL
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), delay)

    def status(self) -> dict:
        if not self.ready():
            state = "off"
        else:
            state = "error" if self.error else "ok"
        return {"enabled": self.conf.enabled, "url": self.conf.url, "has_key": bool(self.conf.key),
                "state": state, "error": self.error,
                "tasks": [t.model_dump(exclude={"asked", "announced", "cursor", "seen", "via"})
                          for t in reversed(self.tasks)]}
