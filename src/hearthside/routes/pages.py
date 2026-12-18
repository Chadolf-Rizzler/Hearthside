"""Pages, the web app manifest and the service worker."""

import hashlib
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from ..content.loader import Content
from ..settings import SettingsStore


WEB_DIR = Path(__file__).parent.parent / "web"


def routes(content: Content, settings: SettingsStore) -> APIRouter:
    api = APIRouter()

    @api.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        ui = content.get("languages", settings.value.ui_language or "en").ui
        style = content.get("styles", settings.value.style)
        colour = lambda k, d: style.colors.get(k, d) if style.colors.get(k, d).startswith("#") else d  # noqa: E731
        icons = [{"src": f"/static/icons/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any maskable"}
                 for n in (192, 512)]
        return JSONResponse({
            "name": ui.get("app.title", "Hearthside"), "short_name": ui.get("app.title", "Hearthside"),
            "start_url": "/", "scope": "/", "display": "standalone", "icons": icons,
            "background_color": colour("background", "#1e1b18"), "theme_color": colour("background", "#1e1b18"),
        }, media_type="application/manifest+json")

    @api.get("/sw.js", include_in_schema=False)
    def service_worker():
        """At the root, to control every page. Carries a fingerprint of the web files: any change makes
        the browser install a new worker, which waits until the person accepts the update."""
        return Response((WEB_DIR / "js" / "sw.js").read_text(encoding="utf-8").replace("__VERSION__", _web_version()),
                        media_type="text/javascript", headers={"cache-control": "no-cache"})

    @api.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/welcome") if settings.first_launch else FileResponse(WEB_DIR / "pages" / "index.html")

    for route, page in [("/welcome", "welcome.html"), ("/settings", "settings.html"), ("/errors", "errors.html"),
                        ("/offline", "offline.html")]:
        api.add_api_route(route, _page(page), methods=["GET"], include_in_schema=False)

    return api


def _web_version() -> str:
    """Names, sizes and modification times of the web files: cheap, and changes with any edit."""
    h = hashlib.sha256()
    for f in sorted(WEB_DIR.rglob("*")):
        if f.is_file():
            st = f.stat()
            h.update(f"{f.relative_to(WEB_DIR)}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return h.hexdigest()[:16]


def _page(name: str):
    return lambda: FileResponse(WEB_DIR / "pages" / name)
