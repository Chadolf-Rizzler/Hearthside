"""Avatars: emotion mapping, the scene's view of an avatar, import and removal.

The page draws; the engine says what the model offers (content.inspect_avatar), which expression
and motion each emotion uses, and keeps the files. Import is a trust boundary like a pack's."""

import json
import re
import secrets
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from core.atomic import atomic_write
from content.inspection import ModelInfo, inspect_avatar, is_animation
from content.loader import Content
from content.schemas import Avatar, EmotionSet, Issue
from content.packs import ASSET_SUFFIXES, MAX_ENTRY, MAX_PACK, UNREADABLE, PackError, _issues, open_zip, read_entry

ANIMATIONS = "animations"  # in a VRM's folder: the .vrma files the person adds
MAX_ANIMATION = 32 * 1024 * 1024
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _match(words: list[str], names: list[str], labels: dict[str, str]) -> str | None:
    """The first name equal to one of the words, else the first containing one (case ignored)."""
    texts = {n: f"{n} {labels.get(n, '')}".lower() for n in names}
    for exact in (True, False):
        for w in words:
            for n, text in texts.items():
                if (n.lower() == w) if exact else (len(w) >= 3 and w in text):
                    return n
    return None


def resolve(names: list[str], manual: dict[str, str], emotions: EmotionSet,
            labels: dict[str, str] | None = None) -> dict[str, dict]:
    """emotion -> {"name": model name or None, "from": "manual" | "auto" | "none"}. None: the face is drawn."""
    out = {}
    for e in emotions.emotions:
        if e.id in manual and (manual[e.id] == "" or manual[e.id] in names):
            out[e.id] = {"name": manual[e.id] or None, "from": "manual"}
        else:
            name = _match([e.id, *(w.lower() for w in e.words)], names, labels or {})
            out[e.id] = {"name": name, "from": "auto" if name else "none"}
    return out


def _idle(avatar: Avatar, info: ModelInfo, motions: dict[str, dict]) -> str | None:
    """The animation a VRM plays at rest: the one chosen, else one called idle, else the first no emotion uses."""
    if avatar.type != "vrm" or avatar.idle == "":
        return None
    if avatar.idle in info.motions:
        return avatar.idle
    used = {m["name"] for m in motions.values()}
    called_idle = [n for n in info.motions if "idle" in info.labels[n].lower()]
    unused = [n for n in info.motions if n not in used]
    return next(iter(called_idle + unused), None)


def describe(content: Content, avatar_id: str) -> dict:
    """What the page needs to draw an avatar. An unknown or invalid id gives the fallback ("No avatar")."""
    if avatar_id not in content.items.get("avatars", {}):
        avatar_id = "default"
    avatar: Avatar = content.get("avatars", avatar_id)
    emotions: EmotionSet = content.get("emotions")
    folder = content.content_dir / "avatars" / avatar_id
    info = inspect_avatar(folder, avatar) if avatar_id in content.items.get("avatars", {}) else ModelInfo([], [], {}, None, [], [])
    model = content.asset("avatars", avatar_id, avatar.model) if avatar.model else None
    file = str(content.content_dir / "avatars" / f"{avatar_id}.json")
    motions = resolve(info.motions, avatar.motions, emotions, info.labels)
    clips = {n: folder / n for n in info.motions} if avatar.type == "vrm" else {}
    return {
        "id": avatar_id, "name": avatar.name, "type": avatar.type,
        "model": f"/api/avatars/{avatar_id}/files/{avatar.model}?v={model.stat().st_mtime_ns}" if model else "",
        "expressions": info.expressions, "motions": info.motions, "labels": info.labels,
        "idle": info.idle or _idle(avatar, info, motions), "lipsync": info.lipsync,
        "animations": {n: f"/api/avatars/{avatar_id}/files/{quote(n)}?v={p.stat().st_mtime_ns}" for n, p in clips.items()},
        "manual": {"expressions": avatar.expressions, "motions": avatar.motions, "idle": avatar.idle},
        "mapping": {"expressions": resolve(info.expressions, avatar.expressions, emotions),
                    "motions": motions},
        "faces": {e.id: e.face for e in emotions.emotions if e.face},
        "poses": {e.id: e.like for e in emotions.emotions if e.like},
        "issues": [i for i in content.issue_list() if i["file"] == file],
    }


def _slug(name: str) -> str:
    stem = PurePosixPath(name).name.split(".")[0]
    return re.sub(r"[^a-z0-9_-]+", "-", stem.lower()).strip("-")[:60] or "avatar"


def _read_zip(data: bytes) -> tuple[dict[str, bytes], list[str]]:
    """Every usable file, and the names skipped (system files, editor files, unknown types)."""
    zf, entries = open_zip(data, "(upload)")
    files, skipped, total = {}, [], 0
    for info in entries:
        name = info.filename
        parts = name.split("/")
        if "\\" in name or ":" in name or name.startswith("/") or ".." in parts:
            raise _issues([Issue(name, "(path)", "unsafe path")])
        if any(p.startswith(".") or p == "__MACOSX" for p in parts):
            continue  # .DS_Store, macOS resource forks
        if PurePosixPath(name).suffix.lower() not in ASSET_SUFFIXES:
            skipped.append(name)
            continue
        if (blob := read_entry(zf, info)) is None:
            raise _issues([Issue(name, "(file)", UNREADABLE)])
        total += len(blob)
        if len(blob) > MAX_ENTRY or total > MAX_PACK:
            raise _issues([Issue(name, "(file)", "too large")])
        files[name] = blob
    return files, skipped


