"""Local web server: pages, chat, settings, health, content diagnostics, cross-site protection."""

import asyncio
import hashlib
import json
import mimetypes
import secrets
import shlex
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, StringConstraints, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .content.avatar import ID, describe, import_avatar, remove_avatar, save_mapping
from .conversation.chat import TERMINAL, Chat
from .atomic import atomic_write
from .content.loader import Content, watch
from .content.schemas import IMAGE_SUFFIXES, Strict, Style
from .conversation.expression import spoken
from .actions.hermes import HermesError
from .conversation.llm import LLMError, Role, list_models
from .content.packs import MAX_ENTRY, MAX_PACK, PackError, export_pack, import_pack
from .channels.push import Subscription
from .actions.reminders import Repeat, Text, valid_zone
from .settings import HHMM, Collection, SettingsStore, ToolServer
from .channels.telegram import TOKEN
from .channels.voice import MAX_SENTENCE, MAX_UTTERANCE, Recognizer, VoiceError, synthesize

# The system's table may lack these (Windows, minimal Linux): WebAssembly only compiles streamed as application/wasm.
for _type, _suffix in [("application/wasm", ".wasm"), ("text/javascript", ".mjs"), ("application/octet-stream", ".onnx")]:
    mimetypes.add_type(_type, _suffix)

WEB_DIR = Path(__file__).parent / "web"
LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class ChatIn(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class StopIn(Strict):
    heard: str = Field("", max_length=20_000)  # what the voice had said when it was cut off


class SayIn(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SENTENCE)]
    emotion: str = Field("", max_length=64)


class MappingIn(Strict):
    expressions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)
    motions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)


class SpeakingIn(Strict):
    speaking: bool


class BondIn(Strict):
    enabled: bool | None = None
    paused: bool | None = None
    fixed: int | None | Literal["keep"] = "keep"  # None: follow the counts again


class ToolIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    command: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8192)]
    env: dict[str, Annotated[str, StringConstraints(max_length=4096)]] | None = Field(None, max_length=50)  # None: keep
    enabled: bool = True
    isolated: bool = True
    off: list[Annotated[str, StringConstraints(max_length=200)]] = Field([], max_length=500)


MAX_CORE = 4 * 1024 * 1024  # Live2D Cubism Core is about 200 KB


class ModelsIn(Strict):
    role: Literal["fast", "considered", "muse", "memory", "embeddings"] = "fast"
    url: str = ""  # empty: the role's saved address
    key: str | None = None  # None: the role's saved key, only if the address is the saved one


class ReminderIn(Strict):
    text: Text
    due: datetime  # local wall time, "YYYY-MM-DDTHH:MM"
    repeat: Repeat | None = None


class PostponeIn(Strict):
    due: datetime


class CollectionIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    folders: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]] = \
        Field(min_length=1, max_length=50)
    enabled: bool = True


class PageIn(Strict):
    visible: bool


class TelegramIn(Strict):
    enabled: bool = False
    token: str | None = Field(None, max_length=100)  # None or empty: keep the saved one (the page never has it)
    allowed: list[Annotated[int, Field(gt=0)]] = Field([], max_length=20)
    spontaneous: bool = False
    quiet_start: str = Field("22:00", pattern=HHMM)
    quiet_end: str = Field("08:00", pattern=HHMM)
    daily_cap: int = Field(3, ge=0, le=50)
    per_minute: int = Field(10, ge=1, le=60)
    max_length: int = Field(2000, ge=1, le=4000)


class HermesIn(Strict):
    enabled: bool = False
    url: str = Field("", max_length=500)
    key: str | None = Field(None, max_length=500)  # None or empty: keep the saved one (the page never has it)


class AnswerIn(Strict):
    text: str = Field(min_length=1, max_length=1000)


class UnsubscribeIn(Strict):
    endpoint: str = Field(max_length=2000)


class DeliveredIn(Strict):
    ids: list[int] = Field(max_length=100)


