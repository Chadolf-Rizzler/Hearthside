"""Reminders, page visibility and the page's event stream (SSE)."""

import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import Field

from conversation.chat import Chat
from content.schemas import Strict
from actions.reminders import Repeat, Text


class ReminderIn(Strict):
    text: Text
    due: datetime  # local wall time, "YYYY-MM-DDTHH:MM"
    repeat: Repeat | None = None


class PostponeIn(Strict):
    due: datetime


class PauseIn(Strict):
    paused: bool


class PageIn(Strict):
    visible: bool


class DeliveredIn(Strict):
    ids: list[int] = Field(max_length=100)


def routes(chat: Chat) -> APIRouter:
    api = APIRouter()

    reminders = chat.reminders

    # Routes that change state are async def: on the event loop, like the scheduler sharing the store.
    def _saved(fn, *args):
        try:
            result = fn(*args)
        except OSError:
            raise HTTPException(500, "cannot save reminders") from None
        reminders.wake()
        return result

    @api.get("/api/reminders")
    def list_reminders():
        return {"timezone": str(reminders.store.tz), "reminders": [reminders.store.public(r) for r in reminders.store.upcoming()]}

    @api.post("/api/reminders")
    async def add_reminder(r: ReminderIn):
        return reminders.store.public(_saved(reminders.store.add, r.text, r.due, r.repeat))

    @api.patch("/api/reminders/{rid}")
    async def postpone_reminder(rid: int, p: PostponeIn):
        return {"postponed": _saved(reminders.store.postpone, rid, p.due)}

    @api.post("/api/reminders/{rid}/pause")
    async def pause_task(rid: int, p: PauseIn):
        return {"done": _saved(reminders.store.pause, rid, p.paused)}

    @api.delete("/api/reminders/{rid}")
    async def cancel_reminder(rid: int):
        return {"cancelled": _saved(reminders.store.cancel, rid)}

    @api.post("/api/reminders/delivered")
    async def reminders_delivered(d: DeliveredIn):
        """The page confirms it showed fired reminders: only then do they leave the outbox."""
        return {"delivered": _saved(reminders.delivered, d.ids)}

    @api.post("/api/page")
    async def page_visibility(p: PageIn):
        """Sent by the page when it is hidden or shown: a page nobody sees comes last in the reminder cascade."""
        reminders.seen(p.visible)
        return {"present": reminders.present}

    @api.get("/api/events")
    async def page_events():
        """Server-sent events to the open page: fired reminders and spontaneous companion messages."""
        queue = reminders.subscribe()

        async def stream():
            try:
                yield ": connected\n\n"
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 15)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    yield f"data: {json.dumps(event)}\n\n"
            finally:
                reminders.unsubscribe(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"cache-control": "no-store"})

    return api
