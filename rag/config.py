"""The document knowledge base's config: settings.json → knowledge, read mtime-gated like the tool layer.

One switch matters and it ships off: `enabled` (index documents and let her answer from them). `folders` holds
the absolute paths she reads in place — nothing is copied — and each one is a *collection*; the uploads made from
the page land in
`data/rag/inbox/`, where a top folder is also a collection (`inbox/recipes/x.md` → `recipes`, a file at the root →
`general`). `collections` holds a switch per collection: a collection switched off is still indexed but never
retrieved from. OCR ships on: it only runs on PDF pages without a text layer, and stays a no-op when the system's
poppler/tesseract are not installed.
"""


from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from hearthside import config, paths

from . import ocr as ocr_module

ROOT = paths.ROOT
SECTION = "knowledge"          # settings.json → knowledge

# Out of the box she reads the person's home folder ("~", expanded per platform); [] reads only the inbox.
DEFAULT_FOLDERS = ("~",)

DEFAULTS = {
    "enabled": False,
    "folders": list(DEFAULT_FOLDERS),   # absolute paths to index in place; [] = only the upload inbox
    "ocr": True,               # read scanned PDF pages with poppler + tesseract when they are installed
    "ocr_languages": "",       # tesseract -l, e.g. "fra+eng"; "" = tesseract's own default
    "collections": {},         # {"recipes": {"enabled": false}} — a collection off is indexed but not retrieved
    "scan_minutes": 10,        # 0 = only on demand (Reindex now / an upload)
    "top_k": 5,
    "min_score": 0.35,         # combined score (70% cosine + 30% lexical) a chunk must reach
    "budget_chars": 1800,      # the deep/reflection reference block (about 450 tokens)
    "surface_budget_chars": 700,
    "max_documents": 500,
    "max_document_bytes": 4_000_000,
    "max_chunks_per_document": 400,
    "max_chunks": 8000,
}

COLLECTION_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$")
LANGUAGES = re.compile(r"^[A-Za-z0-9_+-]{0,80}$")

# (name, minimum, maximum) for every numeric field: a value outside its range is refused, not silently clamped
_RANGES = {
    "scan_minutes": (0, 1440),
    "top_k": (1, 20),
    "min_score": (0.0, 1.0),
    "budget_chars": (200, 8000),
    "surface_budget_chars": (0, 4000),
    "max_documents": (1, 5000),
    "max_document_bytes": (1024, 50_000_000),
    "max_chunks_per_document": (1, 5000),
    "max_chunks": (1, 100_000),
}

_cache = {"sig": None, "doc": None}
_lock = threading.Lock()


def _number(doc, name):
    value = doc.get(name, DEFAULTS[name])
    low, high = _RANGES[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"knowledge.{name} must be a number between {low} and {high}")
    if not low <= value <= high:
        raise ValueError(f"knowledge.{name} must be a number between {low} and {high}")
    return float(value) if isinstance(DEFAULTS[name], float) else int(value)


def normalize(doc) -> dict:
    """A submitted document as it is saved and used (ValueError says what is wrong)."""
    if not isinstance(doc, dict):
        raise ValueError("Send {config: {...}} with the knowledge document.")
    languages = str(doc.get("ocr_languages", DEFAULTS["ocr_languages"]) or "").strip()
    if not LANGUAGES.match(languages):
        raise ValueError("knowledge.ocr_languages takes language codes separated by + (for example fra+eng)")
    out = {
        "enabled": bool(doc.get("enabled")),
        # an install from before `folders` keeps its single `folder` as it was; a fresh one starts at "~"
        "folders": _folders(doc["folders"] if "folders" in doc
                            else (doc["folder"] if "folder" in doc else DEFAULT_FOLDERS)),
        "ocr": bool(doc.get("ocr", DEFAULTS["ocr"])),
        "ocr_languages": languages,
        "collections": _collections(doc.get("collections")),
    }
    for name in _RANGES:
        out[name] = _number(doc, name)
    return out


MAX_FOLDERS = 20


def _folders(value) -> list:
    """Validated folders to index: a list of paths, or one comma-separated string (the legacy `folder`)."""
    if isinstance(value, str):
        entries = re.split(r"[,\n]", value)
    elif isinstance(value, (list, tuple)):
        entries = list(value)
    else:
        entries = []
    out = []
    for entry in entries:
        clean = str(entry or "").strip()
        if clean and clean not in out and len(clean) <= 400:
            out.append(clean)
    return out[:MAX_FOLDERS]


def _collections(value) -> dict:
    """Validated {"name": {"enabled": bool}}; a malformed entry is dropped, never a reason to refuse a save."""
    out = {}
    if not isinstance(value, dict):
        return out
    for name, entry in value.items():
        clean = str(name or "").strip()
        if not COLLECTION_NAME.match(clean):
            continue
        enabled = entry.get("enabled", True) if isinstance(entry, dict) else bool(entry)
        out[clean] = {"enabled": bool(enabled)}
    return out


