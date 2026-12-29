"""The export of everything the person made (history, memories, reminders, journal, scene background, user-content/)
and its restore: all of it is replaced, or nothing is.

The archive is a zip with a fixed list of places (allowed()): settings, keys, tokens, push subscriptions, tools and
models are not on the list, so they cannot leave in an export nor come in with a restore.

A restore is a trust boundary. The zip is unpacked beside the live files, in .restore/, with every name and size
checked while reading. swap() then renames the live files away and the new ones in, following a plan written first.
Until .restore/ itself is renamed, which ends the restore, recover() puts every old file back: called on an error, and
at each start for a restore cut by a crash or a power failure."""

import json
import os
import shutil
import struct
import zipfile
import zlib
from pathlib import Path

from content.loader import USER_CATEGORIES
from content.packs import _check_name
from content.schemas import IMAGE_SUFFIXES
from core.atomic import atomic_write

MANIFEST, FORMAT = "hearthside.json", 1
DATA = ("history.json", "memory.db", "reminders.json", "muse.json")  # always in an export
BACKGROUNDS = tuple(f"background{s}" for s in sorted(IMAGE_SUFFIXES))
STAGE, DONE, EXPORT = ".restore", ".restore-done", ".export-"
MAX_FILES = 20_000
MAX_FILE = 1024 ** 3
MAX_TOTAL = 1900 * 1024 ** 2  # unpacked; under 2 GiB, a zip needs no ZIP64 records and these are refused
MAX_DIRECTORY = 16 * 1024 ** 2  # the zip's list of files, which zipfile loads whole in memory


class ArchiveError(ValueError):
    """`code` is a stable id the page translates."""

    def __init__(self, code: str, name: str = ""):
        super().__init__(code)
        self.code, self.name = code, name


def allowed(name: str) -> bool:
    root, _, rest = name.partition("/")
    if root == "data":
        return rest in DATA or rest in BACKGROUNDS
    return root == "user-content" and rest.partition("/")[0] in USER_CATEGORIES and _check_name(rest) is None


# --- export ----------------------------------------------------------------

def write(target: Path, made: dict[str, bytes | Path], data_dir: Path, content_dir: Path) -> None:
    """`made`: the DATA files, as the running app holds them. Raises ArchiveError("too_large") rather than make an
    export that a restore would refuse."""
    files = {f"data/{name}": made[name] for name in DATA}
    files |= {f"data/{name}": data_dir / name for name in BACKGROUNDS if (data_dir / name).is_file()}
    for path in sorted(content_dir.rglob("*")):
        name = f"user-content/{path.relative_to(content_dir).as_posix()}"
        if path.is_file() and not path.is_symlink() and allowed(name):  # a link could point anywhere on the disk
            files[name] = path
    sizes = [len(f) if isinstance(f, bytes) else f.stat().st_size for f in files.values()]
    if len(sizes) > MAX_FILES or max(sizes) > MAX_FILE or sum(sizes) > MAX_TOTAL:
        raise ArchiveError("too_large")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
        zf.writestr(MANIFEST, json.dumps({"app": "hearthside", "format": FORMAT}))
        for name, f in files.items():
            zf.writestr(name, f) if isinstance(f, bytes) else zf.write(f, name)


# --- restore: unpacking ----------------------------------------------------

def _check_directory(archive: Path) -> None:
    """Before zipfile reads it: the size the zip gives for its list of files, found as zipfile finds it."""
    with open(archive, "rb") as f:
        f.seek(max(0, archive.stat().st_size - 65_600))
        tail = f.read()
    end = len(tail) - 22 if tail[-22:-18] == b"PK\5\6" else tail.rfind(b"PK\5\6")
    if end < 0 or len(tail) - end < 22:
        raise ArchiveError("not_archive")
    if tail[max(0, end - 20):end].startswith(b"PK\6\7") or struct.unpack_from("<I", tail, end + 12)[0] > MAX_DIRECTORY:
        raise ArchiveError("too_large")


