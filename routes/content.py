"""Content: diagnostics, translations, the scene's background, avatars, personas, emotions, packs."""

import asyncio
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import Field, StringConstraints, ValidationError

from content.avatar import (MAX_ANIMATION, add_animation, describe, import_avatar, remove_animation, remove_avatar,
                            save_mapping)
from core.atomic import atomic_write
from content.loader import USER_CATEGORIES, Content
from content.emotions import MAX_SOUND, remove_sound, save_emotions, save_sound, sound_path
from content.schemas import IMAGE_SUFFIXES, Gender, Strict, TagId
from conversation.expression import RESERVED
from content.packs import MAX_ENTRY, MAX_PACK, PackError, export_pack, import_pack
from core.settings import SettingsStore

from routes import invalid


class MappingIn(Strict):
    expressions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)
    motions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)
    idle: str | None = Field(None, max_length=200)


class PersonaIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\r\n]*$")]
    gender: Gender = ""
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]


class EmotionRow(Strict):
    id: Annotated[TagId, Field(max_length=40)]
    description: str = Field("", max_length=300)
    like: TagId | None = None  # for one the person made: the built-in emotion it looks like


class EmotionsIn(Strict):
    emotions: list[EmotionRow] = Field(min_length=1, max_length=100)


PERSONA_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def routes(content: Content, settings: SettingsStore, data_dir: Path,
           scene_changed: Callable[[], None]) -> APIRouter:
    api = APIRouter()

    @api.get("/health")
    def health():
        levels = [i.level for i in content.issues]
        return {"status": "ok", "app": "hearthside",
                "content": {"errors": levels.count("error"), "warnings": levels.count("warning")}}

    @api.get("/api/content/issues")
    def issues():
        return content.issue_list()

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
        return describe(content, settings.value.avatar)

    @api.get("/api/avatars/{avatar_id}")
    def avatar_info(avatar_id: str):
        """Any avatar, active or not: the import preview and the mapping editor use it."""
        return describe(content, avatar_id)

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
    async def avatar_remove(avatar_id: str):
        try:
            removed = remove_avatar(content, avatar_id)
            if removed and settings.value.avatar == avatar_id:
                settings.update({"avatar": "default"})
        except OSError:
            return JSONResponse({"error": "cannot remove the avatar's files"}, status_code=500)
        scene_changed()
        return {"removed": removed}

    @api.post("/api/avatars/{avatar_id}/animations")
    async def animation_add(avatar_id: str, request: Request, name: str = Query(max_length=200)):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_ANIMATION:
                return JSONResponse({"error": "too large"}, status_code=413)
        try:
            added = await asyncio.to_thread(add_animation, content, avatar_id, name, bytes(body))
        except OSError:
            return JSONResponse({"error": "cannot save the animation"}, status_code=500)
        if not added:
            return JSONResponse({"error": "not a VRM animation for a VRM avatar"}, status_code=422)
        scene_changed()
        return {"name": added}

    @api.delete("/api/avatars/{avatar_id}/animations")
    async def animation_remove(avatar_id: str, name: str = Query(max_length=300)):
        try:
            removed = remove_animation(content, avatar_id, name)
        except OSError:
            return JSONResponse({"error": "cannot remove the animation"}, status_code=500)
        scene_changed()
        return {"removed": removed}

    @api.put("/api/avatars/{avatar_id}/mapping")
    async def avatar_mapping(avatar_id: str, m: MappingIn):
        try:
            if not save_mapping(content, avatar_id, m.expressions, m.motions, m.idle):
                return JSONResponse({"error": "not a valid user avatar"}, status_code=404)
        except ValidationError as e:
            return invalid(e.errors())
        except OSError:
            return JSONResponse({"error": "cannot save the avatar"}, status_code=500)
        scene_changed()
        return describe(content, avatar_id)

    # --- personas: user-content/personalities/<id>.md, front matter then the text ---
    personas = content.content_dir / "personalities"

    def persona_list():
        return [{"id": i, "name": p.name, "gender": p.gender, "text": p.text}
                for i in content.ids("personalities") if (p := content.get("personalities", i))]

    def write_persona(pid: str, p: PersonaIn):
        head = f"name: {p.name}\n" + (f"gender: {p.gender}\n" if p.gender else "")
        atomic_write(personas / f"{pid}.md", f"---\n{head}---\n{p.text}\n")
        content.reload()

    @api.get("/api/personalities")
    def personalities():
        return persona_list()

    @api.post("/api/personalities")
    def persona_add(p: PersonaIn):
        base = re.sub(r"[^a-z0-9]+", "-", p.name.lower()).strip("-")[:30] or "persona"
        pid = next(c for c in (base, *(f"{base}-{n}" for n in range(2, 1000))) if c not in content.ids("personalities"))
        try:
            write_persona(pid, p)
        except OSError:
            return JSONResponse({"error": "cannot save the persona"}, status_code=500)
        return {"id": pid, "personalities": persona_list()}

    @api.put("/api/personalities/{pid}")
    def persona_save(pid: str, p: PersonaIn):
        if not PERSONA_ID.match(pid) or pid not in content.ids("personalities"):
            return JSONResponse({"error": "unknown persona"}, status_code=404)
        try:
            write_persona(pid, p)
        except OSError:
            return JSONResponse({"error": "cannot save the persona"}, status_code=500)
        return persona_list()

    @api.delete("/api/personalities/{pid}")
    async def persona_remove(pid: str):
        # The built-in one stays: every other persona falls back to it.
        if pid == "default" or not PERSONA_ID.match(pid) or not (personas / f"{pid}.md").is_file():
            return JSONResponse({"error": "cannot remove this persona"}, status_code=400)
        try:
            (personas / f"{pid}.md").unlink()
            if settings.value.personality == pid:
                settings.update({"personality": "default"})
        except OSError:
            return JSONResponse({"error": "cannot remove the persona"}, status_code=500)
        content.reload()
        return persona_list()

    # --- emotions and sound effects: user-content/emotions/default.json and its folder ---

    @api.get("/api/emotions")
    def emotion_set():
        current = content.get("emotions")
        return {"emotions": [{"id": e.id, "description": e.description, "like": e.like} for e in current.emotions],
                "looks": [e.id for e in content.defaults["emotions"]["default"].emotions],
                "sounds": {name: bool(sound_path(content, name)) for name in current.sounds}}

    @api.put("/api/emotions")
    async def emotions_save(body: EmotionsIn):
        ids, looks = [r.id for r in body.emotions], [e.id for e in content.defaults["emotions"]["default"].emotions]
        for i, r in enumerate(body.emotions):
            if ids.index(r.id) != i or r.id in RESERVED:
                return invalid([{"loc": ("emotions", i, "id"), "msg": "used twice, or by the app", "type": "value_error"}])
            if r.like and r.like not in looks:
                return invalid([{"loc": ("emotions", i, "like"), "msg": "not a built-in emotion", "type": "value_error"}])
        try:
            save_emotions(content, [r.model_dump() for r in body.emotions])
        except OSError:
            return JSONResponse({"error": "cannot save the emotions"}, status_code=500)
        scene_changed()  # the avatar's expressions follow the emotions
        return emotion_set()

    @api.get("/api/sounds/{name}")
    def sound(name: str):
        path = sound_path(content, name)
        return FileResponse(path, headers={"cache-control": "no-cache"}) if path else Response(status_code=404)

    @api.put("/api/sounds/{name}")
    async def sound_put(name: str, request: Request, file: str = Query(max_length=200)):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_SOUND:
                return JSONResponse({"error": "too large"}, status_code=413)
        try:
            saved = save_sound(content, name, file, bytes(body))
        except OSError:
            return JSONResponse({"error": "cannot save the sound"}, status_code=500)
        return emotion_set() if saved else JSONResponse({"error": "not a sound"}, status_code=422)

    @api.delete("/api/sounds/{name}")
    async def sound_remove(name: str):
        try:
            removed = remove_sound(content, name)
        except OSError:
            return JSONResponse({"error": "cannot remove the sound"}, status_code=500)
        return emotion_set() if removed else JSONResponse({"error": "unknown sound"}, status_code=404)

    @api.get("/api/packs/items")
    def pack_items():
        # Languages ship with the app (setup/defaults), never in user-content: a pack cannot carry them.
        return [{"item": f"{c}/{i}", "name": getattr(item, "name", i)}
                for c in USER_CATEGORIES for i, item in content.items.get(c, {}).items()]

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
