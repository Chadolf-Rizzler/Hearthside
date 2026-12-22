"""Hermes: an external agent the companion hands tasks to, through its Runs API
(https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server): POST /v1/runs, GET /v1/runs/<id>,
POST /v1/runs/<id>/approval, /clarify and /stop.

The calls are built-in tools of the steward (tools.py): same quote check, same cap per turn. A loop
then polls the running tasks: the agent's questions, permission requests and end are handed to the tools'
results and announced when calm. A permission is given or refused by a click on the page only, never by a
model: no steward tool answers one. Everything the agent writes is data: it only reaches the companion inside
an engine note, cleaned, never as the person's words. Tasks are kept in data/hermes.json.

The key travels in a header only; errors are codes, never a response body; it is never sent to the page."""

import asyncio
import contextlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from pydantic import Field, TypeAdapter, model_validator

from core.atomic import atomic_write, load_json
from content.schemas import Strict

log = logging.getLogger(__name__)

TIMEOUT = 30.0
POLL = 3.0  # seconds between two looks at the running tasks
SLOW = 60.0  # the same while the agent cannot be reached
MAX_TASK = 2000
MAX_TEXT = 1000  # an answer
MAX_QUESTION = 3000  # one event, one question: what tools.py announces at most
MAX_RESULT = 5000
MAX_EVENTS = 50  # per task, the most recent
MAX_KEPT = 30  # finished tasks kept for the page
# Hermes's run statuses; any other one is a run still going. "unknown": it restarted during the run, which never ends.
STATUS = {"completed": "done", "failed": "failed", "interrupted": "failed", "unknown": "failed", "cancelled": "stopped"}
ENDED = {"done", "failed", "stopped"}
JOB = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")  # it goes into a URL path
WANTED = ("description", "command", "why", "runs_on", "boundary", "edit", "effect")  # what a permission request shows
REMOVED = ("cursor", "seen")  # fields of older files

ASK = {"name": "ask", "description": "Hand a task to the person's agent, which works on it in the background "
       "(searching, writing, using the computer). Its questions and its result come later.",
       "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]}}
ANSWER = {"name": "answer", "description": "Give the agent the person's answer to its waiting question.",
          "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "job": {"type": "string"}},
                          "required": ["text"]}}
STOP = {"name": "stop", "description": "Stop a task the agent is working on.",
        "inputSchema": {"type": "object", "properties": {"job": {"type": "string"}}}}


