"""SQLite shared by the memory and the document index: a durable connection with corrupt files
quarantined, transactions, and the rank fusion and vector similarity of hybrid search."""

import array
import contextlib
import logging
import math
import sqlite3
from pathlib import Path

from core.atomic import quarantine

try:  # comes with fastembed (the embeddings extra); without it, the same result in pure Python
    import numpy
except ImportError:
    numpy = None

log = logging.getLogger(__name__)


class Corrupt(Exception):
    pass


def cosine(vector: list[float], rows) -> list[tuple[float, int]]:
    """(similarity, id) for (id, float32 blob) rows of the same dimension, most similar first."""
    if numpy is not None:
        rows = [(rid, blob) for rid, blob in rows if len(blob) == 4 * len(vector)]
        if not rows:
            return []
        m = numpy.frombuffer(b"".join(b for _, b in rows), dtype=numpy.float32).reshape(len(rows), len(vector))
        v = numpy.asarray(vector, dtype=numpy.float32)
        norms = numpy.linalg.norm(m, axis=1) * (numpy.linalg.norm(v) or 1.0)
        sims = (m @ v) / numpy.where(norms == 0, 1.0, norms)
        return sorted(zip(sims.tolist(), (rid for rid, _ in rows)), reverse=True)
    q = math.sqrt(math.sumprod(vector, vector)) or 1.0
    scored = []
    for rid, blob in rows:
        v = array.array("f")
        v.frombytes(blob)
        if len(v) == len(vector):
            norm = math.sqrt(math.sumprod(v, v)) or 1.0
            scored.append((math.sumprod(v, vector) / (q * norm), rid))
    return sorted(scored, reverse=True)


def fuse(rankings: list[list[int]]) -> list[int]:
    """Reciprocal rank fusion of several rankings of ids."""
    score: dict[int, float] = {}
    for ranking in rankings:
        for rank, rid in enumerate(ranking):
            score[rid] = score.get(rid, 0.0) + 1 / (60 + rank)
    return sorted(score, key=score.get, reverse=True)


def open_db(path: Path, schema: str, probes: tuple[str, ...]) -> sqlite3.Connection:
    """A WAL, fully synced SQLite connection. A damaged or foreign file is quarantined and replaced;
    a locked, full or unwritable one is left alone and the connection is in memory for this session."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            return _connect(path, schema, probes)
        except Corrupt:
            for p in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
                if p.exists():
                    quarantine(p)
            return _connect(path, schema, probes)
    except (OSError, sqlite3.Error, Corrupt) as e:
        log.error("cannot open %s (%s): it is not saved this session", path.name, e)
        return _connect(":memory:", schema, probes)


def _connect(path, schema: str, probes: tuple[str, ...]) -> sqlite3.Connection:
    """Raises Corrupt for a damaged or foreign file, sqlite3.Error for anything else."""
    # check_same_thread off: the server answers from another thread; all use is from the event loop
    # (routes that touch it are async def, never in the threadpool).
    db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")  # a commit survives a power cut
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Corrupt("integrity check failed")
        db.executescript(schema)
        try:  # a readable file of the wrong shape is corrupt too
            for probe in probes:
                db.execute(probe)
        except sqlite3.OperationalError as e:
            raise Corrupt(str(e)) from None
        return db
    except sqlite3.OperationalError:  # locked, I/O, cannot open: not the file's fault
        db.close()
        raise
    except sqlite3.DatabaseError as e:  # not a database, malformed
        db.close()
        raise Corrupt(str(e)) from None
    except BaseException:
        db.close()
        raise


@contextlib.contextmanager
def transaction(db: sqlite3.Connection):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
