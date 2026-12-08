"""The snapshot's vector sidecar, the recall matrix and the retry policy: float32 rows, only ever appended."""


from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping

from hearthside.config import DEFAULT_PERSONA_NAME


VECTOR_SUFFIX = ".f32"
VECTOR_TOLERANCE = 1e-6      # float32 storage: a vector read back equals the one ingested up to this


def _same_vector(a, b):
    return len(a) == len(b) and all(abs(float(x) - float(y)) <= VECTOR_TOLERANCE for x, y in zip(a, b, strict=False))


def _replace_file(target, data):
    """Durable replacement: write beside the target, fsync, rename; never a half-written file."""
    target = Path(target)
    binary = isinstance(data, (bytes, bytearray))
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb" if binary else "w", encoding=None if binary else "utf-8",
                                         dir=target.parent, prefix=target.name + ".", suffix=".tmp",
                                         delete=False) as handle:
            name = handle.name
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, target)
        name = None
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def sidecar_files(state_path):
    """Every vector sidecar beside a snapshot file (one is current; others are left from a failed write)."""
    state_path = Path(state_path)
    return sorted(state_path.parent.glob(f"{state_path.stem}.vectors-*{VECTOR_SUFFIX}"))


class VectorBlob:
    """Document vectors as one float32 row buffer, appended as ids arrive; its sha256 is kept as it grows."""

    def __init__(self, dims):
        self.dims = int(dims)
        self.ids, self.index, self.buf, self._hash = [], {}, bytearray(), hashlib.sha256()

    @classmethod
    def from_bytes(cls, dims, ids, data):
        blob = cls(dims)
        data = bytes(data)
        if len(data) != len(ids) * blob.dims * 4:
            raise ValueError("vector file size does not match its id list")
        blob.ids = [str(ident) for ident in ids]
        blob.index = {ident: row for row, ident in enumerate(blob.ids)}
        if len(blob.index) != len(blob.ids):
            raise ValueError("duplicate ids in vector file")
        blob.buf = bytearray(data)
        blob._hash.update(data)
        return blob

    def append(self, ident, vector):
        if ident in self.index:
            raise ValueError("vector already stored: " + str(ident))
        if len(vector) != self.dims:
            raise ValueError(f"vector of {len(vector)} dimensions in a {self.dims}-dimensional store")
        row = struct.pack(f"<{self.dims}f", *vector)
        self.index[ident] = len(self.ids)
        self.ids.append(ident)
        self.buf += row
        self._hash.update(row)

    def covers(self, documents):
        """True when every stored id is still a document (rows are never removed, only appended)."""
        return all(ident in documents for ident in self.ids)

    def extend(self, documents):
        for ident, vector in documents.items():
            if ident not in self.index:
                self.append(ident, vector)

    def digest(self):
        return self._hash.copy().hexdigest()

    def rows(self):
        """The stored vectors as lists of floats, in id order."""
        return [list(row) for row in struct.iter_unpack(f"<{self.dims}f", self.buf)]

    def __len__(self):
        return len(self.ids)


def _read_sidecar(state_path, stored):
    """The vectors a snapshot keeps beside it, verified: (VectorBlob, {"documents", "queries"})."""
    meta = stored["sidecar"]
    name = str(meta.get("file") or "")
    if not name or Path(name).name != name or not name.endswith(VECTOR_SUFFIX):
        raise ValueError("Unsupported vector file name in snapshot: " + name)
    file = Path(state_path).with_name(name)
    if not file.exists():
        raise ValueError(f"The memory snapshot's vector file {name} is missing beside {Path(state_path).name}: "
                         "restore it from a backup")
    data = file.read_bytes()
    if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
        raise ValueError("The memory snapshot's vector file " + name + " does not match its recorded digest")
    ids = list(meta.get("ids") or [])
    if len(ids) != int(meta.get("count", len(ids))):
        raise ValueError("The memory snapshot's vector id list does not match its recorded count")
    blob = VectorBlob.from_bytes(int(meta.get("dimensions") or 0), ids, data)
    documents = dict(zip(blob.ids, blob.rows(), strict=True))   # one row per id, by construction
    return blob, {"documents": documents, "queries": dict(stored.get("queries") or {})}