class HermesError(Exception):
    """`code`: unreachable, timeout, auth, refused, server, bad_reply, not_configured, no_task, lost."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, limit: int | None = None) -> str:
    if value is None:
        return ""
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))[:limit]


class Task(Strict):
    job: str  # the id of its current run
    session: str = ""  # Hermes's: an answer to a final question goes on in it; "" in older files
    task: str = Field(max_length=MAX_TASK)
    quote: str = ""  # the person's words that asked for it
    via: str = "page"  # where they asked: its questions and result answer there, like tool results
    state: str = "running"  # running, waiting_approval, waiting_question, done, failed, stopped
    events: list[dict] = []  # {"kind", "text", "at"}: the dialogue shown on the page
    # {"id", "text", "generation"} waiting for the person; a question that ended its run has no generation
    question: dict | None = None
    approval: dict | None = None
    asked: str = ""  # id of the question or permission request already announced
    result: str = ""
    error: str = ""  # the agent's words, or a code the page words
    announced: bool = False  # its end was announced (or the person stopped it)
    started: str = Field(default_factory=_now)
    updated: str = Field(default_factory=_now)

    @model_validator(mode="before")
    @classmethod
    def _drop_removed(cls, data):
        return {k: v for k, v in data.items() if k not in REMOVED} if isinstance(data, dict) else data

    def asks_after_end(self) -> bool:
        return bool(self.question) and self.question["generation"] is None

    def fail(self, error: str) -> None:
        self.state, self.error, self.question, self.approval = "failed", error, None, None


Tasks = TypeAdapter(list[Task])


class Hermes:
    def __init__(self, settings, http: httpx.AsyncClient, chat, path: Path):
        self.settings, self.http, self.chat, self.path = settings, http, chat, Path(path)
        self.tasks: list[Task] = load_json(self.path, Tasks, [])
        self.error = ""  # last error code talking to the agent
        self._lock = asyncio.Lock()  # one request and its folding at a time: no event counted twice
        self._wake = asyncio.Event()
        for t in self.active():
            if not t.session:  # an older version's task: its run cannot be followed
                t.fail("lost")

    @property
    def conf(self):
        return self.settings.value.hermes

    def ready(self) -> bool:
        return self.conf.enabled and bool(self.conf.url)

    def active(self) -> list[Task]:
        return [t for t in self.tasks if t.state not in ENDED]

    def _followed(self) -> list[Task]:
        """The tasks whose run is not over: a question that ended its run waits for the person alone."""
        return [t for t in self.active() if not t.asks_after_end()]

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
        if r.status_code == 409:  # answered elsewhere, expired or ended meanwhile
            raise HermesError("no_task")
        if r.status_code == 404 and b"run_not_found" in r.content:  # any other 404 may be a wrong address
            raise HermesError("lost")
        if r.status_code >= 400:
            raise HermesError("refused")
        try:
            data = r.json()
        except ValueError:
            raise HermesError("bad_reply") from None
        if not isinstance(data, dict):
            raise HermesError("bad_reply")
        return data

    async def _start(self, text: str, session: str) -> str:
        """A new run in this session. Returns its id."""
        doc = await self._request("POST", "/v1/runs", {"input": text, "session_id": session})
        job = str(doc.get("run_id") or "")
        if not JOB.match(job):
            raise HermesError("bad_reply")
        return job

    async def _respond(self, task: Task, action: str, asked: dict, field: str, value: str) -> None:
        doc = await self._request("POST", f"/v1/runs/{task.job}/{action}", {
            "request_id": asked["id"], "execution_generation": asked["generation"], field: value})
        if doc.get("status") == "already_resolved":  # answered elsewhere, or expired
            raise HermesError("no_task")

    def _fold(self, task: Task, doc: dict) -> bool:
        """One look at the run into the task. True if something changed."""
        status, controls = doc.get("status"), doc.get("pending_controls")
        if not isinstance(status, str):
            raise HermesError("bad_reply")
        before = task.model_copy(deep=True)

        def waiting(kind: str, text) -> dict | None:
            p = next((p for p in (controls if isinstance(controls, list) else [])
                      if isinstance(p, dict) and p.get("kind") == kind and p.get("prompt_id")), None)
            return p and {"id": _text(p["prompt_id"]), "text": text(p), "generation": p.get("execution_generation")}

        # Never cut: the end of a long command may be what the person would refuse.
        approval = waiting("approval", lambda p: "\n".join(_text(p[k]) for k in WANTED if p.get(k)))
        question = waiting("clarify", lambda p: (_text(p.get("question"), MAX_QUESTION) + "".join(
            f"\n- {_text(c, 200)}" for c in p.get("choices") or []))[:MAX_QUESTION])
        output = _text(doc.get("output")).strip()
        if status == "completed" and output.endswith(("?", "？")):  # the task stays open; the end holds the question
            question = {"id": task.job, "text": output[-MAX_QUESTION:], "generation": None}
        for kind, new, old in (("approval", approval, task.approval), ("clarification", question, task.question)):
            if new and (not old or old["id"] != new["id"]):
                task.events.append({"kind": kind, "text": new["text"][:MAX_QUESTION], "at": _now()})
        del task.events[:-MAX_EVENTS]
        task.approval, task.question = approval, question
        if approval:
            task.state = "waiting_approval"
        elif question:
            task.state = "waiting_question"
        else:
            task.state = STATUS.get(status, "running")
        task.session = _text(doc.get("session_id"), 256) or task.session  # Hermes may move it
        if task.state == "failed":
            task.fail(_text(doc.get("error"), 300) or output[:300] or ("unknown" if status == "unknown" else "server"))
        elif task.state in ENDED:
            task.result = output[:MAX_RESULT]
        if task == before:
            return False
        task.updated = _now()
        return True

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
        session = f"hearthside-{uuid.uuid4().hex}"
        job = await self._start(text, session)
        self.error = ""
        self.tasks.append(Task(job=job, session=session, task=text, quote=quote, via=self.chat.via))
        self._wake.set()

    async def _answer(self, task: Task, text: str) -> None:
        if not text:
            raise HermesError("no_task")
        if task.asks_after_end():
            task.job = await self._start(text, task.session)
        else:
            await self._respond(task, "clarify", task.question, "answer", text)
        task.events.append({"kind": "you", "text": text, "at": _now()})
        task.question = None
        task.state = "waiting_approval" if task.approval else "running"
        self._wake.set()

    async def _stop(self, task: Task) -> None:
        if not task.asks_after_end():  # else its run is over
            self._fold(task, await self._request("POST", f"/v1/runs/{task.job}/stop"))
        task.announced = True  # the person asked for it: nothing to tell them
        if task.state not in ENDED:
            task.state = "stopped"
        task.question = task.approval = None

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

    async def approve(self, job: str, request: str, allow: bool) -> None:
        """The person's click on one permission request: `request` is the one they saw."""
        async with self._lock:
            try:
                task = self.find(job)
                if not task or not task.approval or task.approval["id"] != request:
                    raise HermesError("no_task")
                await self._respond(task, "approval", task.approval, "choice", "once" if allow else "deny")
                task.events.append({"kind": "allowed" if allow else "denied", "text": "", "at": _now()})
                task.approval = None
                task.state = "waiting_question" if task.question else "running"
                self._wake.set()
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
            await self._request("GET", "/v1/capabilities")  # /health answers even with a wrong key
        except HermesError as e:
            self.error = e.code
            return {"ok": False, "error": e.code}
        self.error = ""
        return {"ok": True}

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
        """Questions, permission requests and ends not told yet go to the tools' results, said when the conversation is calm."""
        new = []
        for t in self.tasks:
            if (waiting := t.approval or t.question) and waiting["id"] != t.asked:
                t.asked = waiting["id"]
                item = {"hermes": "approval" if t.approval else "question", "text": waiting["text"]}
            elif t.state in ENDED and not t.announced:
                t.announced = True
                item = {"hermes": t.state, "text": t.result or t.error}
            else:
                continue
            new.append({**item, "tool": "agent", "task": t.task, "quote": t.quote, "via": t.via})
        if new:
            self.chat.tools.add_results(new)

    async def tick(self) -> None:
        if not self.ready():
            return
        async with self._lock:
            changed = False
            for task in self._followed():
                try:
                    doc = await self._request("GET", f"/v1/runs/{task.job}")
                    changed = self._fold(task, doc) or changed
                    self.error = ""
                except HermesError as e:
                    if e.code == "lost":  # this run only: the agent answers
                        task.fail("lost")
                        changed = True
                        continue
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
            if self.ready() and self._followed():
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
                "tasks": [t.model_dump(exclude={"asked", "announced", "session", "via"})
                          for t in reversed(self.tasks)]}