def import_avatar(content: Content, data: bytes, filename: str, overwrite: bool = False) -> dict:
    """A .vrm file, or a zip of a Live2D model folder (or holding a .vrm). Written only if the model can be
    drawn; a model with missing expressions or motions is imported, with warnings. Replacing keeps nothing
    of the old model, except the animations the person added to a VRM."""
    if data[:4] == b"glTF":
        if len(data) > MAX_ENTRY:
            raise _issues([Issue("(upload)", "(file)", "too large")])
        files, skipped = {f"{_slug(filename)}.vrm": data}, []
    else:
        files, skipped = _read_zip(data)
    by_depth = lambda n: (n.count("/"), n)  # noqa: E731  the outermost model wins
    models = sorted((n for n in files if n.endswith(".model3.json")), key=by_depth)
    kind = "live2d"
    if not models and (models := sorted((n for n in files if n.lower().endswith(".vrm")), key=by_depth)):
        kind = "vrm"
    if not models:
        old = any(n.endswith("model.json") or n.endswith(".moc") for n in files)
        raise _issues([Issue("(upload)", "(file)", "Cubism 2 models are not supported: use a Cubism 3 or later model"
                             if old else "no .model3.json or .vrm file in this upload")])
    prefix = str(PurePosixPath(models[0]).parent)
    prefix = "" if prefix == "." else prefix + "/"
    files = {n.removeprefix(prefix): b for n, b in files.items() if n.startswith(prefix)}
    avatar_id = _slug(filename) if filename else _slug(models[0])
    item = content.content_dir / "avatars" / f"{avatar_id}.json"
    if item.exists() and not overwrite:
        raise PackError(409, {"conflicts": [avatar_id]})

    folder = content.content_dir / "avatars" / avatar_id
    staging = folder.with_name(f".import-{avatar_id}-{secrets.token_hex(4)}")
    avatar = Avatar(name=PurePosixPath(filename).stem or avatar_id, type=kind, model=models[0].removeprefix(prefix))
    try:
        for name, blob in files.items():
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            (staging / name).write_bytes(blob)
        info = inspect_avatar(staging, avatar)
        if errors := [Issue(f"(upload) {avatar.model}", f, m) for f, m, level in info.issues if level == "error"]:
            raise _issues(errors)
        for path in (folder / ANIMATIONS).glob("*.vrma") if kind == "vrm" else ():
            if not (staging / ANIMATIONS / path.name).exists():
                (staging / ANIMATIONS).mkdir(exist_ok=True)
                shutil.copyfile(path, staging / ANIMATIONS / path.name)
        old = folder.with_name(f".old-{avatar_id}-{secrets.token_hex(4)}")
        if folder.exists():
            folder.rename(old)  # Windows: fails while one of its files is open; nothing has changed yet
        try:
            staging.rename(folder)
        except OSError:
            if old.exists():
                old.rename(folder)  # the old avatar back where it was
            raise
        shutil.rmtree(old, ignore_errors=True)
        atomic_write(item, avatar.model_dump_json(indent=2, exclude_defaults=True, include={"name", "type", "model"}))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    content.reload()
    return {"id": avatar_id, "skipped": skipped,
            "issues": [i for i in content.issue_list() if i["file"] == str(item)]}


def user_item(content: Content, avatar_id: str) -> Path | None:
    """The user's own avatar file, if `avatar_id` names one (never a path)."""
    item = content.content_dir / "avatars" / f"{avatar_id}.json"
    return item if ID.match(avatar_id) and item.is_file() else None


def remove_avatar(content: Content, avatar_id: str) -> bool:
    item = user_item(content, avatar_id)
    if not item or avatar_id == "default":  # the built-in one stays: the scene falls back to it
        return False
    item.unlink()
    shutil.rmtree(item.with_suffix(""), ignore_errors=True)
    content.reload()
    return True


def save_mapping(content: Content, avatar_id: str, expressions: dict[str, str], motions: dict[str, str],
                 idle: str | None = None) -> bool:
    """Replaces the manual corrections, keeping every other field of the file as it is."""
    item = user_item(content, avatar_id)
    if not item or avatar_id not in content.items.get("avatars", {}):
        return False
    data = json.loads(item.read_text(encoding="utf-8"))
    data.update(expressions=expressions, motions=motions, idle=idle)
    Avatar.model_validate(data)  # raises ValidationError on a bad emotion id
    atomic_write(item, json.dumps(data, ensure_ascii=False, indent=2))
    content.reload()
    return True


def add_animation(content: Content, avatar_id: str, filename: str, data: bytes) -> str | None:
    """A .vrma put beside the person's VRM; the same name replaces. None: not a VRM of theirs, or not an animation."""
    item = user_item(content, avatar_id)
    avatar = content.items.get("avatars", {}).get(avatar_id)
    if not item or not avatar or avatar.type != "vrm" or not avatar.model or not filename.lower().endswith(".vrma"):
        return None
    stem = re.sub(r"[^\w-]+", "-", PurePosixPath(filename.replace("\\", "/")).stem).strip("-_")[:60] or "animation"
    path = item.with_suffix("") / ANIMATIONS / f"{stem}.vrma"
    staging = path.with_name(f".{secrets.token_hex(4)}.tmp")
    try:
        atomic_write(staging, data)
        if not is_animation(staging):
            return None
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
    content.reload()
    return stem


def remove_animation(content: Content, avatar_id: str, name: str) -> bool:
    """`name`: one of describe()'s animations. The choices that named it go back to automatic."""
    item = user_item(content, avatar_id)
    if not item or name not in describe(content, avatar_id)["animations"]:
        return False
    (item.with_suffix("") / name).unlink()
    avatar: Avatar = content.items["avatars"][avatar_id]
    return save_mapping(content, avatar_id, avatar.expressions, {e: n for e, n in avatar.motions.items() if n != name},
                        None if avatar.idle == name else avatar.idle)
