"""The gateway's ASGI app: CORS, her pages' mounts, and no-cache revalidation for scripts."""



from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from web import origins
from hearthside.paths import ROOT, SFX_DIR, WEB_DIR


# Her identity (contract §3.12): reported by /health and required from the
# brain's /api/status, so this speech layer never proxies the brain's own status.
from hearthside.config import APP_NAME

app = FastAPI(
    title=f"{APP_NAME} Chat and Speech",
    description="Hearthside's speech gateway: speech recognition (faster-whisper), her web pages, and the link to her "
                "brain and her voice",
    version="1.0.0",
)

# Her own pages only (settings.json's chat_port and brain_port on localhost and 127.0.0.1).
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(origins.allowed_origins(ROOT)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def _refuse_other_pages(request: Request, call_next):
    """Every write must come from her own page, and every Host must be one of her names (DNS rebinding)."""
    reason = origins.refusal(request.method, request.url.path, origin=request.headers.get("origin"),
                             host=request.headers.get("host"), scheme=request.url.scheme, root=ROOT)
    if reason:
        return JSONResponse(status_code=403, content={"detail": reason})
    return await call_next(request)

# /static/sfx is the folder the person drops their own sound files into (data/sfx); /static and /ui both serve
# web/static, so every URL her pages already use keeps working.
SFX_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static/sfx", StaticFiles(directory=str(SFX_DIR)), name="sfx")
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
app.mount("/ui", StaticFiles(directory=str(WEB_DIR)), name="ui")

@app.middleware("http")
async def _revalidate_page_assets(request: Request, call_next):
    """The pages' scripts and styles must always be revalidated: without a Cache-Control header browsers apply
    heuristic caching and keep serving yesterday's web/static/*.js after an update (a reload is cheap, everything is local)."""
    response = await call_next(request)
    if request.url.path.startswith(("/ui/", "/static/")) and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-cache"
    if request.url.path.startswith("/api/avatar/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "private, no-cache"
    return response
