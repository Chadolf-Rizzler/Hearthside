"""Local web server: pages, health, content diagnostics, cross-site protection."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .content import Content, watch

WEB_DIR = Path(__file__).parent / "web"
LOCAL_HOSTS = ["127.0.0.1", "localhost"]
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def create_app(content: Content, port: int, watch_interval: float = 1.0) -> FastAPI:
    # Fixed allowlist, not "Origin equals Host": a DNS-rebinding page controls both.
    allowed_origins = {f"http://{h}:{port}" for h in LOCAL_HOSTS}

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(watch(content, watch_interval))
        yield
        task.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        if request.method in UNSAFE_METHODS:
            source = request.headers.get("origin") or request.headers.get("referer")
            cross_site = request.headers.get("sec-fetch-site") == "cross-site"
            if cross_site or (source and _origin(source) not in allowed_origins):
                return JSONResponse({"error": "cross-origin request refused"}, status_code=403)
        return await call_next(request)

    # Added last so it runs first: rejects rebinding hosts on every request, reads included.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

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
        return {"issues": len(content.issues)}

    @app.get("/api/i18n/{lang}")
    def i18n(lang: str):
        return content.get("languages", lang).ui

    for route, page in [("/", "index.html"), ("/settings", "settings.html"), ("/errors", "errors.html")]:
        app.add_api_route(route, _page(page), methods=["GET"], include_in_schema=False)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app


def _origin(url: str) -> str:
    parts = urlsplit(url)  # "null" (sandboxed/opaque origin) yields "://", never allowed
    return f"{parts.scheme}://{parts.netloc}"


def _page(name: str):
    return lambda: FileResponse(WEB_DIR / name)
