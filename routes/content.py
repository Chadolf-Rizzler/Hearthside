"""Content: diagnostics, reload, translations, the scene's background, avatars, the Live2D runtime, packs."""

import asyncio
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import Field, StringConstraints, ValidationError

from content.avatar import describe, import_avatar, remove_avatar, save_mapping
from core.atomic import atomic_write
from content.loader import Content
from content.schemas import IMAGE_SUFFIXES, Strict
from content.packs import MAX_ENTRY, MAX_PACK, PackError, export_pack, import_pack
from core.settings import SettingsStore

from routes import invalid

MAX_CORE = 4 * 1024 * 1024  # Live2D Cubism Core is about 200 KB


class MappingIn(Strict):
    expressions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)
    motions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)


def routes(content: Content, settings: SettingsStore, core: Path, data_dir: Path,
           scene_changed: Callable[[], None]) -> APIRouter:
    api = APIRouter()

    @api.get("/health")
    def health():
        levels = [i.level for i in content.issues]
        return {"status": "ok", "content": {"errors": levels.count("error"), "warnings": levels.count("warning")}}

    @api.get("/api/content/issues")
    def issues():
        return content.issue_list()

    @api.post("/api/content/reload")
    def reload():
        content.reload()
        scene_changed()
        return {"issues": len(content.issues)}

    @api.get("/api/i18n/{lang}")
    def i18n(lang: str):
        return content.get("languages", lang).ui

    # --- the scene's background: one picture in data/, dropped on the scene ---

    def _background() -> Path | None:
        return next((f for f in sorted(data_dir.glob("background.*")) if f.suffix.lower() in IMAGE_SUFFIXES), None)

    @api.get("/api/background")
    def background():
        """The picture behind the avatar; 204 when there is none (the page then keeps its own)."""
        path = _background()
        return FileResponse(path, headers={"cache-control": "no-cache"}) if path else Response(status_code=204)

    @api.put("/api/background")
    async def background_put(request: Request, name: str = Query(max_length=200)):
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
        old = _background()
        try:
            atomic_write(data_dir / f"background{suffix}", bytes(body))
            if old and old.suffix.lower() != suffix:
                old.unlink()
        except OSError:
            return JSONResponse({"error": "cannot save the background"}, status_code=500)
        return {"background": True}

    @api.delete("/api/background")
    def background_delete():
        try:
            while path := _background():
                path.unlink()
        except OSError:
            return JSONResponse({"error": "cannot remove the background"}, status_code=500)
        return {"background": False}

    # --- avatars ---

    @api.get("/api/avatar")
    def active_avatar():
        return describe(content, settings.value.avatar, core.is_file())

    @api.get("/api/avatars/{avatar_id}")
    def avatar_info(avatar_id: str):
        """Any avatar, active or not: the import preview and the mapping editor use it."""
        return describe(content, avatar_id, core.is_file())

    @api.get("/api/avatars/{avatar_id}/files/{rel:path}")
    def avatar_file(avatar_id: str, rel: str):
        path = avatar_id in content.items.get("avatars", {}) and content.asset("avatars", avatar_id, rel)
        return FileResponse(path, headers={"cache-control": "no-cache"}) if path else Response(status_code=404)

    @api.post("/api/avatars/import")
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

    @api.delete("/api/avatars/{avatar_id}")
    def avatar_remove(avatar_id: str):
        try:
            removed = remove_avatar(content, avatar_id)
        except OSError:
            return JSONResponse({"error": "cannot remove the avatar's files"}, status_code=500)
        scene_changed()
        return {"removed": removed}

    @api.put("/api/avatars/{avatar_id}/mapping")
    def avatar_mapping(avatar_id: str, m: MappingIn):
        try:
            if not save_mapping(content, avatar_id, m.expressions, m.motions):
                return JSONResponse({"error": "not a valid user avatar"}, status_code=404)
        except ValidationError as e:
            return invalid(e.errors())
        except OSError:
            return JSONResponse({"error": "cannot save the avatar"}, status_code=500)
        scene_changed()
        return describe(content, avatar_id, core.is_file())

    @api.get("/api/live2d/core")
    def live2d_core():
        """Live2D Cubism Core is not ours to ship: the user drops their own copy, kept in data/vendor/."""
        return FileResponse(core, media_type="text/javascript") if core.is_file() else Response(status_code=404)

    @api.put("/api/live2d/core")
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

    @api.get("/api/packs/items")
    def pack_items():
        return [{"item": f"{c}/{i}", "name": getattr(item, "name", i)}
                for c, by_id in content.items.items() for i, item in by_id.items()]

    @api.get("/api/packs/export")
    def pack_export(name: str = "pack", item: Annotated[list[str] | None, Query()] = None):
        try:
            data = export_pack(content, name, item)
        except PackError as e:
            return JSONResponse(e.payload, status_code=e.status)
        filename = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:60] or "pack"
        return Response(data, media_type="application/zip",
                        headers={"content-disposition": f'attachment; filename="{filename}.zip"'})

    @api.post("/api/packs/import")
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

    return api
