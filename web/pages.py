"""Her pages, the sound-effect manifest and /health."""
import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

from hearthside.config import APP_NAME, USER_LANGUAGES, language_label, ui_languages
from hearthside.paths import WEB_DIR
from voice.sfx import list_files as sfx_list_files
# voice.asr (and with it torch) is imported inside /health: her pages must be servable, and previewable, on a
# machine where the speech stack is not installed yet.


router = APIRouter()

_UI_ASSET_REF = re.compile(r'((?:src|href)=")(/ui/[^"?#]+)(")')


def _versioned_page(path: Path) -> HTMLResponse:
    """A page with every /ui/ asset URL stamped with its file's mtime (?v=…): the page is never cached, so the
    browser can never pair it with an old script."""
    def stamp(match):
        asset = WEB_DIR / match.group(2)[len("/ui/"):]
        try:
            version = format(asset.stat().st_mtime_ns, "x")
        except OSError:
            return match.group(0)
        return f"{match.group(1)}{match.group(2)}?v={version}{match.group(3)}"
    html = _UI_ASSET_REF.sub(stamp, path.read_text(encoding="utf-8"))
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


def _ui_page(name: str):
    path = WEB_DIR / name
    if path.is_file():
        return _versioned_page(path)
    return None


@router.get("/", response_class=HTMLResponse)
async def root():
    page = _ui_page("index.html")
    if page is None:
        return HTMLResponse("<h1>Hearthside</h1><p>web/static/index.html not found</p>")
    return page


@router.get("/use", response_class=HTMLResponse, include_in_schema=False)
async def ui_use():
    """Her page's old address: bookmarks and the URL the launcher prints still land on her."""
    return RedirectResponse(url="/", status_code=307)


@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
async def ui_settings():
    """Her settings, on a page of their own: the conversation page keeps the conversation."""
    page = _ui_page("settings.html")
    if page is None:
        return HTMLResponse("<h1>Hearthside</h1><p>web/static/settings.html not found</p>")
    return page


@router.get("/sfx_manifest")
async def sfx_manifest():
    """Fetched once at front-end startup to preload and decode every sound-effect file, avoiding stutter or gaps on the first playback."""
    return {"dir": "/static/sfx/", "files": sfx_list_files()}


@router.get("/api/languages")
async def languages():
    """The languages on offer: the interface ones (the dictionaries in web/static/i18n) and the ones she may speak.
    Every label is the native name from the dictionary's "_meta", so the menus read each language in its own words."""
    ui = list(ui_languages())
    return {"ui": ui,
            "ui_labels": {code: language_label(code) for code in ui},
            "speech": [{"code": code, "label": language_label(code)} for code in USER_LANGUAGES]}


@router.get("/health")
async def health():
    import torch           # only the speech stack has it: the gateway module stays importable without
    from voice.asr import ASR_COMPUTE_TYPE, ASR_LANGUAGE, ASR_MODEL, DEVICE
    return {
        "status": "ok",
        "app": APP_NAME,
        "model": ASR_MODEL,
        "compute_type": ASR_COMPUTE_TYPE,
        "language": ASR_LANGUAGE,
        "device": DEVICE,
        "cuda_available": torch.cuda.is_available(),
        "gpu_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
    }
