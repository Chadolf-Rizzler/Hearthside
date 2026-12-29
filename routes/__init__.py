"""Local web server: pages, chat, settings, health, content diagnostics, cross-site protection."""

import asyncio
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from content.loader import Content, watch
from conversation.chat import Chat
from core import archive
from core.access import COOKIE, access_code, same
from core.settings import SettingsStore

# The system's table may lack these (Windows, minimal Linux): WebAssembly only compiles streamed as application/wasm.
for _type, _suffix in [("application/wasm", ".wasm"), ("text/javascript", ".mjs"), ("application/octet-stream", ".onnx")]:
    mimetypes.add_type(_type, _suffix)

LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# Without the access code: the page that asks for it and what it shows, and what holds nothing of the person's.
OPEN = {"/unlock", "/api/unlock", "/health", "/offline", "/sw.js", "/manifest.webmanifest"}
OPEN_UNDER = ("/static/", "/api/i18n/")
# What runs programs or holds secrets: changed from this machine only, never through the phone's proxy.
LOCAL_ONLY = ("/api/tools", "/api/hermes", "/api/telegram")  # the answers to the agent and to tool calls stay open to the phone
LOCAL_ONLY_UNDER = ("/api/tools/", "/api/home/")
LOCAL_READS = ("/api/home", "/api/home/")  # not even read from the phone: the devices of the house


def create_app(
    content: Content, port: int, data_dir: Path, http: httpx.AsyncClient | None = None,
    watch_interval: float = 1.0,
) -> FastAPI:
    if archive.recover(Path(data_dir), content.content_dir):  # a restore cut short: before anything reads the files
        content.reload()
    settings = SettingsStore(Path(data_dir) / "settings.json")
    # settings.remote: host names of a private-network proxy that serves this app over HTTPS (e.g. `tailscale serve`),
    # as "name" or "name:port"; read here, at start. The server still listens on loopback only; the proxy connects there.
    remote = settings.value.remote
    # Fixed allowlist, not "Origin equals Host": a DNS-rebinding page controls both.
    allowed_origins = {f"http://{h}:{port}" for h in LOCAL_HOSTS} | {f"https://{r}" for r in remote}
    allowed_hosts = [*LOCAL_HOSTS, *(r.rsplit(":", 1)[0] if r.count(":") == 1 else r for r in remote)]
    code = access_code(Path(data_dir))
    http = http or httpx.AsyncClient()
    chat = Chat(content, settings, http, Path(data_dir))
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
        chat.vision.close()
        await chat.stop()
        await chat.memory.close()
        await http.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.chat = chat

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        path = request.scope["path"]  # what the router uses; request.url is built from the Host header, which can lie
        # The event stream too: subscribing re-sends unconfirmed reminders to every open page.
        if request.method in UNSAFE_METHODS or path == "/api/events":
            source = request.headers.get("origin") or request.headers.get("referer")
            cross_site = request.headers.get("sec-fetch-site") == "cross-site"
            if cross_site or (source and _origin(source) not in allowed_origins):
                return JSONResponse({"error": "cross-origin request refused"}, status_code=403)
        local_only = path in LOCAL_READS or (
            request.method in UNSAFE_METHODS and (path in LOCAL_ONLY or path.startswith(LOCAL_ONLY_UNDER)))
        if local_only and request.url.hostname not in ("127.0.0.1", "localhost", "::1"):
            return JSONResponse({"error": "local only"}, status_code=403)
        if path not in OPEN and not path.startswith(OPEN_UNDER) and not same(request.cookies.get(COOKIE, ""), code):
            if path.startswith("/api/"):
                return JSONResponse({"error": "locked"}, status_code=401)
            return RedirectResponse("/unlock", status_code=303)
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        return invalid(exc.errors())

    # Added last so it runs first: rejects rebinding hosts on every request, reads included.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    # Imported here: each route module imports invalid() from this package.
    from routes import backup as backup_routes, channels as channels_routes, chat as chat_routes, content as content_routes, \
        documents as documents_routes, pages, reminders as reminders_routes, settings as settings_routes, \
        tools as tools_routes, vision as vision_routes, voice as voice_routes

    app.include_router(content_routes.routes(content, settings, Path(data_dir), scene_changed))
    app.include_router(backup_routes.routes(chat, content, Path(data_dir), scene_changed))
    app.include_router(chat_routes.routes(chat, content))
    app.include_router(voice_routes.routes(chat, content, settings, http))
    app.include_router(vision_routes.routes(chat, settings))
    app.include_router(reminders_routes.routes(chat))
    app.include_router(documents_routes.routes(chat, settings))
    app.include_router(tools_routes.routes(chat, settings))
    app.include_router(channels_routes.routes(chat, settings))
    app.include_router(settings_routes.routes(chat, content, settings, http, scene_changed))
    app.include_router(pages.routes(content, settings, code))
    app.mount("/static", StaticFiles(directory=pages.WEB_DIR), name="static")
    return app


def invalid(errors: list[dict]) -> JSONResponse:
    # Field, kind and limits only: the default 422 echoes the input back, keys included. The page words them.
    fields = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"], "type": e.get("type", ""),
               "ctx": {k: v for k, v in e.get("ctx", {}).items() if isinstance(v, (int, float))}} for e in errors]
    return JSONResponse({"errors": fields}, status_code=422)


def _origin(url: str) -> str:
    parts = urlsplit(url)  # "null" (sandboxed/opaque origin) yields "://", never allowed
    return f"{parts.scheme}://{parts.netloc}"
