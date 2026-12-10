"""The knowledge base at runtime: one folder, one background indexer, one swappable search snapshot.

Indexing never runs on a turn's thread: `request_sync()` wakes the worker, which re-reads the inbox, rewrites
the index and swaps the new snapshot in. A retrieval always reads the last complete snapshot, so a turn in
flight keeps answering from a consistent index while a re-index runs beside it.
"""


from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config as kb_config
from . import extract
from .retrieve import Searcher, render_block
from .store import KnowledgeStore, VectorTable


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KnowledgeService:
    """Her documents: the index, the incremental sync and the retrieval a turn asks for."""

    def __init__(self, root, embed_fn=None, settings_reader=None, clock=None):
        self.root = Path(root).resolve()
        self.embed_fn = embed_fn
        self._settings_reader = settings_reader or (lambda: kb_config.current(self.root))
        self.clock = clock or time.time
        self.lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self.indexing = False
        self.last_error = None
        self.last_embed_error = None
        self.last_summary = None
        self.last_run_at = None
        self.state = {"documents": [], "chunks": []}
        self.vectors = None
        self.searcher = Searcher([])
        self._searchers = {}      # disabled-collections set → filtered searcher, built on demand
        self._store = None
        self._key = None
        self._reload()

    # ── config and the folder
    def settings(self) -> dict:
        try:
            return self._settings_reader()
        except Exception:
            return dict(kb_config.DEFAULTS)

    def enabled(self) -> bool:
        return bool(self.settings().get("enabled"))

    def roots(self) -> list:
        """The folders she reads in place, plus her own upload inbox."""
        return kb_config.root_paths(self.root, self.settings())

    def index_dir(self) -> Path:
        return kb_config.index_dir(self.root, self.settings())

    def _store_key(self, settings=None):
        roots = kb_config.root_paths(self.root, settings) if settings is not None else self.roots()
        return (tuple(str(root) for root in roots), str(kb_config.index_dir(self.root, settings)))

    def _reload(self):
        """Point at the configured folders (a change there is a different store) and load its index."""
        settings = self.settings()
        key = self._store_key(settings)
        with self.lock:
            if self._store is None or self._key != key:
                self._store = KnowledgeStore(list(key[0]), Path(key[1]), settings)
                self._key = key
            self._store.settings = settings
            state, vectors = self._store.read()
            self._install(state, vectors)

    def _install(self, state, vectors):
        with self.lock:
            self.state = {"documents": list(state.get("documents") or []),
                          "chunks": list(state.get("chunks") or []),
                          "indexed_at": state.get("indexed_at")}
            self.vectors = vectors
            self.searcher = Searcher(self.state["chunks"], vectors)
            self._searchers = {}

    def _searcher(self, settings) -> Searcher:
        """The snapshot retrieval must use now: the whole index, or one without the collections switched off."""
        disabled = kb_config.disabled_collections(settings)
        with self.lock:
            if not disabled:
                return self.searcher
            cached = self._searchers.get(disabled)
            if cached is None:
                cached = Searcher(self.state["chunks"], self.vectors, disabled=disabled)
                self._searchers = {disabled: cached}
            return cached

    # ── the indexer
    def request_sync(self) -> None:
        """Ask the worker to index now; the caller never waits for it."""
        self._wake.set()

    def sync_now(self) -> dict:
        """Index the inbox synchronously (the worker, Reindex now, and tests use this). Returns the summary."""
        with self.lock:
            if self.indexing:
                return {"busy": True}
            self.indexing = True
        try:
            settings = self.settings()
            key = self._store_key(settings)
            with self.lock:
                if self._store is None or self._key != key:
                    self._store = KnowledgeStore(list(key[0]), Path(key[1]), settings)
                    self._key = key
                self._store.settings = settings
                store = self._store
            store.ensure()
            state, vectors = store.read()
            state, table, summary = store.sync(state, vectors, self.embed_fn, settings)
            store.write(state, table)
            self._install(state, table)
            with self.lock:
                self.last_error = None
                self.last_summary = summary
                self.last_run_at = _now()
            return summary
        except Exception as error:
            with self.lock:
                self.last_error = f"{type(error).__name__}: {error}"
            return {"error": self.last_error}
        finally:
            with self.lock:
                self.indexing = False

    def start(self) -> bool:
        """Start the background indexer once (idempotent)."""
        with self.lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="knowledge-index")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            settings = self.settings()
            wait = 60.0
            if settings.get("enabled"):
                self.sync_now()
                minutes = float(settings.get("scan_minutes") or 0)
                wait = max(30.0, minutes * 60.0) if minutes else 300.0
            self._wake.wait(wait)
            self._wake.clear()

    # ── retrieval
    def gate(self, query) -> bool:
        """Cheap relevance gate before any embedding: does the enabled corpus even know one of its words?"""
        searcher = self._searcher(self.settings())
        return bool(searcher) and searcher.gate(query)

    def search(self, query, vector=None, top_k=None, min_score=None, budget_chars=None,
               surface_budget_chars=None):
        """{deep, surface, hits, scores} or None: two renderings of one retrieval at the two prompt budgets."""
        settings = self.settings()
        searcher = self._searcher(settings)
        if not len(searcher) or not searcher.gate(query):
            return None
        hits = searcher.search(query, vector,
                               top_k=settings["top_k"] if top_k is None else top_k,
                               min_score=settings["min_score"] if min_score is None else min_score)
        if not hits:
            return None
        deep = render_block(hits, settings["budget_chars"] if budget_chars is None else budget_chars)
        surface = render_block(hits, settings["surface_budget_chars"] if surface_budget_chars is None
                               else surface_budget_chars)
        return {"deep": deep, "surface": surface, "hits": hits,
                "scores": {"top_score": hits[0]["score"], "min_score": settings["min_score"],
                           "semantic": vector is not None}}

    def note_embed_error(self, error) -> None:
        with self.lock:
            self.last_embed_error = f"{type(error).__name__}: {str(error)[:200]}"

    # ── documents and their files
    def documents(self):
        with self.lock:
            documents = list(self.state["documents"])
            store = self._store
        return sorted(({"id": row.get("id"), "name": row.get("name"), "path": row.get("path"),
                        "collection": _collection_of(row),
                        "removable": bool(store and store.is_inbox_path(row.get("path"))),
                        "kind": row.get("kind"), "size": row.get("size"), "chunks": row.get("chunks"),
                        "indexed_at": row.get("indexed_at"), "warnings": row.get("warnings") or []}
                       for row in documents), key=lambda row: str(row.get("path") or ""))

    def add_upload(self, name, data: bytes, collection=None) -> str:
        """Write an uploaded file into the inbox (in its collection); the caller asks for a re-index afterwards."""
        settings = self.settings()
        if len(data) > int(settings["max_document_bytes"]):
            raise extract.ParseError(f"the file is larger than the {settings['max_document_bytes']} byte limit")
        with self.lock:
            if self._store is None:
                self._reload()
            store = self._store
        return store.add_upload(name, data, collection)

    def delete(self, document_id) -> str:
        """Drop one document's chunks now, without waiting for the next scan.

        "unknown" when it is not indexed, "external" when it lives in one of her own folders: Hearthside never
deletes a file it did not write. "deleted" only for an upload.
        """
        with self.lock:
            if self._store is None:
                return "unknown"
            store = self._store
        row = store.document(document_id)
        if row is None:
            return "unknown"
        if not store.is_inbox_path(row.get("path")):
            return "external"
        store.delete_file(row.get("path"))
        with self.lock:
            state = store.delete_document(self.state, document_id)
            old_vectors = self.vectors
        table = _subset(old_vectors, [chunk["id"] for chunk in state["chunks"]])
        store.write(state, table)
        self._install(state, table)
        return "deleted"

    # ── the page's view
    def status(self) -> dict:
        settings = self.settings()
        disabled = kb_config.disabled_collections(settings)
        with self.lock:
            documents, chunks = len(self.state["documents"]), len(self.state["chunks"])
            indexed_at = self.state.get("indexed_at")
            indexing = self.indexing
            last_error = self.last_error
            last_summary = dict(self.last_summary) if self.last_summary else None
            embed_error = self.last_embed_error
            rows = list(self.state["documents"])
        failed = [row for row in rows if row.get("warnings")]
        counts = {}
        for row in rows:
            name = _collection_of(row)
            counts[name] = counts.get(name, 0) + 1
        for name in disabled:
            counts.setdefault(name, 0)
        collections = [{"name": name, "enabled": name not in disabled, "documents": counts[name]}
                       for name in sorted(counts, key=lambda item: (item != extract.GENERAL, item.lower()))]
        roots = self.roots()
        return {"documents": documents, "chunks": chunks, "indexed_at": indexed_at,
                "indexing": indexing, "last_error": last_error, "last_summary": last_summary,
                "embedding_errors": len(failed), "last_embed_error": embed_error,
                "collections": collections,
                "folders": [str(path) for path in roots],
                "index_dir": str(self.index_dir()),
                "missing_folders": [str(path) for path in kb_config.named_paths(self.root, settings)
                                    if not path.is_dir()],
                "top_k": settings["top_k"], "min_score": settings["min_score"],
                "budget_chars": settings["budget_chars"],
                "surface_budget_chars": settings["surface_budget_chars"]}


def _subset(vectors, ids):
    if vectors is None:
        return VectorTable.empty()
    return VectorTable.join(ids, vectors)


def _collection_of(row) -> str:
    """A document's collection: the one recorded now, else the inbox rule an older index implies."""
    return str(row.get("collection") or extract.collection_of(row.get("path")) or extract.GENERAL)