# ── The recall matrix: every stored document vector as one row, scored in one operation.
try:
    import numpy as _np
except Exception:          # numpy is optional: without it the per-item Python cosine below is used
    _np = None


class VectorIndex:
    """Document vectors as one float64 matrix for recall. Rows are appended as ids arrive (an id's vector
    never changes) into a buffer that doubles its capacity, so extending it after an ingest is cheap."""

    def __init__(self, dims: int, capacity: int = 1024):
        self.dims = int(dims)
        self.ids: list[str] = []
        self.index: dict[str, int] = {}
        self.count = 0
        self.matrix = _np.empty((max(1, int(capacity)), self.dims), dtype=_np.float64)
        self.norms = _np.empty((max(1, int(capacity)),), dtype=_np.float64)

    def _reserve(self, extra: int) -> None:
        need = self.count + extra
        if need > len(self.matrix):
            size = max(need, 2 * len(self.matrix))
            matrix = _np.empty((size, self.dims), dtype=_np.float64)
            matrix[:self.count] = self.matrix[:self.count]
            norms = _np.empty((size,), dtype=_np.float64)
            norms[:self.count] = self.norms[:self.count]
            self.matrix, self.norms = matrix, norms

    def append_rows(self, ids: list[str], rows) -> None:
        rows = _np.asarray(rows, dtype=_np.float64).reshape(len(ids), self.dims)
        self._reserve(len(ids))
        self.matrix[self.count:self.count + len(ids)] = rows
        self.norms[self.count:self.count + len(ids)] = _np.linalg.norm(rows, axis=1)
        for ident in ids:
            self.index[ident] = self.count
            self.ids.append(ident)
            self.count += 1

    def extend(self, documents: Mapping) -> None:
        missing = [ident for ident in documents if ident not in self.index]
        if missing:
            self.append_rows(missing, [documents[ident] for ident in missing])

    def covers(self, documents: Mapping) -> bool:
        return all(ident in documents for ident in self.ids)

    def scores(self, query) -> list[float] | None:
        """Cosine of every stored row with the query, in row order (0 where a norm is 0)."""
        vector = _np.asarray(query, dtype=_np.float64)
        if vector.shape != (self.dims,) or not self.count:
            return None
        query_norm = float(_np.linalg.norm(vector))
        if not query_norm:
            return None
        norms = self.norms[:self.count]
        dots = self.matrix[:self.count] @ vector
        with _np.errstate(divide="ignore", invalid="ignore"):
            out = _np.where(norms > 0, dots / (norms * query_norm), 0.0)
        return out.tolist()


def _cosine(left: Iterable[float], right: Iterable[float]) -> float:
    a, b = list(left), list(right)
    if not a or len(a) != len(b):
        return 0.0
    product = sum(float(x) * float(y) for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(float(x) ** 2 for x in a) * sum(float(y) ** 2 for y in b))
    return product / norm if norm else 0.0


# ── When the evidence memory may retry a job, and when it refuses work at all.
DIMENSIONS = 768
EMBEDDING_MODEL = "bge-m3-d768"


AUTO_RETRY_DEFAULTS = {"enabled": True, "max_attempts": 3, "backoff_s": [60, 300, 1200]}
RESTART_ERROR = "Process stopped during API dispatch; outcome uncertain"
# States where a failure means the provider dispatch itself failed: a retry repeats only that dispatch.
# A failure in any other state comes from re-validating stored results and would fail again.
DISPATCH_STATES = frozenset({"extracting", "embedding"})
# Stored "Type: message" errors worth repeating: HTTP 5xx/429, timeouts, connection failures, a broken
# provider response, a dispatch cut by a restart; every other error blocks the job at once.
TRANSIENT_ERROR = re.compile(
    r"^(?:HTTPError: (?:5\d\d|429) "
    r"|(?:ReadTimeout|ConnectTimeout|Timeout|TimeoutError|ConnectionError|ConnectionResetError"
    r"|ConnectionAbortedError|ConnectionRefusedError|BrokenPipeError|ChunkedEncodingError"
    r"|ContentDecodingError|ProtocolError|RemoteDisconnected|IncompleteRead|SSLError|ProxyError"
    r"|JSONDecodeError): "
    r"|ValueError: Expected object with facts array"
    r"|the model serverError: (?:Stream ended without its completion marker|the model server returned an error event"
    r"|Model Studio returned an error event|Provider returned (?:no completion choice|no text content"
    r"|a non-object event|non-text content))"
    r"|RuntimeError: Hearthside provider request failed \((?:HTTPError (?:5\d\d|429)|ReadTimeout"
    r"|ConnectTimeout|Timeout|ConnectionError|ChunkedEncodingError|JSONDecodeError)\)"
    r"|" + re.escape(RESTART_ERROR) + r"$)")


