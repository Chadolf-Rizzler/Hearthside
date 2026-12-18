"""Conversation: the chat stream, history, memories, relationship level, private thoughts, timings."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import Field, StringConstraints

from ..conversation.chat import TERMINAL, Chat
from ..content.loader import Content
from ..content.schemas import Strict
from ..conversation.expression import spoken

from . import invalid

class ChatIn(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class StopIn(Strict):
    heard: str = Field("", max_length=20_000)  # what the voice had said when it was cut off


class BondIn(Strict):
    enabled: bool | None = None
    paused: bool | None = None
    fixed: int | None | Literal["keep"] = "keep"  # None: follow the counts again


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

    @api.get("/api/relationship")
    def relationship():
        return chat.bonds.explain()

    @api.put("/api/relationship")
    def relationship_control(b: BondIn):
        if isinstance(b.fixed, int) and b.fixed < 0:
            return invalid([{"loc": ("fixed",), "msg": "must be 0 or more"}])
        chat.bonds.control(b.enabled, b.paused, b.fixed)
        return chat.bonds.explain()

    @api.post("/api/relationship/reset")
    def relationship_reset():
        chat.bonds.reset()
        return chat.bonds.explain()

    @api.delete("/api/relationship")
    def relationship_erase():
        chat.bonds.erase()
        return chat.bonds.explain()

    @api.get("/api/muse")
    def muse_journal():
        return {"journal": chat.muse.public()}

    @api.delete("/api/muse")
    def muse_clear():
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

    @api.delete("/api/memories/{memory_id}")
    async def forget_memory(memory_id: int):
        return {"forgotten": chat.memory.store.forget(memory_id)}

    @api.get("/api/timings")
    def timings():
        return list(chat.timings)

    return api
