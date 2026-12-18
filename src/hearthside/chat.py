"""Conversation turns: the newest message preempts the reply in progress, stop interrupts it,
and the history is persisted. A failing turn ends with an error event, never an exception."""

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from .atomic import atomic_write, quarantine
from .content import Content
from .llm import LLMError, stream_chat
from .settings import SettingsStore

log = logging.getLogger(__name__)

CONTEXT_MESSAGES = 40  # shortcut: fixed window of recent messages, upgrade when long-term memory lands


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    at: str
    interrupted: bool = False


History = TypeAdapter(list[Message])


class Chat:
    def __init__(self, content: Content, settings: SettingsStore, http: httpx.AsyncClient, path: Path):
        self.content, self.settings, self.http, self.path = content, settings, http, Path(path)
        self.history = self._load()
        self.timings: deque[dict] = deque(maxlen=200)
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def _load(self) -> list[Message]:
        try:
            return History.validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return []
        except (ValidationError, OSError):
            quarantine(self.path)
            return []

    def _add(self, role: str, content: str, interrupted: bool = False) -> None:
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.history.append(Message(role=role, content=content, at=at, interrupted=interrupted))
        try:
            # shortcut: rewrites the whole file per message, upgrade to an append log if histories get large
            atomic_write(self.path, History.dump_json(self.history))
        except OSError:
            log.exception("cannot save the conversation history")

    def prompt(self) -> list[dict]:
        s = self.settings.value
        # Read every turn: hot reload and fallback to the default personality come for free.
        persona = self.content.get("personalities", s.personality)
        speech = self.content.get("languages", s.speech_language).speech
        system = "\n\n".join(p for p in (persona.text, speech.instructions, speech.style) if p)
        recent = [{"role": m.role, "content": m.content} for m in self.history[-CONTEXT_MESSAGES:]]
        return [{"role": "system", "content": system}, *recent]

    async def send(self, text: str) -> asyncio.Queue:
        """Starts a reply to `text`, interrupting the one in progress. Returns its event queue;
        the last event has a type other than "delta"."""
        async with self._lock:
            await self.stop()  # the old turn records its partial reply before this message is added
            self._add("user", text)
            events: asyncio.Queue = asyncio.Queue()
            self._task = asyncio.create_task(self._reply(events))
            return events

    async def stop(self) -> bool:
        task = self._task
        if task is None or task.done():
            return False
        task.cancel()
        await asyncio.wait([task])  # wait, not await: never re-raises the task's cancellation here
        return True

    async def _reply(self, events: asyncio.Queue) -> None:
        role = self.settings.value.roles.fast
        start, first, parts = time.monotonic(), None, []
        end: dict = {"type": "done"}
        try:
            async for text in stream_chat(self.http, role, self.prompt()):
                if first is None:
                    first = time.monotonic() - start
                parts.append(text)
                events.put_nowait({"type": "delta", "text": text})
        except asyncio.CancelledError:
            end = {"type": "interrupted"}
            raise
        except LLMError as e:
            end = {"type": "error", "code": e.code, "detail": e.detail}
        except Exception:
            log.exception("reply failed")
            end = {"type": "error", "code": "internal", "detail": ""}
        finally:
            if parts:  # what was already shown is kept, marked if it was cut short
                self._add("assistant", "".join(parts), interrupted=end["type"] != "done")
            timing = {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "role": "fast",
                "model": role.model,
                "first_token": None if first is None else round(first, 3),
                "total": round(time.monotonic() - start, 3),
                "status": end["type"],
            }
            self.timings.append(timing)
            events.put_nowait({**end, "timing": timing})
