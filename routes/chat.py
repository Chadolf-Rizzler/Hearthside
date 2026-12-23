"""Conversation: the chat stream, history, memories, private thoughts, timings."""

import json
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import Field, StringConstraints

from conversation.chat import Chat
from content.loader import Content
from content.schemas import Strict
from conversation.expression import TERMINAL, spoken
from knowledge.memory import BASES, KINDS


class ChatIn(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class StopIn(Strict):
    heard: str = Field("", max_length=20_000)  # what the voice had said when it was cut off


class MemoryIn(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    kind: Literal[KINDS] = "other"  # a field not sent stays as it was
    basis: Literal[BASES] = "fact"
    event: date | None = None


def routes(chat: Chat, content: Content) -> APIRouter:
    api = APIRouter()

    @api.post("/api/chat")
    async def send(message: ChatIn):
        events = await chat.send(message.text)

        async def stream():
            while True:
                event = await events.get()
                yield json.dumps(event) + "\n"
                if event["type"] in TERMINAL:
                    return

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @api.post("/api/chat/stop")
    async def stop(body: StopIn | None = None):
        return {"stopped": await chat.interrupt(body.heard if body else None)}

    @api.get("/api/muse")
    def muse_journal():
        return {"journal": chat.muse.public()}

    @api.delete("/api/muse")
    async def muse_clear():
        chat.muse.clear()
        return {"journal": []}

    @api.get("/api/history")
    def history():
        emotions = content.get("emotions")
        return [{**m.model_dump(), "said": spoken(m.said, emotions) if m.role == "assistant" else m.content}
                for m in chat.history]

    @api.get("/api/format", response_class=PlainTextResponse)
    def reply_format():
        """The generated reply-format documentation, as the model receives it."""
        return chat.format_doc()

    @api.delete("/api/history")
    async def clear_history():
        await chat.clear()
        return {"cleared": True}

    @api.get("/api/memories")
    async def memories():  # async: on the event loop like the writer, which shares the connection
        return chat.memory.store.all()

    @api.put("/api/memories/{memory_id}")
    async def correct_memory(memory_id: int, m: MemoryIn):
        chat.muse.cancel()  # it may be thinking about the old version
        new = await chat.memory.correct(memory_id, m.model_dump(mode="json", exclude_unset=True))
        return {"id": new} if new else JSONResponse({"error": "no such current memory"}, status_code=404)

    @api.delete("/api/memories/{memory_id}")
    async def forget_memory(memory_id: int):
        chat.muse.cancel()  # it may be about to speak of it
        return {"forgotten": chat.memory.store.forget(memory_id)}

    @api.get("/api/timings")
    def timings():
        return list(chat.timings)

    return api