def create_app(
    content: Content, port: int, data_dir: Path, http: httpx.AsyncClient | None = None,
    watch_interval: float = 1.0, remote: list[str] = (),
) -> FastAPI:
    """`remote`: host names of a private-network proxy that serves this app over HTTPS (e.g. `tailscale
    serve`), as "name" or "name:port". The server still listens on loopback only; the proxy connects there."""
    # Fixed allowlist, not "Origin equals Host": a DNS-rebinding page controls both.
    allowed_origins = {f"http://{h}:{port}" for h in LOCAL_HOSTS} | {f"https://{r}" for r in remote}
    allowed_hosts = [*LOCAL_HOSTS, *(r.rsplit(":", 1)[0] if r.count(":") == 1 else r for r in remote)]
    settings = SettingsStore(Path(data_dir) / "settings.json")
    http = http or httpx.AsyncClient()
    chat = Chat(content, settings, http, Path(data_dir))
    core = Path(data_dir) / "vendor" / "live2dcubismcore.min.js"
    scene_changed = lambda: chat.reminders.broadcast({"type": "avatar"})  # noqa: E731  the page redraws

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(watch(content, watch_interval, scene_changed))
        chat.memory.kick()  # catches up on messages a crash or a failure left unprocessed
        scheduler = asyncio.create_task(chat.reminders.run())
        scanner = asyncio.create_task(chat.documents.run())
        tools = asyncio.create_task(chat.tools.run())
        muse = asyncio.create_task(chat.muse.run())
        telegram = asyncio.create_task(chat.telegram.run())
        hermes = asyncio.create_task(chat.hermes.run())
        yield
        hermes.cancel()
        telegram.cancel()
        await chat.telegram.close()
        tools.cancel()
        muse.cancel()
        await chat.muse.close()
        await chat.tools.close()  # stops the tool programs
        task.cancel()
        scheduler.cancel()
        scanner.cancel()
        await asyncio.wait([scanner])
        chat.documents.store.close()
        await chat.reminders.close()
        await chat.stop()
        await chat.memory.close()
        await http.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.chat = chat

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        # The event stream too: subscribing re-sends unconfirmed reminders to every open page.
        if request.method in UNSAFE_METHODS or request.url.path == "/api/events":
            source = request.headers.get("origin") or request.headers.get("referer")
            cross_site = request.headers.get("sec-fetch-site") == "cross-site"
            if cross_site or (source and _origin(source) not in allowed_origins):
                return JSONResponse({"error": "cross-origin request refused"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        return _invalid(exc.errors())

    # Added last so it runs first: rejects rebinding hosts on every request, reads included.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.get("/health")
    def health():
        levels = [i.level for i in content.issues]
        return {"status": "ok", "content": {"errors": levels.count("error"), "warnings": levels.count("warning")}}

    @app.get("/api/content/issues")
    def issues():
        return content.issue_list()

    @app.post("/api/content/reload")
    def reload():
        content.reload()
        scene_changed()
        return {"issues": len(content.issues)}

    @app.get("/api/i18n/{lang}")
    def i18n(lang: str):
        return content.get("languages", lang).ui

    @app.post("/api/chat")
    async def send(message: ChatIn):
        events = await chat.send(message.text)

        async def stream():
            while True:
                event = await events.get()
                yield json.dumps(event) + "\n"
                if event["type"] in TERMINAL:
                    return

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @app.post("/api/chat/stop")
    async def stop(body: StopIn | None = None):
        return {"stopped": await chat.interrupt(body.heard if body else None)}

    recognizer = Recognizer()

    @app.post("/api/voice/say")
    async def say(req: SayIn):
        """One sentence of the reply as WAV. Errors are codes: the page then just stays silent."""
        try:
            audio = await synthesize(http, settings.value.tts, content, settings.value.voice, req.text, req.emotion)
        except VoiceError as e:
            return JSONResponse({"code": e.code}, status_code=e.status)
        return Response(audio, media_type="audio/wav", headers={"cache-control": "no-store"})

    @app.post("/api/voice/listen")
    async def listen(request: Request):
        """One utterance (16 kHz mono 16-bit PCM) to text. The transcript is never logged."""
        pcm = bytearray()
        async for chunk in request.stream():
            pcm += chunk
            if len(pcm) > MAX_UTTERANCE:
                return JSONResponse({"code": "too_long"}, status_code=413)
        s = settings.value
        try:
            text = await asyncio.to_thread(recognizer.transcribe, bytes(pcm), s.speech_language, s.stt_model, s.stt_device)
        except VoiceError as e:
            return JSONResponse({"code": e.code}, status_code=e.status)
        return {"text": text}

    @app.post("/api/voice/speaking")
    def voice_speaking(s: SpeakingIn):
        """Sent by the page every few seconds while it plays her voice: the muse and tool results wait."""
        chat.heard_speaking(s.speaking)
        return {"speaking": chat.speaking}

    @app.get("/api/relationship")
    def relationship():
        return chat.bonds.explain()

    @app.put("/api/relationship")
    def relationship_control(b: BondIn):
        if isinstance(b.fixed, int) and b.fixed < 0:
            return _invalid([{"loc": ("fixed",), "msg": "must be 0 or more"}])
        chat.bonds.control(b.enabled, b.paused, b.fixed)
        return chat.bonds.explain()

    @app.post("/api/relationship/reset")
    def relationship_reset():
        chat.bonds.reset()
        return chat.bonds.explain()

    @app.delete("/api/relationship")
    def relationship_erase():
        chat.bonds.erase()
        return chat.bonds.explain()

    @app.get("/api/muse")
    def muse_journal():
        return {"journal": chat.muse.public()}

    @app.delete("/api/muse")
    def muse_clear():
        chat.muse.clear()
        return {"journal": []}

    @app.get("/api/voice")
    def voice_info():
        """What the page needs to decide whether to speak: no request to the speech server."""
        v = content.get("voices", settings.value.voice)
        return {"configured": bool(settings.value.tts.url), "voice": bool(v and v.reference)}

    @app.get("/api/sounds/{name}")
    def sound(name: str):
        rel = content.get("emotions").sounds.get(name, "")
        path = content.asset("emotions", "default", rel)
        return FileResponse(path) if path else Response(status_code=404)

    @app.get("/api/history")
    def history():
        emotions = content.get("emotions")
        return [{**m.model_dump(), "said": spoken(m.said, emotions) if m.role == "assistant" else m.content}
                for m in chat.history]

    @app.get("/api/format", response_class=PlainTextResponse)
    def reply_format():
        """The generated reply-format documentation, as the model receives it."""
        return chat.format_doc()

    @app.delete("/api/history")
    async def clear_history():
        await chat.clear()
        return {"cleared": True}

    @app.get("/api/memories")
    async def memories():  # async: on the event loop like the writer, which shares the connection
        return chat.memory.store.all()

    @app.delete("/api/memories/{memory_id}")
    async def forget_memory(memory_id: int):
        return {"forgotten": chat.memory.store.forget(memory_id)}

    reminders = chat.reminders

    def _saved(fn, *args):
        try:
            result = fn(*args)
        except OSError:
            raise HTTPException(500, "cannot save reminders") from None
        reminders.wake()
        return result

    @app.get("/api/reminders")
    def list_reminders():
        return {"timezone": str(reminders.store.tz), "reminders": [reminders.store.public(r) for r in reminders.store.upcoming()]}

    @app.post("/api/reminders")
    def add_reminder(r: ReminderIn):
        return reminders.store.public(_saved(reminders.store.add, r.text, r.due, r.repeat))

    @app.patch("/api/reminders/{rid}")
    def postpone_reminder(rid: int, p: PostponeIn):
        return {"postponed": _saved(reminders.store.postpone, rid, p.due)}

    @app.delete("/api/reminders/{rid}")
    def cancel_reminder(rid: int):
        return {"cancelled": _saved(reminders.store.cancel, rid)}

    @app.post("/api/reminders/delivered")
    async def reminders_delivered(d: DeliveredIn):
        """The page confirms it showed fired reminders: only then do they leave the outbox."""
        return {"delivered": _saved(reminders.delivered, d.ids)}

    @app.post("/api/page")
    def page_visibility(p: PageIn):
        """Sent by the page when it is hidden or shown: a page nobody sees comes last in the reminder cascade."""
        reminders.seen(p.visible)
        return {"present": reminders.present}

    @app.get("/api/events")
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

    documents = chat.documents

    def _save_collections(collections: list[Collection]) -> JSONResponse | dict:
        try:
            settings.update({"collections": [c.model_dump() for c in collections]})
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        documents.wake()  # a new or edited collection is scanned now
        return documents.status()

    def _collection(cid: str, c: CollectionIn) -> Collection | JSONResponse:
        folders = [str(Path(f).expanduser()) for f in c.folders]
        bad = [{"loc": ("folders", i), "msg": "not an existing folder (give its full path)"}
               for i, f in enumerate(folders) if not Path(f).is_absolute() or not Path(f).is_dir()]
        return _invalid(bad) if bad else Collection(id=cid, name=c.name, folders=folders, enabled=c.enabled)

    @app.get("/api/documents")
    async def documents_status():  # async: the index is used from the event loop only
        return documents.status()

    @app.post("/api/documents")
    async def collection_add(c: CollectionIn):
        new = _collection(secrets.token_hex(4), c)
        if isinstance(new, JSONResponse):
            return new
        return _save_collections([*settings.value.collections, new])

    @app.put("/api/documents/{cid}")
    async def collection_edit(cid: str, c: CollectionIn):
        if cid not in {x.id for x in settings.value.collections}:
            return JSONResponse({"error": "no such collection"}, status_code=404)
        new = _collection(cid, c)
        if isinstance(new, JSONResponse):
            return new
        return _save_collections([new if x.id == cid else x for x in settings.value.collections])

    @app.delete("/api/documents/{cid}")
    async def collection_remove(cid: str):
        """Forgets the collection and its index. The files themselves are never touched."""
        result = _save_collections([x for x in settings.value.collections if x.id != cid])
        if not isinstance(result, JSONResponse):
            documents.store.remove(cid)
        return result

    @app.post("/api/documents/scan")
    async def documents_scan():
        documents.wake()
        return {"scanning": True}

    def _save_tools(servers: list[ToolServer]) -> JSONResponse | dict:
        try:
            settings.update({"tools": [x.model_dump() for x in servers]})
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.tools.refresh()
        return chat.tools.status()

    def _tool_server(sid: str, t: ToolIn, old: ToolServer | None) -> ToolServer | JSONResponse:
        try:
            command = shlex.split(t.command)  # argv, never run by a shell
        except ValueError:
            return _invalid([{"loc": ("command",), "msg": "unbalanced quotes"}])
        env = old.env if old else {}
        if t.env is not None:  # an empty value keeps the saved one (the page never sees them)
            env = {k: v or env[k] for k, v in t.env.items() if v or k in env}
        try:
            return ToolServer(id=sid, name=t.name, command=command, env=env, enabled=t.enabled,
                              isolated=t.isolated, off=t.off)
        except ValidationError as e:
            return _invalid(e.errors())

    @app.get("/api/tools")
    def tools_status():
        return chat.tools.status()

    @app.post("/api/tools")
    async def tool_add(t: ToolIn):
        new = _tool_server(secrets.token_hex(4), t, None)
        return new if isinstance(new, JSONResponse) else _save_tools([*settings.value.tools, new])

    @app.put("/api/tools/{sid}")
    async def tool_edit(sid: str, t: ToolIn):
        old = next((x for x in settings.value.tools if x.id == sid), None)
        if old is None:
            return JSONResponse({"error": "no such tool server"}, status_code=404)
        new = _tool_server(sid, t, old)
        if isinstance(new, JSONResponse):
            return new
        return _save_tools([new if x.id == sid else x for x in settings.value.tools])

    @app.delete("/api/tools/{sid}")
    async def tool_remove(sid: str):
        return _save_tools([x for x in settings.value.tools if x.id != sid])

    @app.get("/api/push")
    def push_status():
        return chat.push.status()

    @app.post("/api/push")
    def push_subscribe(s: Subscription):
        if not chat.push.status()["installed"]:
            return JSONResponse({"error": "push not installed (uv sync --extra push)"}, status_code=409)
        try:
            chat.push.subscribe(s)
        except OSError:
            return JSONResponse({"error": "cannot save"}, status_code=500)
        chat.reminders.wake()
        return chat.push.status()

    @app.delete("/api/push")
    def push_unsubscribe(u: UnsubscribeIn):
        try:
            chat.push.unsubscribe(u.endpoint)
        except OSError:
            return JSONResponse({"error": "cannot save"}, status_code=500)
        return chat.push.status()

    @app.get("/api/telegram")
    def telegram_status():
        return chat.telegram.status()

    @app.put("/api/telegram")
    def telegram_put(t: TelegramIn):
        if t.token and not TOKEN.match(t.token.strip()):
            return _invalid([{"loc": ("token",), "msg": "not a bot token (digits:letters, from @BotFather)"}])
        value = {**t.model_dump(exclude={"token"}), "token": (t.token or "").strip() or settings.value.telegram.token}
        try:
            settings.update({"telegram": value})
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.telegram.changed()
        return chat.telegram.status()

    @app.post("/api/telegram/test")
    async def telegram_test():
        return {**await chat.telegram.test(), "status": chat.telegram.status()}

    @app.get("/api/hermes")
    def hermes_status():
        return chat.hermes.status()

    @app.put("/api/hermes")
    def hermes_put(h: HermesIn):
        value = {**h.model_dump(exclude={"key"}), "url": h.url.strip(),
                 "key": (h.key or "").strip() or settings.value.hermes.key}
        try:
            settings.update({"hermes": value})
        except ValidationError as e:
            return _invalid(e.errors())
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.hermes.changed()
        return chat.hermes.status()

    @app.post("/api/hermes/test")
    async def hermes_test():
        return {**await chat.hermes.test(), "status": chat.hermes.status()}

    async def _hermes_do(action) -> JSONResponse | dict:
        try:
            await action
        except HermesError as e:
            return JSONResponse({"error": e.code}, status_code={"no_task": 404, "not_configured": 409}.get(e.code, 502))
        return chat.hermes.status()

    @app.post("/api/hermes/tasks/{job}/answer")
    async def hermes_answer(job: str, a: AnswerIn):
        return await _hermes_do(chat.hermes.answer(job, a.text))

    @app.post("/api/hermes/tasks/{job}/stop")
    async def hermes_stop(job: str):
        return await _hermes_do(chat.hermes.stop(job))

    @app.delete("/api/hermes/tasks/{job}")
    def hermes_forget(job: str):
        if not chat.hermes.forget(job):
            return JSONResponse({"error": "no_task"}, status_code=404)
        return chat.hermes.status()

    @app.get("/api/timings")
    def timings():
        return list(chat.timings)

    @app.get("/api/settings")
    def get_settings():
        names = lambda c: {i: content.get(c, i).name for i in content.ids(c)}  # noqa: E731
        return {
            **settings.public(), "first_launch": settings.first_launch, "busy": chat.busy,
            **{c: names(c) for c in ("personalities", "languages", "styles", "voices", "avatars", "relationships")},
        }

    @app.put("/api/settings")
    async def put_settings(patch: dict, force: bool = False):
        patch.pop("tools", None)  # /api/tools only: the page never has the env values to send back
        patch.pop("telegram", None)  # /api/telegram only: same for the token
        patch.pop("hermes", None)  # /api/hermes only: same for the key
        try:
            value = settings.preview(patch)
        except ValidationError as e:
            return _invalid(e.errors())
        if value.timezone and not valid_zone(value.timezone):
            return _invalid([{"loc": ("timezone",), "msg": "unknown time zone"}])
        # A model change mid-reply is refused; force stops the reply first.
        if value.roles != settings.value.roles and chat.busy:
            if not force:
                return JSONResponse({"error": "busy"}, status_code=409)
            await chat.stop()
        try:
            settings.save(value)
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.reminders.wake()  # a new time zone moves every due instant
        scene_changed()
        return get_settings()

    @app.get("/api/style")
    def style():
        style_id = settings.value.style
        s = content.get("styles", style_id)
        image = s.is_image() and content.asset("styles", style_id, s.background)
        return {**s.model_dump(exclude={"background"}), "background": "" if s.is_image() else s.background,
                "background_image": f"/api/style/background?v={image.stat().st_mtime_ns}" if image else ""}

    def _set_background(value: str, blob: bytes = b"") -> JSONResponse | dict:
        """The active style's background, set from the scene. Only a user style file can change."""
        style_id = settings.value.style
        item = content.content_dir / "styles" / f"{style_id}.json"
        if not ID.match(style_id) or not item.is_file():
            return JSONResponse({"error": "the active style is not a file in content/styles/"}, status_code=404)
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
            Style.model_validate({**data, "background": value})
        except (ValueError, ValidationError):  # the style file is broken: not ours to rewrite
            return JSONResponse({"error": "the active style file is invalid"}, status_code=422)
        try:
            if blob:
                atomic_write(content.content_dir / "styles" / style_id / value, blob)
            atomic_write(item, json.dumps({**data, "background": value}, ensure_ascii=False, indent=2))
        except OSError:
            return JSONResponse({"error": "cannot save the style"}, status_code=500)
        content.reload()
        return style()

    @app.put("/api/style/background")
    async def style_background_put(request: Request, name: str = Query(max_length=200)):
        suffix = PurePosixPath(name).suffix.lower()
        if suffix not in IMAGE_SUFFIXES:
            return JSONResponse({"error": "not an image"}, status_code=422)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_ENTRY:
                return JSONResponse({"error": "too large"}, status_code=413)
        if not body:
            return JSONResponse({"error": "empty file"}, status_code=422)
        return _set_background(f"background{suffix}", bytes(body))

    @app.delete("/api/style/background")
    def style_background_delete():
        return _set_background("")

    @app.get("/api/style/background")
    def style_background():
        s = content.get("styles", settings.value.style)
        path = s.is_image() and content.asset("styles", settings.value.style, s.background)
        return FileResponse(path) if path else Response(status_code=404)

    # --- avatars ---
    @app.get("/api/avatar")
    def active_avatar():
        return describe(content, settings.value.avatar, core.is_file())

    @app.get("/api/avatars/{avatar_id}")
    def avatar_info(avatar_id: str):
        """Any avatar, active or not: the import preview and the mapping editor use it."""
        return describe(content, avatar_id, core.is_file())

    @app.get("/api/avatars/{avatar_id}/files/{rel:path}")
    def avatar_file(avatar_id: str, rel: str):
        path = avatar_id in content.items.get("avatars", {}) and content.asset("avatars", avatar_id, rel)
        return FileResponse(path, headers={"cache-control": "no-cache"}) if path else Response(status_code=404)

    @app.post("/api/avatars/import")
    async def avatar_import(request: Request, name: str = Query("", max_length=200), overwrite: bool = False):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_PACK:
                return JSONResponse({"error": "too large"}, status_code=413)
        try:
            result = await asyncio.to_thread(import_avatar, content, bytes(body), name, overwrite)
        except PackError as e:
            return JSONResponse(e.payload, status_code=e.status)
        except OSError:
            return JSONResponse({"error": "cannot write the avatar's files"}, status_code=500)
        scene_changed()
        return result

    @app.delete("/api/avatars/{avatar_id}")
    def avatar_remove(avatar_id: str):
        try:
            removed = remove_avatar(content, avatar_id)
        except OSError:
            return JSONResponse({"error": "cannot remove the avatar's files"}, status_code=500)
        scene_changed()
        return {"removed": removed}

    @app.put("/api/avatars/{avatar_id}/mapping")
    def avatar_mapping(avatar_id: str, m: MappingIn):
        try:
            if not save_mapping(content, avatar_id, m.expressions, m.motions):
                return JSONResponse({"error": "not a valid user avatar"}, status_code=404)
        except ValidationError as e:
            return _invalid(e.errors())
        except OSError:
            return JSONResponse({"error": "cannot save the avatar"}, status_code=500)
        scene_changed()
        return describe(content, avatar_id, core.is_file())

    @app.get("/api/live2d/core")
    def live2d_core():
        """Live2D Cubism Core is not ours to ship: the user drops their own copy, kept in data/vendor/."""
        return FileResponse(core, media_type="text/javascript") if core.is_file() else Response(status_code=404)

    @app.put("/api/live2d/core")
    async def live2d_core_put(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_CORE:
                return JSONResponse({"error": "too large"}, status_code=413)
        if b"Live2DCubismCore" not in body:
            return JSONResponse({"error": "not live2dcubismcore.min.js"}, status_code=422)
        try:
            atomic_write(core, bytes(body))
        except OSError:
            return JSONResponse({"error": "cannot save the file"}, status_code=500)
        scene_changed()
        return {"saved": True}

    @app.get("/api/packs/items")
    def pack_items():
        return [{"item": f"{c}/{i}", "name": getattr(item, "name", i)}
                for c, by_id in content.items.items() for i, item in by_id.items()]

    @app.get("/api/packs/export")
    def pack_export(name: str = "pack", item: Annotated[list[str] | None, Query()] = None):
        try:
            data = export_pack(content, name, item)
        except PackError as e:
            return JSONResponse(e.payload, status_code=e.status)
        filename = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:60] or "pack"
        return Response(data, media_type="application/zip",
                        headers={"content-disposition": f'attachment; filename="{filename}.zip"'})

    @app.post("/api/packs/import")
    async def pack_import(request: Request, overwrite: bool = False):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_PACK:
                return JSONResponse({"error": "pack too large"}, status_code=413)
        try:
            return await asyncio.to_thread(import_pack, content, bytes(body), overwrite)
        except PackError as e:
            return JSONResponse(e.payload, status_code=e.status)
        except OSError:
            return JSONResponse({"error": "cannot write the pack's files"}, status_code=500)

    @app.post("/api/models")
    async def models(req: ModelsIn):
        saved = getattr(settings.value.roles, req.role)
        try:
            probe = Role(url=req.url or saved.url, timeout=min(saved.timeout, 15.0))
        except ValidationError as e:
            return _invalid(e.errors())
        # The saved key is only ever sent to the saved address.
        probe.key = req.key if req.key is not None else (saved.key if probe.url == saved.url else "")
        try:
            return {"models": await list_models(http, probe)}
        except LLMError as e:
            return JSONResponse({"code": e.code, "detail": e.detail}, status_code=502)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        ui = content.get("languages", settings.value.ui_language or "en").ui
        style = content.get("styles", settings.value.style)
        colour = lambda k, d: style.colors.get(k, d) if style.colors.get(k, d).startswith("#") else d  # noqa: E731
        icons = [{"src": f"/static/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any maskable"}
                 for n in (192, 512)]
        return JSONResponse({
            "name": ui.get("app.title", "Hearthside"), "short_name": ui.get("app.title", "Hearthside"),
            "start_url": "/", "scope": "/", "display": "standalone", "icons": icons,
            "background_color": colour("background", "#1e1b18"), "theme_color": colour("background", "#1e1b18"),
        }, media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        """At the root, to control every page. Carries a fingerprint of the web files: any change makes
        the browser install a new worker, which waits until the person accepts the update."""
        return Response((WEB_DIR / "sw.js").read_text(encoding="utf-8").replace("__VERSION__", _web_version()),
                        media_type="text/javascript", headers={"cache-control": "no-cache"})

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/welcome") if settings.first_launch else FileResponse(WEB_DIR / "index.html")

    for route, page in [("/welcome", "welcome.html"), ("/settings", "settings.html"), ("/errors", "errors.html"),
                        ("/offline", "offline.html")]:
        app.add_api_route(route, _page(page), methods=["GET"], include_in_schema=False)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app


def _web_version() -> str:
    """Names, sizes and modification times of the web files: cheap, and changes with any edit."""
    h = hashlib.sha256()
    for f in sorted(WEB_DIR.rglob("*")):
        if f.is_file():
            st = f.stat()
            h.update(f"{f.relative_to(WEB_DIR)}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return h.hexdigest()[:16]


def _invalid(errors: list[dict]) -> JSONResponse:
    # Field and message only: the default 422 echoes the input back, keys included.
    fields = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in errors]
    return JSONResponse({"errors": fields}, status_code=422)


def _origin(url: str) -> str:
    parts = urlsplit(url)  # "null" (sandboxed/opaque origin) yields "://", never allowed
    return f"{parts.scheme}://{parts.netloc}"


def _page(name: str):
    return lambda: FileResponse(WEB_DIR / name)
