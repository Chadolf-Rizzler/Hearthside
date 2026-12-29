"""Content: diagnostics, reload, translations, the scene's background, avatars, personas, emotions, packs."""

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import Field, StringConstraints, ValidationError

from content.avatar import describe, import_avatar, remove_avatar, save_mapping
from core.atomic import atomic_write
from content.loader import USER_CATEGORIES, Content
from content.schemas import IMAGE_SUFFIXES, EmotionSet, Gender, Strict, TagId
from content.packs import MAX_ENTRY, MAX_PACK, PackError, export_pack, import_pack
from core.settings import SettingsStore

from routes import invalid


class MappingIn(Strict):
    expressions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)
    motions: dict[str, Annotated[str, StringConstraints(max_length=200)]] = Field({}, max_length=500)


class PersonaIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\r\n]*$")]
    gender: Gender = ""
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]


class EmotionRow(Strict):
    id: TagId
    description: str = Field("", max_length=300)
    expression: str = Field("", max_length=100)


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

    @api.post("/api/content/reload")
    async def reload():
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

    @api.put("/api/avatars/{avatar_id}/mapping")
    async def avatar_mapping(avatar_id: str, m: MappingIn):
        try:
            if not save_mapping(content, avatar_id, m.expressions, m.motions):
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

    # --- emotions: the set's id, description and expression word; face, sounds and registers are kept ---
    @api.get("/api/emotions")
    def emotions():
        return [{"id": e.id, "description": e.description, "expression": e.expression or ""}
                for e in content.get("emotions", "default").emotions]

    @api.put("/api/emotions")
    async def emotions_save(body: EmotionsIn):
        if len({r.id for r in body.emotions}) != len(body.emotions):
            return invalid([{"loc": ("emotions",), "msg": "each emotion id once", "type": "value_error"}])
        path = content.content_dir / "emotions" / "default.json"
        source = path if path.is_file() else content.defaults_dir / "emotions" / "default.json"
        data = json.loads(source.read_text(encoding="utf-8"))
        old = {e["id"]: e for e in data.get("emotions", [])}
        # Written even when empty (null): a cleared expression must not come back from the built-in set.
        data["emotions"] = [{**old.get(r.id, {}), "id": r.id, "description": r.description, "expression": r.expression or None}
                            for r in body.emotions]
        try:
            EmotionSet.model_validate(data)
        except ValidationError as e:
            return invalid(e.errors())
        try:
            atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
        except OSError:
            return JSONResponse({"error": "cannot save the emotions"}, status_code=500)
        content.reload()
        scene_changed()  # the avatar's expressions follow the emotions
        return emotions()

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
