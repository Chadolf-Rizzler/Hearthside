"""The document knowledge base's config: settings.json → knowledge, read mtime-gated like the tool layer.

Two switches matter and both ship off: `enabled` (index documents and let her answer from them) and
`send_to_remote_llm` (retrieved excerpts may go to a non-local model server). The folder defaults to
`data/rag/` and is git-ignored with the rest of data/.

A document's top folder under `inbox/` is its *collection* (`inbox/recipes/x.md` → `recipes`, a file at the root →
`general`), and `collections` holds a switch per collection: a collection switched off is still indexed but never
retrieved from. OCR ships on: it only runs on PDF pages without a text layer, and stays a no-op when the system's
poppler/tesseract are not installed.
"""


from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit

from hearthside import config, paths

from . import ocr as ocr_module

ROOT = paths.ROOT
SECTION = "knowledge"          # settings.json → knowledge

# A model server on one of these hosts never leaves the machine.
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0", "[::1]"})

DEFAULTS = {
    "enabled": False,
    "send_to_remote_llm": False,
    "folder": "",              # "" = <root>/data/rag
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
_remote_cache = {"sig": None, "value": False}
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
        "send_to_remote_llm": bool(doc.get("send_to_remote_llm")),
        "folder": str(doc.get("folder") or "").strip(),
        "ocr": bool(doc.get("ocr", DEFAULTS["ocr"])),
        "ocr_languages": languages,
        "collections": _collections(doc.get("collections")),
    }
    for name in _RANGES:
        out[name] = _number(doc, name)
    return out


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


def folder_path(root=None, doc=None) -> Path:
    """Where the documents live: `folder` (a relative path from the project root), else data/rag.

    An install from before the rename still keeps its documents in data/rag/: that folder is moved to
    data/rag/ once, here, so nothing is lost and no config edit is needed.
    """
    root = (ROOT if root is None else Path(root)).resolve()
    doc = current(root) if doc is None else doc
    value = str(doc.get("folder") or "").strip()
    if not value:
        return _migrated_folder(root)
    target = Path(value).expanduser()
    return target if target.is_absolute() else (root / target)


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


def remote_llm(root=None) -> bool:
    """True when any configured model-server address is not on this machine (excerpts would leave it)."""
    root = ROOT if root is None else Path(root)
    with _lock:
        signature = (str(root), config.settings_mtime(root))
        if _remote_cache["sig"] == signature:
            return _remote_cache["value"]
    value = _remote_llm(root)
    with _lock:
        _remote_cache["sig"], _remote_cache["value"] = signature, value
    return value


def _remote_llm(root) -> bool:
    try:
        doc = config.read_section("llm", root) or {}
    except (OSError, ValueError):
        return False
    bases = [doc.get("base_url")]
    providers = doc.get("providers") if isinstance(doc.get("providers"), dict) else {}
    bases.extend(entry.get("base_url") for entry in providers.values() if isinstance(entry, dict))
    for base in bases:
        host = (urlsplit(str(base or "")).hostname or "").lower()
        if host and host not in LOOPBACK:
            return True
    return False


def checks(root=None):
    """[(level, name, detail)] one pre-flight row: off, or how many documents are indexed and where they live."""
    root = ROOT if root is None else Path(root)
    try:
        doc = current(root)
    except Exception as error:
        return [("warn", "documents", f"could not read settings.json → knowledge ({type(error).__name__})")]
    if not doc.get("enabled"):
        return [("ok", "documents", "knowledge base off (settings.json → knowledge)")]
    folder = folder_path(root, doc)
    try:
        state = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        documents = len(state.get("documents") or [])
        chunks = len(state.get("chunks") or [])
    except (OSError, ValueError):
        return [("warn", "documents", f"enabled but not indexed yet: put files in {folder / 'inbox'} "
                                       "or upload them from Settings, then press Reindex now")]
    level = "ok" if documents else "warn"
    detail = f"{documents} document(s), {chunks} chunk(s) in {folder}"
    if doc.get("ocr") and not ocr_module.available():
        detail += "; OCR not installed, scanned PDFs stay unread"
    if remote_llm(root) and not doc.get("send_to_remote_llm"):
        detail += "; excerpts are not sent to the remote model server (off)"
    return [(level, "documents", detail if documents else detail + " — nothing indexed yet")]