def unpack(archive: Path, data_dir: Path, content_dir: Path) -> None:
    """Every file into its root's .restore/new/, or ArchiveError. Sizes are counted while reading: the zip's own
    figures are only claims."""
    _check_directory(archive)
    roots = {"data": data_dir / STAGE / "new", "user-content": content_dir / STAGE / "new"}
    try:
        with zipfile.ZipFile(archive) as zf:
            # An emotion set comes from an older version: no longer used, never written.
            entries = [i for i in zf.infolist() if not i.is_dir() and not i.filename.startswith("user-content/emotions/")]
            if len(entries) > MAX_FILES:
                raise ArchiveError("too_large")
            names = [i.filename for i in entries]
            if MANIFEST not in names:
                raise ArchiveError("not_archive")
            with zf.open(MANIFEST) as f:
                manifest = json.loads(f.read(10_000))
            if not isinstance(manifest, dict) or (manifest.get("app"), manifest.get("format")) != ("hearthside", FORMAT):
                raise ArchiveError("not_archive")
            for name in names:
                if name != MANIFEST and not allowed(name):
                    raise ArchiveError("unsafe", name)
            if len({n.casefold() for n in names}) < len(names):  # one would silently replace the other
                raise ArchiveError("unsafe")
            if missing := [n for n in DATA if f"data/{n}" not in names]:
                raise ArchiveError("invalid", missing[0])
            for category in USER_CATEGORIES:  # an empty one stays empty: it is not filled again with the defaults
                (roots["user-content"] / category).mkdir(parents=True)
            total = 0
            for info in entries:
                if info.filename == MANIFEST:
                    continue
                root, _, rest = info.filename.partition("/")
                target = roots[root] / rest
                target.parent.mkdir(parents=True, exist_ok=True)
                size = 0
                with zf.open(info) as src, open(target, "xb") as out:
                    while chunk := src.read(1 << 20):
                        size, total = size + len(chunk), total + len(chunk)
                        if size > MAX_FILE or total > MAX_TOTAL:
                            raise ArchiveError("too_large", info.filename)
                        out.write(chunk)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error, json.JSONDecodeError,
            UnicodeDecodeError, FileExistsError, NotADirectoryError):  # damaged, encrypted, a file used as a folder
        raise ArchiveError("invalid") from None


# --- restore: the swap -----------------------------------------------------

def _sync() -> None:
    if hasattr(os, "sync"):  # not on Windows
        os.sync()


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def swap(data_dir: Path, content_dir: Path) -> None:
    """Puts what unpack() left in place of the live files. On any error everything is back as it was."""
    roots = {"data": data_dir, "user-content": content_dir}
    # A leftover -wal would be replayed onto the new database.
    names = [("data", n) for n in (*DATA, "memory.db-wal", "memory.db-shm", *BACKGROUNDS)]
    names += [("user-content", c) for c in USER_CATEGORIES]
    plan = [(r, n, os.path.lexists(roots[r] / n)) for r, n in names]
    plan = [(r, n, existed) for r, n, existed in plan if existed or (roots[r] / STAGE / "new" / n).exists()]
    for root in roots.values():
        (root / STAGE / "old").mkdir(parents=True)
    _sync()  # the new files are on the disk before the first old one moves
    atomic_write(data_dir / STAGE / "plan.json", json.dumps(plan))
    try:
        for r, n, existed in plan:
            stage = roots[r] / STAGE
            if existed:
                os.rename(roots[r] / n, stage / "old" / n)
            if (stage / "new" / n).exists():
                os.rename(stage / "new" / n, roots[r] / n)
        _sync()
        os.rename(data_dir / STAGE, data_dir / DONE)  # the restore is done from here on
    except BaseException:
        recover(data_dir, content_dir)
        raise
    recover(data_dir, content_dir)  # nothing to undo any more: removes the old files


def recover(data_dir: Path, content_dir: Path) -> bool:
    """Undoes a restore that did not end and clears what it left. True if live files were put back.
    Can itself be cut and run again: a file still in old/ is one not yet put back."""
    roots = {"data": data_dir, "user-content": content_dir}
    path = data_dir / STAGE / "plan.json"
    undone = path.exists()
    if undone:
        for r, n, existed in reversed(json.loads(path.read_text(encoding="utf-8"))):
            target, stage = roots[r] / n, roots[r] / STAGE
            if existed and os.path.lexists(stage / "old" / n):
                _remove(target)
                os.rename(stage / "old" / n, target)
            elif not existed and not (stage / "new" / n).exists():
                _remove(target)
        _sync()
        path.unlink()
    for left in (data_dir / STAGE, data_dir / DONE, content_dir / STAGE, *data_dir.glob(f"{EXPORT}*")):
        shutil.rmtree(left, ignore_errors=True)
    return undone
