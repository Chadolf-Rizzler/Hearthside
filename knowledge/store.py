"""The knowledge base's durable index (index.json) and its float32 vector sidecar (vectors.f32), under data/knowledge/.

Layout of a knowledge folder:

    inbox/            the documents, as the person drops or uploads them (scanned recursively)
    index.json        one record per document and per chunk, plus the last index time
    vectors.f32       one float32 row per chunk, in index.json's chunk order
    vectors.json      the rows' ids, dimensions and sha256 (a torn pair is refused, never mixed)

A sync is incremental: a file whose size and mtime are unchanged is skipped without reading it, one whose
sha256 is unchanged only has its mtime refreshed, a changed file is re-chunked and re-embedded, and a file that
disappeared takes its chunks and vectors with it. Conversational memory lives elsewhere, so wiping one never
touches the other.
"""


from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from memory.store import DIMENSIONS

from . import extract

VERSION = 1
EMBED_BATCH = 32

try:
    import numpy as _np
except Exception:          # numpy is optional: without it retrieval is lexical only
    _np = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_atomic(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = isinstance(data, (bytes, bytearray))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("wb" if binary else "w", encoding=None if binary else "utf-8",
                                         dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                         delete=False) as handle:
            temporary = handle.name
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


class VectorTable:
    """Chunk vectors as one float32 buffer; only the ids' rows are ever scored, so a stale id is harmless."""

    def __init__(self, dims: int, ids, data: bytes):
        self.dims = int(dims)
        self.ids = [str(ident) for ident in ids]
        self.index = {ident: row for row, ident in enumerate(self.ids)}
        self.data = bytes(data)
        if len(self.data) != len(self.ids) * self.dims * 4:
            raise ValueError("vector file size does not match its ids")

    @classmethod
    def empty(cls, dims: int = DIMENSIONS):
        return cls(dims, [], b"")

    @classmethod
    def from_mapping(cls, mapping, dims: int = DIMENSIONS, order=None):
        """Rows for every id in `mapping`, in `order` when given (the index's chunk order)."""
        ids = [ident for ident in (order if order is not None else sorted(mapping)) if ident in mapping]
        buffer = bytearray()
        for ident in ids:
            vector = [float(value) for value in mapping[ident]]
            if len(vector) != dims:
                raise ValueError(f"vector of {len(vector)} dimensions in a {dims}-dimensional store")
            buffer += struct.pack(f"<{dims}f", *vector)
        return cls(dims, ids, bytes(buffer))

    def __len__(self):
        return len(self.ids)

    def raw(self, ident):
        """One row's bytes, without unpacking the float list (None when the id is not stored)."""
        row = self.index.get(ident)
        if row is None:
            return None
        start = row * self.dims * 4
        return self.data[start:start + self.dims * 4]

    def vector(self, ident):
        row = self.raw(ident)
        return None if row is None else struct.unpack(f"<{self.dims}f", row)

    @classmethod
    def join(cls, order, *tables, dims: int = DIMENSIONS):
        """Rows for `order` (the index's chunk order), first table holding an id wins; ids with no row are dropped."""
        buffer, ids = bytearray(), []
        for ident in order:
            for table in tables:
                row = table.raw(ident)
                if row is not None:
                    buffer += row
                    ids.append(ident)
                    break
        return cls(dims, ids, bytes(buffer))

    def scores(self, query):
        """Cosine of every row with a query vector, in row order; None without numpy or a usable query."""
        if _np is None or not self.ids:
            return None
        vector = _np.asarray(query, dtype=_np.float32).reshape(-1)
        if vector.shape != (self.dims,):
            return None
        query_norm = float(_np.linalg.norm(vector))
        if not query_norm:
            return None
        matrix = _np.frombuffer(self.data, dtype="<f4").reshape(len(self.ids), self.dims)
        norms = _np.linalg.norm(matrix, axis=1)
        dots = matrix @ vector
        with _np.errstate(divide="ignore", invalid="ignore"):
            return _np.where(norms > 0, dots / (norms * query_norm), 0.0).tolist()


class KnowledgeStore:
    """One knowledge folder: read/write the index, scan the inbox, and run the incremental sync."""

    def __init__(self, folder, settings):
        self.folder = Path(folder)
        self.inbox = self.folder / "inbox"
        self.settings = settings
        self.index_path = self.folder / "index.json"
        self.vectors_path = self.folder / "vectors.f32"
        self.meta_path = self.folder / "vectors.json"

    # ── the durable files
    def ensure(self):
        self.inbox.mkdir(parents=True, exist_ok=True)

    def read(self):
        """(state, vectors): a torn index reads as empty, a torn vector pair as no vectors; nothing is guessed."""
        state = {"version": VERSION, "documents": [], "chunks": []}
        try:
            stored = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                documents = stored.get("documents") if isinstance(stored.get("documents"), list) else []
                chunks = stored.get("chunks") if isinstance(stored.get("chunks"), list) else []
                state.update(documents=[d for d in documents if isinstance(d, dict) and d.get("path")],
                             chunks=[c for c in chunks if isinstance(c, dict) and c.get("id") and c.get("text")],
                             indexed_at=stored.get("indexed_at"))
        except (OSError, ValueError):
            pass
        vectors = VectorTable.empty()
        try:
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            data = self.vectors_path.read_bytes()
            if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
                raise ValueError("vector file digest mismatch")
            vectors = VectorTable(int(meta.get("dims") or DIMENSIONS), list(meta.get("ids") or []), data)
        except (OSError, ValueError, TypeError):
            vectors = VectorTable.empty()
        return state, vectors

    def write(self, state, vectors: VectorTable, indexed_at=None) -> None:
        chunks = state["chunks"]
        # keep only the rows of chunks that are still indexed: a deleted document leaves no vector behind
        table = VectorTable.join([chunk["id"] for chunk in chunks], vectors)
        document = {"version": VERSION, "indexed_at": indexed_at or state.get("indexed_at") or _now(),
                    "dimensions": DIMENSIONS, "documents": state["documents"], "chunks": chunks}
        _write_atomic(self.vectors_path, table.data)
        _write_atomic(self.meta_path, json.dumps({"dims": table.dims, "ids": table.ids,
                                                  "count": len(table.ids),
                                                  "sha256": hashlib.sha256(table.data).hexdigest()},
                                                ensure_ascii=False))
        _write_atomic(self.index_path, json.dumps(document, ensure_ascii=False, sort_keys=True))

    # ── the inbox
    def scan(self):
        """[(relative posix path, file)] for every supported, non-hidden file under inbox/, sorted."""
        self.ensure()
        found = []
        for path in sorted(self.inbox.rglob("*")):
            if not path.is_file() or any(part.startswith(".") for part in path.relative_to(self.inbox).parts):
                continue
            if extract.supported(path.name):
                found.append((path.relative_to(self.folder).as_posix(), path))
        return found

    def add_upload(self, name, data: bytes, collection=None) -> str:
        """Write one uploaded file into inbox/[collection]/ (a duplicate name gets -2, -3…), returning its path."""
        clean = Path(str(name or "").replace("\\", "/")).name.strip()
        if not clean or clean.startswith(".") or not extract.supported(clean):
            raise extract.ParseError("name the file with a supported extension (.txt, .md, .pdf, .html, source code)")
        self.ensure()
        directory = self.inbox
        wanted = extract.collection_name(collection) if collection else extract.GENERAL
        if wanted != extract.GENERAL:
            directory = self.inbox / wanted
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / clean
        stem, suffix = target.stem, target.suffix
        counter = 2
        while target.exists():
            target = directory / f"{stem}-{counter}{suffix}"
            counter += 1
        _write_atomic(target, bytes(data))
        return target.relative_to(self.folder).as_posix()

    def delete(self, document_id):
        """Remove one document's file (and, through the next sync's bookkeeping, its chunks). Returns its path."""
        state, _vectors = self.read()
        document = next((row for row in state["documents"] if row.get("id") == document_id), None)
        if document is None:
            return None
        path = self.folder / str(document.get("path"))
        try:
            path.unlink()
        except OSError:
            pass
        return document.get("path")

    # ── the incremental sync
    def sync(self, state, vectors: VectorTable, embed_fn, settings=None):
        """(state, VectorTable, summary): index what changed, forget what left, embed only new chunks."""
        settings = self.settings if settings is None else settings
        documents = {row["path"]: row for row in state.get("documents", [])}
        old_chunks = {}
        for chunk in state.get("chunks", []):
            old_chunks.setdefault(chunk.get("doc_id"), []).append(chunk)
        summary = {"added": 0, "updated": 0, "skipped": 0, "removed": 0, "chunks": 0, "embedded": 0,
                   "errors": [], "truncated": False}
        kept_documents, kept_chunks = [], []
        seen = set()
        embedded = {}
        chunk_budget = int(settings["max_chunks"])
        for relative, path in self.scan():
            seen.add(relative)
            existing = documents.get(relative)
            try:
                stat = path.stat()
                if stat.st_size > int(settings["max_document_bytes"]):
                    raise extract.ParseError(f"the file is larger than the {settings['max_document_bytes']} byte limit")
                if existing and existing.get("size") == stat.st_size \
                        and int(existing.get("mtime") or 0) == int(stat.st_mtime):
                    # unchanged by size and mtime: never read, never re-embedded
                    kept_documents.append(existing)
                    for chunk in old_chunks.get(existing.get("id"), []):
                        if chunk["id"] in vectors.index and len(kept_chunks) < chunk_budget:
                            kept_chunks.append(chunk)
                        elif chunk["id"] in vectors.index:
                            summary["truncated"] = True
                    summary["skipped"] += 1
                    continue
                if existing is None and len(kept_documents) >= int(settings["max_documents"]):
                    raise extract.ParseError(f"the knowledge base already holds {settings['max_documents']} documents")
                data = path.read_bytes()
                file_digest = extract.digest(data)
                if existing and existing.get("digest") == file_digest and existing.get("embedded_digest") == file_digest:
                    kept_documents.append(dict(existing, size=stat.st_size, mtime=stat.st_mtime))
                    for chunk in old_chunks.get(existing.get("id"), []):
                        if chunk["id"] in vectors.index and len(kept_chunks) < chunk_budget:
                            kept_chunks.append(chunk)
                        elif chunk["id"] in vectors.index:
                            summary["truncated"] = True
                    summary["skipped"] += 1
                    continue
                kind, text = extract.parse(relative, data, ocr=settings.get("ocr"),
                                           ocr_languages=settings.get("ocr_languages") or "")
                pieces = extract.chunk_text(text, kind)[:int(settings["max_chunks_per_document"])]
                document_id = "doc-" + hashlib.sha1(relative.encode("utf-8")).hexdigest()[:12]
                document_chunks = []
                for index, chunk in enumerate(pieces):
                    if len(kept_chunks) >= chunk_budget:
                        summary["truncated"] = True
                        break
                    document_chunks.append(dict(chunk, id=f"{document_id}:{index:04d}", doc_id=document_id,
                                                path=relative, name=path.name))
                embedded_digest = file_digest
                warnings = []
                if embed_fn is not None and document_chunks:
                    try:
                        vectors_for = _embed(embed_fn, document_chunks)
                        embedded.update(vectors_for)
                        summary["embedded"] += len(vectors_for)
                    except Exception as error:
                        embedded_digest = None
                        warnings.append(f"embedding failed ({type(error).__name__}: {str(error)[:200]}); "
                                        "it retries on the next sync")
                document = {"id": document_id, "path": relative, "name": path.name, "kind": kind,
                            "size": stat.st_size, "mtime": stat.st_mtime, "digest": file_digest,
                            "embedded_digest": embedded_digest, "indexed_at": _now(),
                            "chunks": len(document_chunks), "warnings": warnings}
                kept_documents.append(document)
                kept_chunks.extend(document_chunks)
                summary["updated" if existing else "added"] += 1
            except extract.ParseError as error:
                summary["errors"].append({"path": relative, "error": str(error)})
            except OSError as error:
                summary["errors"].append({"path": relative, "error": f"could not read: {type(error).__name__}"})
        summary["removed"] = len(set(documents) - seen)
        summary["chunks"] = len(kept_chunks)
        state = {"version": VERSION, "documents": kept_documents, "chunks": kept_chunks,
                 "indexed_at": _now()}
        # unchanged chunks keep the rows they already had; newly embedded ones supply the rest
        fresh = VectorTable.from_mapping(embedded, order=[chunk["id"] for chunk in kept_chunks])
        table = VectorTable.join([chunk["id"] for chunk in kept_chunks], fresh, vectors)
        return state, table, summary

    def delete_document(self, state, document_id):
        """The state with one document and its chunks removed (its file is unlinked separately, by delete())."""
        documents = [row for row in state.get("documents", []) if row.get("id") != document_id]
        chunks = [row for row in state.get("chunks", []) if row.get("doc_id") != document_id]
        return {"version": VERSION, "documents": documents, "chunks": chunks,
                "indexed_at": state.get("indexed_at")}


def _embed(embed_fn, chunks):
    """{chunk id: vector}: embedded in batches, the whole document's vectors checked before any is kept."""
    texts = [((chunk.get("section") + "\n") if chunk.get("section") else "") + chunk["text"] for chunk in chunks]
    output = {}
    for offset in range(0, len(texts), EMBED_BATCH):
        batch = texts[offset:offset + EMBED_BATCH]
        vectors = embed_fn(batch, "document")
        if not isinstance(vectors, list) or len(vectors) != len(batch):
            raise ValueError("the embedder returned a different number of vectors than texts")
        for chunk, vector in zip(chunks[offset:offset + EMBED_BATCH], vectors, strict=True):
            output[chunk["id"]] = [float(value) for value in vector]
    return output
