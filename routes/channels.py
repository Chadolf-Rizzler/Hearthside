"""Messaging (Telegram) and phone notifications (Web Push)."""

from typing import Annotated

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import Field

from conversation.chat import Chat
from content.schemas import Strict
from channels.push import Subscription
from core.settings import SettingsStore
from channels.telegram import TOKEN

from routes import invalid

class TelegramIn(Strict):
    enabled: bool = False
    token: str | None = Field(None, max_length=100)  # None or empty: keep the saved one (the page never has it)
    allowed: list[Annotated[int, Field(gt=0)]] = Field([], max_length=20)
    spontaneous: bool = False
    # the limits (quiet hours, daily cap, rate, length) are not set from the page: the saved ones are kept


class UnsubscribeIn(Strict):
    endpoint: str = Field(max_length=2000)


def routes(chat: Chat, settings: SettingsStore) -> APIRouter:
    api = APIRouter()

    @api.get("/api/push")
    def push_status():
        return chat.push.status()

    @api.post("/api/push")
    async def push_subscribe(s: Subscription):
        if not chat.push.status()["installed"]:
            return JSONResponse({"error": "push not installed (run ./setup/install.sh --only push)"}, status_code=409)
        try:
            chat.push.subscribe(s)
        except OSError:
            return JSONResponse({"error": "cannot save"}, status_code=500)
        chat.reminders.wake()
        return chat.push.status()

    @api.delete("/api/push")
    async def push_unsubscribe(u: UnsubscribeIn):
        try:
            chat.push.unsubscribe(u.endpoint)
        except OSError:
            return JSONResponse({"error": "cannot save"}, status_code=500)
        return chat.push.status()

    @api.get("/api/telegram")
    def telegram_status():
        return chat.telegram.status()

    @api.put("/api/telegram")
    async def telegram_put(t: TelegramIn):
        if t.token and not TOKEN.match(t.token.strip()):
            return invalid([{"loc": ("token",), "msg": "not a bot token (digits:letters, from @BotFather)"}])
        saved = settings.value.telegram
        value = {**saved.model_dump(), **t.model_dump(exclude={"token"}), "token": (t.token or "").strip() or saved.token}
        try:
            settings.update({"telegram": value})
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.telegram.changed()
        return chat.telegram.status()

    @api.post("/api/telegram/test")
    async def telegram_test():
        return {**await chat.telegram.test(), "status": chat.telegram.status()}

    return api
