"""The reminders file: one JSON document under data/, replaced in a single atomic step (never half-written), the
way memory/store.py keeps its snapshots. A torn file is reported and read as empty instead of stopping the brain.
"""


from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path

RELATIVE = ("data", "scheduler", "reminders.json")

EMPTY = {"version": 1, "reminders": [], "pending": [], "missed": [], "fired": [], "last": None}

_LISTS = ("reminders", "pending", "missed", "fired")


def path(root) -> Path:
    """Where the file lives, built with pathlib so no separator is ever written by hand."""
    return Path(root).joinpath(*RELATIVE)


def read(root) -> dict:
    """The document as it was saved; a missing file is an empty document, a torn one is reported and dropped."""
    target = path(root)
    try:
        text = target.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return copy.deepcopy(EMPTY)
    except OSError as error:
        print(f"[scheduler] could not read {target}: {error}")
        return copy.deepcopy(EMPTY)
    try:
        doc = json.loads(text)
    except ValueError as error:
        print(f"[scheduler] {target} is not valid JSON ({error}); starting with no reminders")
        return copy.deepcopy(EMPTY)
    if not isinstance(doc, dict):
        return copy.deepcopy(EMPTY)
    out = copy.deepcopy(EMPTY)
    for key in _LISTS:
        if isinstance(doc.get(key), list):
            out[key] = [row for row in doc[key] if isinstance(row, dict)]
    if isinstance(doc.get("last"), dict):
        out["last"] = doc["last"]
    return out


def write(root, doc) -> None:
    """Durable replacement: write beside the target, fsync, rename; a reader never sees a partial file."""
    target = path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, ensure_ascii=False, indent=2)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=target.name + ".",
                                         suffix=".tmp", delete=False) as handle:
            temporary = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
