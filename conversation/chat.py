"""Conversation turns: the newest message preempts the reply in progress, stop interrupts it,
and the history is persisted. A failing turn ends with an error event, never an exception.

A turn has two stages: the fast role streams a reply, then, if the considered role is configured,
it drafts a follow-up. The draft is validated (saved and shown) only if it adds something and no
newer message arrived; otherwise it is abandoned and nothing is written."""

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, TypeAdapter

from core.atomic import atomic_write, load_json
from content.loader import Content
from knowledge.documents import Documents, DocumentStore
from conversation.expression import ReplyParser, cut_to_heard, strip_reasoning, vocabulary
from actions.hermes import Hermes
from actions.home import Home
from conversation.llm import LLMError, Role, on_usage, stream_chat
from knowledge.memory import Memory, MemoryStore
from actions import reminders as rem
from actions import tools as tl
from conversation.muse import Muse
from core.settings import SettingsStore
from channels.push import Push
from channels.telegram import Telegram
from channels.vision import Vision

log = logging.getLogger(__name__)

CONTEXT_MESSAGES = 40  # recent messages sent as is; older ones reach the model through memory recall
# Events besides expression.TERMINAL: delta, emotion, sound, language (see expression.py), replied, considered,
# reminders (changes made), turn (a new companion message starts in the same stream)
PASS = "[PASS]"
# Engine mechanism, not identity: how the considered role is asked for a follow-up. Sent as a final
# user-role turn: a trailing assistant message is continued as a prefill by some servers, refused by others.
CONSIDER = (
    "(Engine note, not from the person.) Your previous message was a quick reply. Think it over. If "
    "something important is missing, wrong or worth adding, write only a short follow-up message, in the "
    f"same voice and language, that does not repeat the quick reply. If it was enough, answer exactly {PASS}. "
    "If the conversation deserves more thought later, add [muse] (with your follow-up or your pass)."
)
SPEAKING = 8.0  # seconds a "speaking" signal from the page lasts: it expires if the tab dies mid-sentence


def size(text: str) -> int:
    """Estimated tokens of one message. UTF-8 bytes, not characters: Chinese, Japanese and Korean take 3 bytes
    and about a token each, Latin text about 3 letters a token. The 5 cover rounding and the chat template."""
    return len(text.encode()) // 3 + 5


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    at: str
    interrupted: bool = False
    # The voice was cut off: characters of `content` actually spoken (0: none). The text itself is
    # kept whole, so the memory writer's fingerprint of it still holds.
    heard: int | None = None

    @property
    def said(self) -> str:
        return self.content if self.heard is None else self.content[: self.heard]


History = TypeAdapter(list[Message])
Timings = TypeAdapter(list[dict])


