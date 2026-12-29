"""Settings and the model list of a model server."""

from collections.abc import Callable
from typing import Literal

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from conversation.chat import Chat
from content.loader import Content
from content.schemas import Strict
from conversation.llm import LLMError, Role, list_models
from actions.reminders import valid_zone
from channels.voice import TTS_LANGUAGES
from core.settings import SettingsStore

from routes import invalid

STT_MODELS = ("small", "medium", "large-v3-turbo")  # faster-whisper names, the installer's choices


class ModelsIn(Strict):
    role: Literal["fast", "considered", "muse", "memory", "embeddings", "vision"] = "fast"
    url: str = ""  # empty: the role's saved address
    key: str | None = None  # None: the role's saved key, only if the address is the saved one


def probe(settings: SettingsStore, req: ModelsIn, longest: float) -> Role:
    """The server as typed on the page, maybe not saved yet. Raises ValidationError."""
    saved = getattr(settings.value.roles, req.role)
    role = Role(url=req.url or saved.url, timeout=min(saved.timeout, longest))
    # The saved key is only ever sent to the saved address.
    role.key = req.key if req.key is not None else (saved.key if role.url == saved.url else "")
    return role


def routes(chat: Chat, content: Content, settings: SettingsStore, http: httpx.AsyncClient, scene_changed: Callable[[], None]) -> APIRouter:
    api = APIRouter()

    @api.get("/api/settings")
    def get_settings():
        names = lambda c: {i: content.get(c, i).name for i in content.ids(c)}  # noqa: E731
        # Name -> what to save: the installer's folder when it is there, else the name (faster-whisper downloads it).
        folder = lambda n: settings.path.parent / "models" / f"faster-whisper-{n}"  # noqa: E731
        return {
            **settings.public(), "first_launch": settings.first_launch, "busy": chat.busy,
            **{c: names(c) for c in ("personalities", "languages", "voices", "avatars")},
            "stt_models": {n: str(folder(n)) if folder(n).is_dir() else n for n in STT_MODELS},
            "tts_languages": {engine: sorted(langs) for engine, langs in TTS_LANGUAGES.items()},
        }

    @api.put("/api/settings")
    async def put_settings(patch: dict, force: bool = False):
        patch.pop("tools", None)  # /api/tools only: the page never has the env values to send back
        patch.pop("telegram", None)  # /api/telegram only: same for the token
        patch.pop("hermes", None)  # /api/hermes only: same for the key
        patch.pop("home", None)  # /api/home only: same for the token
        try:
            value = settings.preview({"welcomed": True, **patch})  # a save ends the welcome, but its own steps' ones
        except ValidationError as e:
            return invalid(e.errors())
        if value.timezone and not valid_zone(value.timezone):
            return invalid([{"loc": ("timezone",), "msg": "unknown time zone"}])
        # A model change mid-reply is refused; force stops the reply first.
        if value.roles != settings.value.roles and chat.busy:
            if not force:
                return JSONResponse({"error": "busy"}, status_code=409)
            await chat.stop()
        before = settings.value.roles.embeddings
        try:
            settings.save(value)
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.reminders.wake()  # a new time zone moves every due instant
        if value.roles.embeddings != before:  # vectors for the new model, in the background
            chat.memory.kick()
            chat.documents.wake()
        scene_changed()
        return get_settings()

    @api.post("/api/models")
    async def models(req: ModelsIn):
        try:
            return {"models": await list_models(http, probe(settings, req, 15.0))}
        except ValidationError as e:
            return invalid(e.errors())
        except LLMError as e:
            return JSONResponse({"code": e.code, "detail": e.detail}, status_code=502)

    return api
