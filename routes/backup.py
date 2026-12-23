"""Export of everything the person made, and its restore (core/archive.py)."""

import asyncio
import logging
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import TypeAdapter
from starlette.background import BackgroundTask

from actions.reminders import Saved
from content.loader import Content
from conversation.chat import Chat, History
from conversation.muse import Journal
from core import archive
from core.archive import ArchiveError
from knowledge.memory import rebuild
from setup.update import backup

log = logging.getLogger(__name__)


def _instant(at: str) -> None:
    if datetime.fromisoformat(at).tzinfo is None:
        raise ValueError("no time zone")


def check(data_dir: Path) -> None:
    """The unpacked data files, read as the app will read them. Raises ArchiveError."""
    new = data_dir / archive.STAGE / "new"
    name = "history.json"
    try:
        for m in History.validate_json((new / name).read_bytes()):
            _instant(m.at)
        name = "muse.json"
        for e in TypeAdapter(Journal).validate_json((new / name).read_bytes()).entries:
            _instant(e.at)
        name = "reminders.json"
        saved = TypeAdapter(Saved).validate_json((new / name).read_bytes())
        # Nothing acts by itself after a restore: an old task waits for the person to resume it.
        for r in saved.reminders:
            r.paused = r.paused or r.kind == "task"
        saved.runs, saved.outbox = [], []
        (new / name).write_text(saved.model_dump_json(indent=2), encoding="utf-8")
        name = "memory.db"
        (new / name).rename(new / "given.db")
        rebuild(new / "given.db", new / name)
    except ValueError:  # ValidationError too; the message could quote the content: never kept
        raise ArchiveError("invalid", f"data/{name}") from None


def routes(chat: Chat, content: Content, data_dir: Path, scene_changed: Callable[[], None]) -> APIRouter:
    api = APIRouter()
    busy = asyncio.Lock()  # one export or restore at a time: they share .restore/ and clear each other's leftovers

    def refused(e: ArchiveError) -> JSONResponse:
        return JSONResponse({"code": e.code, "file": e.name}, status_code=422)

    def failed(code: str, e: Exception) -> JSONResponse:
        log.error("export or restore failed: %s", type(e).__name__, exc_info=e)
        return JSONResponse({"code": code}, status_code=500)

    @api.get("/api/backup")
    async def export():
        async with busy:
            folder = None
            try:
                folder = tempfile.TemporaryDirectory(dir=data_dir, prefix=archive.EXPORT, ignore_cleanup_errors=True)
                path = Path(folder.name)
                # On the event loop: the state in memory, all of one moment. The rest is slower and goes to a thread.
                made = {"history.json": History.dump_json(chat.history), "memory.db": path / "memory.db",
                        "reminders.json": chat.reminders.store.data.model_dump_json(indent=2).encode(),
                        "muse.json": chat.muse.journal.model_dump_json(indent=2).encode()}
                chat.memory.store.copy(path / "memory.db")
                await asyncio.to_thread(archive.write, path / "export.zip", made, data_dir, content.content_dir)
            except BaseException as e:
                if folder:
                    folder.cleanup()
                if isinstance(e, ArchiveError):
                    return refused(e)
                if isinstance(e, Exception):
                    return failed("failed", e)
                raise
        return FileResponse(path / "export.zip", media_type="application/zip", headers={"cache-control": "no-store"},
                            filename=f"hearthside-{datetime.now():%Y-%m-%d}.zip", background=BackgroundTask(folder.cleanup))

    @api.post("/api/backup")
    async def restore(request: Request):
        if busy.locked():
            return JSONResponse({"code": "busy"}, status_code=409)
        async with busy:
            roots = (data_dir, content.content_dir)
            try:
                archive.recover(*roots)
                stage = data_dir / archive.STAGE
                stage.mkdir(mode=0o700)
                size = 0
                with open(stage / "given.zip", "wb") as f:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > archive.MAX_TOTAL:
                            raise ArchiveError("too_large")
                        f.write(chunk)
                await asyncio.to_thread(archive.unpack, stage / "given.zip", *roots)
                await asyncio.to_thread(check, data_dir)
                saved = []

                def change():
                    # shortcut: on the event loop, so nothing writes meanwhile; the app does not answer for these
                    # seconds. Move the copy to a thread if user-content gets to many GB.
                    saved.append(backup({"data": data_dir, "user-content": content.content_dir}, data_dir.parent / "backups"))
                    archive.swap(*roots)
                await chat.replace(change)
            except ArchiveError as e:
                return refused(e)
            except Exception as e:  # nothing changed, unless putting the old files back failed too: the next start does it
                return failed("unfinished" if (data_dir / archive.STAGE / "plan.json").exists() else "failed", e)
            finally:
                if not (data_dir / archive.STAGE / "plan.json").exists():
                    archive.recover(*roots)
            content.reload()
        scene_changed()
        chat.memory.kick()
        return {"restored": True, "backup": f"backups/{saved[0].name}"}

    return api
