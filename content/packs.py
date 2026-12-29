"""Packs: a zip of content items with their own folders (user-content/<category>/<id>/), to save,
share or exchange. Import is a trust boundary: every entry is checked, every item validated,
and nothing is written unless the whole pack is valid. Existing files are only replaced on request."""

import io
import json
import re
import zipfile
import zlib
from dataclasses import asdict
from pathlib import Path

from core.atomic import atomic_write
from content.loader import CATEGORIES, USER_CATEGORIES, Content, read_item
from content.schemas import Issue

MANIFEST = "pack.json"
FORMAT = 1
MAX_PACK = 512 * 1024 * 1024  # whole upload
MAX_ENTRY = 128 * 1024 * 1024  # one file, counted while reading (never trusted from the zip header)
MAX_ENTRIES = 5000
ASSET_SUFFIXES = {
    ".json", ".moc3", ".vrm", ".glb", ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".wav", ".ogg", ".mp3", ".flac", ".txt", ".md",
}


class PackError(Exception):
    def __init__(self, status: int, payload: dict):
        super().__init__(status)
        self.status, self.payload = status, payload


def _issues(issues: list[Issue]) -> PackError:
    return PackError(422, {"errors": [asdict(i) for i in issues]})


def export_pack(content: Content, name: str, selection: list[str] | None = None) -> bytes:
    """`selection` holds "category/id" strings; None exports every valid user item."""
    chosen = [f"{c}/{i}" for c in USER_CATEGORIES for i in content.items.get(c, {})] if selection is None else selection
    unknown = [s for s in chosen if s.partition("/")[2] not in content.items.get(s.partition("/")[0], {})]
    if unknown:
        raise PackError(404, {"unknown": unknown})
    buf = io.BytesIO()
    # shortcut: built in memory, upgrade to a streamed zip if packs with large models get common
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST, json.dumps({"name": name, "format": FORMAT, "items": chosen}, ensure_ascii=False))
        for sel in chosen:
            category, _, item_id = sel.partition("/")
            root = content.content_dir / category
            item = root / f"{item_id}{CATEGORIES[category][1]}"
            zf.write(item, f"{category}/{item.name}")
            folder = root / item_id
            for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
                rel = path.relative_to(content.content_dir).as_posix()
                # Links could point anywhere on the disk; files import would refuse (temp files, .DS_Store,
                # unlisted types) would make the pack unimportable.
                if path.is_file() and not path.is_symlink() and _check_name(rel) is None:
                    zf.write(path, rel)
    return buf.getvalue()


def _check_name(name: str) -> str | None:
    parts = name.split("/")
    if "\\" in name or ":" in name or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return "unsafe path"
    if parts[0] not in CATEGORIES:
        return f"unknown category, expected one of: {', '.join(CATEGORIES)}"
    suffix = CATEGORIES[parts[0]][1]
    if len(parts) == 2:
        return None if name.endswith(suffix) and len(parts[1]) > len(suffix) else f"items must be {suffix} files"
    if len(parts) == 1:
        return "a category folder alone is not an item"
    ext = re.search(r"\.[^.]+$", parts[-1])
    return None if ext and ext.group().lower() in ASSET_SUFFIXES else "file type not allowed"


def open_zip(data: bytes, label: str) -> tuple[zipfile.ZipFile, list[zipfile.ZipInfo]]:
    """The zip and its files (folders left out). Raises PackError. Shared by packs and avatar imports."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise _issues([Issue(label, "(file)", "not a zip file")]) from None
    entries = [i for i in zf.infolist() if not i.is_dir()]
    if len(entries) > MAX_ENTRIES:
        raise _issues([Issue(label, "(file)", f"more than {MAX_ENTRIES} files")])
    return zf, entries


def read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes | None:
    """At most MAX_ENTRY + 1 bytes, counted while reading (never trusted from the zip header); None if unreadable."""
    try:
        with zf.open(info) as f:
            return f.read(MAX_ENTRY + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error):
        return None


UNREADABLE = "cannot be read from the zip (corrupt or encrypted)"


def import_pack(content: Content, data: bytes, overwrite: bool = False) -> dict:
    zf, entries = open_zip(data, "(pack)")
    problems, files, total = [], {}, 0
    for info in entries:
        name = info.filename
        if name == MANIFEST or name.startswith("emotions/"):  # an emotion set, from an older version: no longer used
            continue
        if problem := _check_name(name):
            problems.append(Issue(name, "(path)", problem))
            continue
        if (blob := read_entry(zf, info)) is None:
            problems.append(Issue(name, "(file)", UNREADABLE))
            continue
        total += len(blob)
        if len(blob) > MAX_ENTRY or total > MAX_PACK:
            problems.append(Issue(name, "(file)", "too large"))
            break
        files[name] = blob

    for name, blob in files.items():
        category, _, rest = name.partition("/")
        if "/" not in rest:  # an item: validated exactly as the loader would, reported under its zip name
            problems += read_item(Path(name), CATEGORIES[category][0], blob)[1]
    if problems:
        raise _issues(problems)
    if not any("/" not in n.partition("/")[2] for n in files):
        raise _issues([Issue("(pack)", "(file)", "no items in this pack")])

    conflicts = sorted(n for n in files if (content.content_dir / n).exists())
    if conflicts and not overwrite:
        raise PackError(409, {"conflicts": conflicts})
    for name, blob in files.items():
        atomic_write(content.content_dir / name, blob)
    content.reload()
    return {"imported": sorted(n for n in files if "/" not in n.partition("/")[2]), "replaced": conflicts}