def transient_failure(message, failed_state):
    """True when a job failure may succeed if its provider dispatch is repeated later."""
    return failed_state in DISPATCH_STATES and bool(TRANSIENT_ERROR.match(str(message or "")))


def auto_retry_policy(value):
    """Normalise app "memory_auto_retry": None/False off, True the defaults, or an object overriding them."""
    if value is None or value is False:
        value = {"enabled": False}
    elif value is True:
        value = {}
    if not isinstance(value, dict) or set(value) - set(AUTO_RETRY_DEFAULTS):
        raise ValueError("memory_auto_retry must be true, false or an object with enabled, max_attempts, backoff_s")
    policy = dict(AUTO_RETRY_DEFAULTS, **value)
    attempts, backoff = policy["max_attempts"], policy["backoff_s"]
    if not isinstance(policy["enabled"], bool):
        raise ValueError("memory_auto_retry.enabled must be true or false")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or not 0 <= attempts <= 10:
        raise ValueError("memory_auto_retry.max_attempts must be an integer from 0 to 10")
    if (not isinstance(backoff, list) or not 1 <= len(backoff) <= 10
            or any(isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s)
                   or not 1 <= s <= 86400 for s in backoff)):
        raise ValueError("memory_auto_retry.backoff_s must list 1 to 10 delays of 1 to 86400 seconds")
    return {"enabled": policy["enabled"] and attempts > 0, "max_attempts": attempts, "backoff_s": list(backoff)}


# ── The evidence memory's durable files, documents and vector checks.
def _now():
    return datetime.now(timezone.utc).isoformat()


def _iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _epoch(value):
    """ISO time -> epoch seconds; 0.0 (due at once) when missing or unreadable."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _write(path, value):
    """Durable replacement; never leave a half-written JSON checkpoint."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Serialise first, then one write (json.dump streams many small writes).
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                         prefix=target.name + ".", suffix=".tmp",
                                         delete=False) as handle:
            temporary = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


# Assistant label inside embedded documents; runtime.install sets it from "persona_name".
PERSONA_NAME = DEFAULT_PERSONA_NAME


def event_document(event):
    """Same document representation as the frozen benchmark."""
    pieces = [f"Date: {event['time']}"]
    if event.get("user"):
        pieces.append("User: " + event["user"])
    if event.get("assistant"):
        pieces.append(PERSONA_NAME + ": " + event["assistant"])
    if event.get("cue"):
        pieces.append("Operator cue (not user speech): " + event["cue"])
    return "\n".join(pieces)


def record_document(record):
    return (f"Date: {record['date']}\nSource speakers: {record['source_kind']}\n"
            f"{record['text']}\nEntities: " + ", ".join(record.get("entities", [])))


def _vectors(raw, count):
    if not isinstance(raw, list) or len(raw) != count:
        raise ValueError("Embedding result count mismatch")
    output = []
    for vector in raw:
        if not isinstance(vector, list) or len(vector) != DIMENSIONS or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                for v in vector):
            raise ValueError("Embedding must contain 768 finite numbers")
        norm = math.sqrt(sum(v * v for v in vector))
        if not norm:
            raise ValueError("Zero embedding")
        output.append([v / norm for v in vector])
    return output


def _compact_rejections(value):
    """Only validation metadata belongs in the runtime job's quarantine list."""
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError("Extraction rejected metadata must be an array of objects")
    return [{"id": row.get("id") if isinstance(row.get("id"), str) else None,
             "reason": str(row.get("reason", "rejected"))[:500],
             "index": row.get("index") if isinstance(row.get("index"), int)
                      and not isinstance(row.get("index"), bool) else None}
            for row in value]
