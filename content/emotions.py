"""The emotion set edited on the page: user-content/emotions/default.json and its sound effects.

The file is changed key by key, so that what the page does not show (words, face, also) stays as written.
A sound's file name is made here: never the one the page sends."""

import json
import re
from pathlib import Path, PurePosixPath

from core.atomic import atomic_write, quarantine
from content.loader import Content
from content.schemas import EmotionSet

SOUND_SUFFIXES = {".wav", ".mp3", ".ogg", ".flac"}
MAX_SOUND = 5 * 1024 * 1024
SOUND_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")


def _read(content: Content) -> dict:
    """The person's file, or the built-in one when theirs is missing or invalid."""
    root = content.content_dir if "default" in content.items["emotions"] else content.defaults_dir
    return json.loads((root / "emotions" / "default.json").read_text(encoding="utf-8"))


def _write(content: Content, data: dict) -> None:
    EmotionSet.model_validate(data)  # raises ValidationError: nothing is written
    path = content.content_dir / "emotions" / "default.json"
    if path.exists() and "default" not in content.items["emotions"]:  # a typo in it: kept aside, not lost
        quarantine(path)
        if path.exists():
            raise OSError("cannot keep the invalid file aside")
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
    content.reload()


def save_emotions(content: Content, rows: list[dict]) -> None:
    """`rows`: id, description and, for an emotion the person made, the built-in one it looks `like`."""
    data = _read(content)
    old = {e["id"]: e for e in data["emotions"]}
    now = {e.id: e.like for e in content.get("emotions").emotions}
    kept = []
    for row in rows:
        entry, like = {**old.get(row["id"], {}), "id": row["id"], "description": row["description"]}, row["like"]
        if like and like != now.get(row["id"]):  # another look: the words and the face come from it (loader.fill_emotions)
            for key in ("words", "face", "expression"):
                entry.pop(key, None)
        if like:
            entry["like"] = like
        kept.append(entry)
    _write(content, {**data, "emotions": kept})


def _set_sound(content: Content, name: str, rel: str | None) -> None:
    """`rel` None: the sound has no recording any more; one the person added goes away."""
    data = _read(content)
    sounds = data.setdefault("sounds", {})
    old = sounds.get(name, "")
    if rel is None and name not in content.defaults["emotions"]["default"].sounds:
        sounds.pop(name, None)
    else:
        sounds[name] = rel or ""
    _write(content, data)
    if old not in sounds.values() and (path := content.asset("emotions", "default", old)):
        path.unlink()


def save_sound(content: Content, name: str, file: str, body: bytes) -> bool:
    """False: not a name or a type the app takes."""
    suffix = PurePosixPath(file).suffix.lower()
    if not SOUND_NAME.fullmatch(name) or suffix not in SOUND_SUFFIXES or not body:
        return False
    atomic_write(content.content_dir / "emotions" / "default" / f"{name}{suffix}", body)
    _set_sound(content, name, f"{name}{suffix}")
    return True


def remove_sound(content: Content, name: str) -> bool:
    if name not in content.get("emotions").sounds:
        return False
    _set_sound(content, name, None)
    return True


def sound_path(content: Content, name: str) -> Path | None:
    return content.asset("emotions", "default", content.get("emotions").sounds.get(name, ""))