class Chat:
    def __init__(self, content: Content, settings: SettingsStore, http: httpx.AsyncClient, data_dir: Path):
        self.content, self.settings, self.http = content, settings, http
        self.path, self.timings_path = Path(data_dir) / "history.json", Path(data_dir) / "timings.json"
        self.history: list[Message] = load_json(self.path, History, [])
        self.timings: deque[dict] = deque(load_json(self.timings_path, Timings, []), maxlen=200)
        on_usage(http, self._background)
        self._task: asyncio.Task | None = None
        self._events: asyncio.Queue | None = None  # the running turn's queue
        self._started = False  # its coroutine has begun (it then always ends with a terminal event)
        self._lock = asyncio.Lock()
        self.memory = Memory(MemoryStore(Path(data_dir) / "memory.db"), settings, content, http,
                             lambda: self.history, lambda: self.busy)
        self.documents = Documents(DocumentStore(Path(data_dir) / "documents.db"), settings, self.memory.vectors,
                                   lambda: self.busy)
        self.reminders = rem.Reminders(rem.ReminderStore(Path(data_dir) / "reminders.json",
                                                         lambda: self.settings.value.timezone), settings, http, self)
        self.tools = tl.Tools(settings, http, self, Path(data_dir))
        self.hermes = Hermes(settings, http, self, Path(data_dir) / "hermes.json")
        self.home = Home(settings, http, self)
        self.muse = Muse(settings, http, self, Path(data_dir) / "muse.json")
        self._speaking_until = 0.0
        self.telegram = Telegram(settings, http, self, Path(data_dir) / "telegram.json")
        self.push = Push(settings, self, Path(data_dir) / "push.json")
        page_visible, page_hidden = self.reminders.channels
        self.reminders.channels = [page_visible, self.push, self.telegram, page_hidden]
        self.reminders.relay = self.telegram.relay
        self._recalled: list[str] = []  # this turn's memory, documents and reminders notes, shared by both stages
        # What the camera shows, for this turn's stages only. Not in _recalled: the muse reads that one after the turn, and
        # its journal is a file.
        self.sight = ""
        self.vision = Vision(settings, http, self)
        self._remind = False  # the reply asked the engine to change reminders ([remind])
        self._tool = False  # the reply asked the engine to call a tool ([tool])
        self.via = "page"  # where the person's last message came from: tool results answer there

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def speaking(self) -> bool:
        """The page is playing the voice (it owns the audio and says so while it plays)."""
        return time.monotonic() < self._speaking_until

    def heard_speaking(self, speaking: bool) -> None:
        self._speaking_until = time.monotonic() + SPEAKING if speaking else 0.0
        if not speaking:
            self.tools.wake()

    def _save(self, path: Path, data: bytes) -> None:
        try:
            atomic_write(path, data)
        except OSError:
            log.exception("cannot save %s", path.name)

    def _add(self, role: str, content: str, interrupted: bool = False) -> None:
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.history.append(Message(role=role, content=content, at=at, interrupted=interrupted))
        # shortcut: rewrites the whole file per message, upgrade to an append log if histories get large
        self._save(self.path, History.dump_json(self.history))

    def _record(self, role_name: str, role: Role, start: float, first: float | None, status: str,
                usage: dict) -> dict:
        timing = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "role": role_name,
            "model": role.model,
            "first_token": None if first is None else round(first, 3),
            "total": round(time.monotonic() - start, 3),
            "status": status,
            **usage,
        }
        # Counted now, not when shown: a price changed later leaves the past as it was paid.
        if usage and None not in (role.price_in, role.price_out):
            timing["cost"] = round((usage["tokens_in"] * role.price_in + usage["tokens_out"] * role.price_out) / 1e6, 8)
        self._keep(timing)
        return timing

    def _background(self, role: Role, total: float, usage: dict) -> None:
        """Memory writer, stewards, tasks, tool writer: calls that are no reply but use tokens all the same."""
        self._record(f"{role._name} (background)", role, time.monotonic() - total, None, "done", usage)

    def _keep(self, timing: dict) -> None:
        self.timings.append(timing)
        self._save(self.timings_path, Timings.dump_json(list(self.timings)))

    def record_voice(self, times: dict) -> None:
        """A spoken turn, as the page measured it (routes.voice.TimingIn)."""
        self._keep({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "role": "voice",
                    "model": Path(self.settings.value.stt_model).name, "status": "done", **times})

    def format_doc(self) -> str:
        languages = {i: self.content.get("languages", i).name for i in self.content.ids("languages")}
        return vocabulary(self.content.get("emotions"), languages, self.settings.value.speech_language)

    def system(self) -> str:
        """The instructions: persona, speaking rules, reply format."""
        s = self.settings.value
        # Read every turn: hot reload and fallback to the default personality come for free.
        persona = self.content.get("personalities", s.personality)
        speech = self.content.get("languages", s.speech_language).speech
        name_line = speech.phrases.get("user_name", "").replace("{name}", s.user_name) if s.user_name else ""
        city_line = speech.phrases.get("user_city", "").replace("{city}", s.city) if s.city else ""
        genders = [speech.phrases.get(f"{key}.{g}", "") for key, g in (("persona_gender", persona.gender), ("user_gender", s.user_gender)) if g]
        parts = (persona.text, speech.instructions, speech.style, name_line, city_line, *genders, self.format_doc(), rem.HOW)
        return "\n\n".join(p for p in parts if p)

    def prompt(self, note: str = "") -> list[dict]:
        """What the model is sent, within settings.prompt_tokens. `note` (engine, not the person) is a final
        user-role turn. Raises LLMError("too_long") if the person's last message cannot fit."""
        system, notes = self.system(), [n for n in (*self._recalled, self.sight) if n]
        window = self.history[-CONTEXT_MESSAGES:]
        if all(m.role != "user" for m in window):  # their last message stays, however many came after it
            window = [*[m for m in self.history if m.role == "user"][-1:], *window]
        said = [(m.role, strip_reasoning(m.said) if m.role == "assistant" else m.content) for m in window]
        said = [(role, text) for role, text in said if text]  # empty: a follow-up never spoken
        last = max((i for i, (role, _) in enumerate(said) if role == "user"), default=None)
        limit, required = self.settings.value.prompt_tokens, size(system)
        if note:
            required += size(note)
        if last is not None:
            required += size(said[last][1])
        if required > limit:
            raise LLMError("too_long")
        optional = sum(size(text) for i, (_, text) in enumerate(said) if i != last) + sum(map(size, notes))
        over = required + optional - limit
        # Oldest messages first, then the notes; the newest message last (a follow-up is about it).
        dropped = set()
        older = [i for i in range(len(said) - 1) if i != last]
        while over > 0 and older:
            i = older.pop(0)
            dropped.add(i)
            over -= size(said[i][1])
        while over > 0 and notes:
            over -= size(notes.pop(0))
        if over > 0:
            dropped.add(len(said) - 1)
        recent: list[dict] = []
        for i, (role, text) in enumerate(said):
            if i in dropped:
                continue
            # Merged: a failed turn leaves two user messages in a row, which many chat templates refuse.
            if recent and recent[-1]["role"] == role:
                recent[-1]["content"] += "\n\n" + text
            else:
                recent.append({"role": role, "content": text})
        while recent and recent[0]["role"] == "assistant":  # the window may start mid-turn; templates refuse that
            recent.pop(0)
        # The memory note goes with the newest message, not the system one: a prefix that stays the same
        # between turns lets local servers reuse their prompt cache.
        last_user = max((i for i, m in enumerate(recent) if m["role"] == "user"), default=None)
        if last_user is not None:
            recent[last_user]["content"] = "\n\n".join([*notes, recent[last_user]["content"]])
        if note:
            recent.append({"role": "user", "content": note})
        return [{"role": "system", "content": system}, *recent]

    async def clear(self) -> None:
        async with self._lock:
            await self.stop()  # first: the stopped turn writes its partial reply before the wipe
            self.history = []
            self._save(self.path, History.dump_json(self.history))

    async def replace(self, change: Callable[[], None]) -> None:
        """Runs `change`, which replaces the history, memories, reminders and journal files, with nothing reading or
        writing them, then reads them again, whether it worked or not. Everything after the last await is one step of
        the event loop, which every user of these files runs on."""
        async with self._lock:
            await self.stop()
            await self.muse.settle()
            await self.reminders.settle()
            await self.memory.close()
            try:
                change()
            finally:
                self.history = load_json(self.path, History, [])
                self.memory.store = MemoryStore(self.memory.store.path)
                self.reminders.load()
                self.muse.load()

    async def send(self, text: str, via: str = "page") -> asyncio.Queue:
        """Starts a reply to `text`, interrupting the one in progress. Returns its event queue;
        the last event has a type other than "delta". `via`: where the person wrote (page, telegram)."""
        async with self._lock:
            self.via = via
            self.muse.cancel()
            await self.stop()  # the old turn records its partial reply before this message is added
            self._add("user", text)
            events: asyncio.Queue = asyncio.Queue()
            self._start(self._reply(events), events)
            return events

    async def speak(self, note: str) -> asyncio.Queue | None:
        """Starts a companion message nobody asked for (a reminder, a question), led by an engine note
        that is never stored. None if a turn is in progress: a spontaneous message never interrupts."""
        async with self._lock:
            if self.busy:
                return None
            events: asyncio.Queue = asyncio.Queue()
            self._start(self._spontaneous(events, note), events)
            return events

    def _start(self, coro, events: asyncio.Queue) -> None:
        self._started, self._events = False, events
        self._task = asyncio.create_task(coro)
        self.vision.give_way()

    async def _spontaneous(self, events: asyncio.Queue, note: str) -> None:
        self._started = True
        try:
            self._recalled = [self.reminders.note()]  # the previous turn's time and list would be stale
            await self._fast(events, self.settings.value.roles.fast, note)
            events.put_nowait({"type": "done"})
            self.memory.kick()
        except asyncio.CancelledError:
            events.put_nowait({"type": "interrupted"})
            raise

    async def stop(self) -> bool:
        task = self._task
        if task is None or task.done():
            return False
        task.cancel()
        await asyncio.wait([task])  # wait, not await: never re-raises the task's cancellation here
        if not self._started and self._events:  # cancelled before its first step: its handler never ran
            self._events.put_nowait({"type": "interrupted"})
        return True

    async def interrupt(self, heard: str | None = None) -> bool:
        """Stop, from the page. `heard`: what the voice had said when the person cut in (the reply may
        be fully written but half spoken). The model then only sees what was said: the message it
        matches is cut there, and the turn's later messages (a follow-up not yet spoken) are dropped."""
        async with self._lock:  # not while send() swaps turns
            stopped = await self.stop()
            turn = []  # this turn's companion messages, newest first
            for m in reversed(self.history):
                if m.role == "user":
                    break
                turn.append(m)
            emotions = self.content.get("emotions")
            for k, m in enumerate(turn if heard else []):
                if (cut := cut_to_heard(m.content, heard, emotions)) is None:
                    continue
                unspoken = [(m, len(cut))] if len(cut) < len(m.content) else []
                for later, n in [*((x, 0) for x in turn[:k]), *unspoken]:
                    later.heard, later.interrupted = n, True
                if k or unspoken:
                    self._save(self.path, History.dump_json(self.history))
                break
            return stopped

    async def _reply(self, events: asyncio.Queue) -> None:
        self._started = True
        roles = self.settings.value.roles
        try:
            notes, self._remind, self._tool = [], False, False
            asked = next((m.content for m in reversed(self.history) if m.role == "user"), "")
            # Both at once: each may wait on the embeddings service. Either failing is optional.
            for name, found in zip(("memory recall", "document search"), await asyncio.gather(
                    self.memory.recall(self.history), self.documents.note(asked), return_exceptions=True)):
                if isinstance(found, BaseException):
                    if isinstance(found, asyncio.CancelledError):
                        raise found
                    log.error("%s failed", name, exc_info=found)
                else:
                    notes.append(found)
            notes += [self.reminders.note(), self.tools.note(), self.muse.note()]
            self._recalled = notes
            self.sight = self.vision.note() if self.via == "page" else ""
            # No considered stage after an empty reply: its instruction would follow the user's message.
            if await self._fast(events, roles.fast) and roles.considered.url and roles.considered.model:
                await self._consider(events, roles.considered)
            if self._remind:
                await self._steward(events, roles.fast)
            if self._tool:
                await self._call_tools(events, roles.fast)
            events.put_nowait({"type": "done"})
            # Runs once this task has ended (nothing awaits after it), so the writer doesn't see it busy.
            self.memory.kick()
        except asyncio.CancelledError:
            events.put_nowait({"type": "interrupted"})
            raise
        finally:
            self.sight = ""

    async def _steward(self, events: asyncio.Queue, role: Role) -> None:
        """After the reply (it never waits for tools): the reminder changes it announced."""
        try:
            changes, note = await self.reminders.steward(self.history, self.content.get("emotions"))
        except Exception:  # never breaks the turn; the companion still says so
            log.exception("reminder steward failed")
            changes, note = [], rem.FAILED
        if changes:
            events.put_nowait({"type": "reminders", "changes": changes})
        if note:  # ask which one, or own up to a failure
            self._recalled = [self.reminders.note()]
            events.put_nowait({"type": "turn"})
            await self._fast(events, role, note)

    async def _call_tools(self, events: asyncio.Queue, role: Role) -> None:
        """After the reply: the steward starts the calls; their results are announced later."""
        try:
            note = await self.tools.steward(self.history, self.content.get("emotions"))
        except Exception:  # never breaks the turn
            log.exception("tool steward failed")
            note = tl.FAILED
        if note:
            events.put_nowait({"type": "turn"})
            await self._fast(events, role, note)

    def _parser(self) -> ReplyParser:
        return ReplyParser(self.content.get("emotions"), self.content.ids("languages"))

    def _emit(self, events: asyncio.Queue, parsed: list[dict]) -> None:
        for event in parsed:
            if event["type"] in ("remind", "tool"):
                setattr(self, f"_{event['type']}", True)
                continue
            if event["type"] == "muse":  # more thought asked for: the muse runs once the turn is quiet
                self.muse.kick()
                continue
            if event["type"] == "language":  # kept for the next turns: the prompt is rebuilt from settings
                try:
                    self.settings.update({"speech_language": event["language"]})
                except OSError:
                    log.exception("cannot save the speaking language")
            events.put_nowait(event)

    async def _fast(self, events: asyncio.Queue, role: Role, note: str = "") -> bool:
        """Streams the fast reply. Returns True if it produced text without error.
        History keeps the raw reply, tags included: the model keeps seeing its own format.
        A note (engine, not the person) is sent as a final user-role turn and never stored."""
        start, first, parts = time.monotonic(), None, []
        failure, cancelled, parser, usage = None, False, self._parser(), {}
        try:
            async for text in stream_chat(self.http, role, self.prompt(note), usage):
                if first is None:
                    first = time.monotonic() - start
                parts.append(text)
                self._emit(events, parser.feed(text))
            self._emit(events, parser.feed("", final=True))
        except asyncio.CancelledError:
            cancelled = True
            raise
        except LLMError as e:
            failure = {"type": "error", "code": e.code, "detail": e.detail}
        except Exception:
            log.exception("reply failed")
            failure = {"type": "error", "code": "internal", "detail": ""}
        finally:
            status = "interrupted" if cancelled else "error" if failure else "done"
            if parts:  # what was already shown is kept, marked if it was cut short
                self._add("assistant", "".join(parts), interrupted=status != "done")
            timing = self._record("fast", role, start, first, status, usage)
        events.put_nowait({**(failure or {"type": "replied", "emotion": parser.emotion}), "timing": timing})
        return failure is None and bool(parts)

    async def _consider(self, events: asyncio.Queue, role: Role) -> None:
        """Drafts the considered follow-up. Its failure never affects the fast reply."""
        start, first, parts, status, usage = time.monotonic(), None, [], "error", {}
        try:
            async for text in stream_chat(self.http, role, self.prompt(CONSIDER), usage):
                if first is None:
                    first = time.monotonic() - start
                parts.append(text)
            draft = "".join(parts).strip()
            parser = self._parser()
            parsed = parser.feed(draft, final=True)
            # Tolerant: "[neutral] [PASS]" or a reply with nothing said is a pass too.
            status = "passed" if not parser.text or PASS.lower() in draft.lower() else "done"
            if {"type": "muse"} in parsed:  # asked for with a pass too
                self.muse.kick()
        except asyncio.CancelledError:
            status = "abandoned"  # a newer message or stop: the draft is dropped, nothing written
            raise
        except LLMError as e:
            log.warning("considered reply failed: %s %s", e.code, e.detail)
        except Exception:
            log.exception("considered reply failed")
        finally:
            timing = self._record("considered", role, start, first, status, usage)
        if status == "done":
            self._add("assistant", draft)
            self._emit(events, [e for e in parsed if e["type"] != "delta"])
            events.put_nowait({"type": "considered", "text": parser.text, "emotion": parser.emotion, "timing": timing})
