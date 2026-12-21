"""Reference document collections."""

import secrets
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints

from conversation.chat import Chat
from content.schemas import Strict
from core.settings import Collection, SettingsStore

from routes import invalid

class CollectionIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    folders: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]] = \
        Field(min_length=1, max_length=50)
    exclude: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = \
        Field([], max_length=50)
    enabled: bool = True


def routes(chat: Chat, settings: SettingsStore) -> APIRouter:
    api = APIRouter()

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
        return invalid(bad) if bad else Collection(id=cid, name=c.name, folders=folders, exclude=c.exclude,
                                                          enabled=c.enabled)

    @api.get("/api/documents")
    async def documents_status():  # async: the index is used from the event loop only
        return documents.status()

    @api.post("/api/documents")
    async def collection_add(c: CollectionIn):
        new = _collection(secrets.token_hex(4), c)
        if isinstance(new, JSONResponse):
            return new
        return _save_collections([*settings.value.collections, new])

    @api.put("/api/documents/{cid}")
    async def collection_edit(cid: str, c: CollectionIn):
        if cid not in {x.id for x in settings.value.collections}:
            return JSONResponse({"error": "no such collection"}, status_code=404)
        new = _collection(cid, c)
        if isinstance(new, JSONResponse):
            return new
        return _save_collections([new if x.id == cid else x for x in settings.value.collections])

    @api.delete("/api/documents/{cid}")
    async def collection_remove(cid: str):
        """Forgets the collection and its index. The files themselves are never touched."""
        result = _save_collections([x for x in settings.value.collections if x.id != cid])
        if not isinstance(result, JSONResponse):
            documents.store.remove(cid)
        return result

    @api.post("/api/documents/scan")
    async def documents_scan():
        documents.wake()
        return {"scanning": True}

    return api