def disabled_collections(doc) -> frozenset:
    """The collections retrieval must skip; an unlisted collection counts as enabled."""
    entries = doc.get("collections") if isinstance(doc, dict) else None
    if not isinstance(entries, dict):
        return frozenset()
    return frozenset(str(name) for name, entry in entries.items()
                     if isinstance(entry, dict) and entry.get("enabled") is False)


def collection_enabled(doc, name) -> bool:
    return str(name) not in disabled_collections(doc)


def current(root=None) -> dict:
    """The effective config; a torn or unreadable section keeps serving the last good document."""
    root = ROOT if root is None else Path(root)
    with _lock:
        sig = (str(root), config.settings_mtime(root))
        if sig == _cache["sig"] and _cache["doc"] is not None:
            return _cache["doc"]
        try:
            raw = config.read_section(SECTION, root)
            doc = normalize(raw if raw is not None else DEFAULTS)
            _cache["sig"], _cache["doc"] = sig, doc
        except Exception as error:                    # a torn file: keep serving what worked
            print(f"[knowledge] config unreadable, keeping last good: {type(error).__name__}: {error}")
    return _cache["doc"] if _cache["doc"] is not None else dict(DEFAULTS)


def save(doc, root=None) -> dict:
    """Validate and write settings.json → knowledge; the file's other sections are kept as they are."""
    root = ROOT if root is None else Path(root)
    clean = normalize(doc)
    config.write_section(SECTION, clean, root)
    with _lock:
        _cache["sig"] = None
    return current(root)


def index_dir(root=None, doc=None) -> Path:
    """Where the index files live (index.json, vectors.f32): data/rag/ under the project root.

    An install from before the rename still keeps its documents in data/knowledge/: that folder is moved to
    data/rag/ once, here, so nothing is lost and no config edit is needed.
    """
    root = (ROOT if root is None else Path(root)).resolve()
    return _migrated_folder(root)


def upload_dir(root=None, doc=None) -> Path:
    """Where the files added from the page go: data/rag/inbox/."""
    return index_dir(root, doc) / "inbox"


def named_paths(root=None, doc=None) -> list:
    """The folders the person named, resolved: an absolute path, or a relative one from the project root."""
    root = (ROOT if root is None else Path(root)).resolve()
    doc = current(root) if doc is None else doc
    out = []
    for value in doc.get("folders") or []:
        target = Path(str(value)).expanduser()
        out.append((target if target.is_absolute() else (root / target)).resolve())
    return out


def root_paths(root=None, doc=None) -> list:
    """The folders read in place: the named ones, then the upload inbox — so an upload is indexed without
    naming any folder at all."""
    root = (ROOT if root is None else Path(root)).resolve()
    doc = current(root) if doc is None else doc
    out = named_paths(root, doc)
    uploads = upload_dir(root, doc).resolve()
    if uploads not in out:
        out.append(uploads)
    return out


def _migrated_folder(root: Path) -> Path:
    """data/rag/, first moving a pre-rename data/rag/ there; a failed move keeps the old folder in use."""
    folder = root / "data" / "rag"
    legacy = root / "data" / "knowledge"
    if folder.exists() or not legacy.exists():
        return folder
    try:
        legacy.rename(folder)
    except OSError as error:
        print(f"[knowledge] could not move {legacy} to {folder}: {type(error).__name__}: {error}")
        return legacy
    print(f"[knowledge] documents moved to {folder}")
    return folder


def checks(root=None):
    """[(level, name, detail)] one pre-flight row: off, or how many documents are indexed and where they live."""
    root = ROOT if root is None else Path(root)
    try:
        doc = current(root)
    except Exception as error:
        return [("warn", "documents", f"could not read settings.json → knowledge ({type(error).__name__})")]
    if not doc.get("enabled"):
        return [("ok", "documents", "knowledge base off (settings.json → knowledge)")]
    folder = index_dir(root, doc)
    missing = [str(path) for path in named_paths(root, doc) if not path.is_dir()]
    try:
        state = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        documents = len(state.get("documents") or [])
        chunks = len(state.get("chunks") or [])
    except (OSError, ValueError):
        return [("warn", "documents", f"enabled but not indexed yet: name the folders she should read "
                                       f"(settings.json → knowledge → folders) or upload files, then press "
                                       f"Reindex now")]
    level = "ok" if documents else "warn"
    detail = f"{documents} document(s), {chunks} chunk(s) from {len(doc['folders'])} folder(s)"
    if missing:
        detail += "; not found: " + ", ".join(missing[:3])
    if doc.get("ocr") and not ocr_module.available():
        detail += "; OCR not installed, scanned PDFs stay unread"
    return [(level, "documents", detail if documents else detail + " — nothing indexed yet")]
