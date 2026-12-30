"""Avatar model inspection: what a Live2D or VRM model file offers, and the checks run on load."""

import json
import struct
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import BaseModel

from content.schemas import EmotionSet, Issue, _asset_path

@dataclass
class ModelInfo:
    """What an avatar's model offers. motions are "Group:index", or a VRM's .vrma files; labels give each one's file name."""
    expressions: list[str]
    motions: list[str]
    labels: dict[str, str]
    idle: str | None  # motion group played at rest
    lipsync: list[str]  # parameters the voice opens the mouth with
    issues: list[tuple[str, str, str]]  # (field, message, level)


def _model_file(folder: Path, base: Path, ref) -> Path | None:
    """A file a model references, relative to the model file's own folder, if it stays in the item's folder."""
    if not isinstance(ref, str) or not ref:
        return None
    try:
        path = (base / _asset_path(ref)).resolve()
    except ValueError:
        return None
    return path if path.is_relative_to(folder.resolve()) and path.is_file() else None


def inspect_live2d(folder: Path, rel: str) -> ModelInfo:
    """Cubism 3+ (.model3.json). Missing moc or textures: the model cannot be drawn (errors);
    any other missing piece is a warning, and the scene completes it."""
    info = ModelInfo([], [], {}, None, [], [])
    err = lambda f, m: info.issues.append((f"model.{f}", m, "error"))  # noqa: E731
    warn = lambda f, m: info.issues.append((f"model.{f}", m, "warning"))  # noqa: E731
    path = folder / rel
    if not rel.endswith(".model3.json"):
        err("(file)", "a Live2D model must be a .model3.json file (Cubism 3 or later)")
        return info
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        err("(file)", f"file not found: {rel}")
        return info
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        err("(file)", "not a readable JSON file")
        return info
    refs = data.get("FileReferences") if isinstance(data, dict) else None
    if not isinstance(refs, dict):
        err("FileReferences", "missing: this is not a Live2D model file")
        return info
    base = path.parent
    if not _model_file(folder, base, refs.get("Moc")):
        err("FileReferences.Moc", "the .moc3 file is missing")
    textures = refs.get("Textures")
    if not isinstance(textures, list) or not textures:
        err("FileReferences.Textures", "no textures listed")
    for i, tex in enumerate(textures if isinstance(textures, list) else []):
        if not _model_file(folder, base, tex):
            err(f"FileReferences.Textures.{i}", "texture file missing")
    for key in ("Physics", "Pose", "DisplayInfo"):
        if refs.get(key) and not _model_file(folder, base, refs[key]):
            warn(f"FileReferences.{key}", "file missing: ignored")
    expressions = refs.get("Expressions")
    for i, e in enumerate(expressions if isinstance(expressions, list) else []):
        name = e.get("Name") if isinstance(e, dict) else None
        if not isinstance(name, str) or not _model_file(folder, base, e.get("File")):
            warn(f"FileReferences.Expressions.{i}", "expression file missing: ignored")
        else:
            info.expressions.append(name)
    motions = refs.get("Motions")
    for group, items in (motions.items() if isinstance(motions, dict) else []):
        for i, m in enumerate(items if isinstance(items, list) else []):
            file = m.get("File") if isinstance(m, dict) else None
            if not _model_file(folder, base, file):
                warn(f"FileReferences.Motions.{group}.{i}", "motion file missing: ignored")
                continue
            info.motions.append(f"{group}:{i}")
            info.labels[f"{group}:{i}"] = PurePosixPath(file).name.removesuffix(".motion3.json")
            if info.idle is None and "idle" in group.lower():
                info.idle = group
    groups = data.get("Groups")
    info.lipsync = next((g["Ids"] for g in (groups if isinstance(groups, list) else [])
                         if isinstance(g, dict) and g.get("Name") == "LipSync" and isinstance(g.get("Ids"), list)
                         and all(isinstance(i, str) for i in g["Ids"])), [])
    if not info.expressions:
        warn("FileReferences.Expressions", "no expressions: faces are drawn by the app")
    if info.idle is None:
        warn("FileReferences.Motions", "no idle motion: breathing and blinking only")
    if not info.lipsync:
        warn("Groups", "no LipSync group: the mouth moves through ParamMouthOpenY, if the model has it")
    return info


# VRM 0.x preset names, as three-vrm exposes them (the VRM 1.0 names).
VRM0_PRESETS = {"joy": "happy", "sorrow": "sad", "fun": "relaxed", "a": "aa", "i": "ih", "u": "ou", "e": "ee", "o": "oh",
                "blink_l": "blinkLeft", "blink_r": "blinkRight", "lookup": "lookUp", "lookdown": "lookDown",
                "lookleft": "lookLeft", "lookright": "lookRight"}
VRM_MECHANICS = {"aa", "ih", "ou", "ee", "oh", "blink", "blinkLeft", "blinkRight", "lookUp", "lookDown", "lookLeft", "lookRight"}


def _glb_json(path: Path) -> dict:
    """The JSON chunk of a glTF binary; ValueError if it is not one."""
    with path.open("rb") as f:
        try:
            magic, version, _, size, kind = struct.unpack("<4sIIII", f.read(20))
        except struct.error:
            raise ValueError from None
        if magic != b"glTF" or version != 2 or kind != 0x4E4F534A or size > 64 * 1024 * 1024:
            raise ValueError
        data = json.loads(f.read(size))  # JSONDecodeError and UnicodeDecodeError are ValueErrors
    if not isinstance(data, dict):
        raise ValueError
    return data


def is_animation(path: Path) -> bool:
    """A .vrma that moves a body: the VRMC_vrm_animation extension with its hips, and an animation."""
    try:
        data = _glb_json(path)
        hips = data["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"]["hips"]["node"]
        return isinstance(hips, int) and bool(data["animations"][0]["channels"])
    except (OSError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        return False


def inspect_vrm(folder: Path, rel: str) -> ModelInfo:
    """A .vrm is a glTF binary: only its JSON chunk is read. VRM 1.0 (VRMC_vrm) and 0.x (VRM).
    A VRM holds no motion: they are the .vrma files put beside it. Without any, the page computes them."""
    info = ModelInfo([], [], {}, None, [], [])
    path = folder / rel
    try:
        data = _glb_json(path)
    except FileNotFoundError:
        info.issues.append(("model.(file)", f"file not found: {rel}", "error"))
        return info
    except (OSError, ValueError):
        info.issues.append(("model.(file)", "not a VRM file (glTF binary)", "error"))
        return info
    ext = data.get("extensions")
    ext = ext if isinstance(ext, dict) else {}
    names = []
    if isinstance(v1 := ext.get("VRMC_vrm"), dict):
        expr = v1.get("expressions") if isinstance(v1.get("expressions"), dict) else {}
        for group in ("preset", "custom"):
            names += list(expr.get(group) or {}) if isinstance(expr.get(group), dict) else []
    elif isinstance(v0 := ext.get("VRM"), dict):
        master = v0.get("blendShapeMaster") if isinstance(v0.get("blendShapeMaster"), dict) else {}
        for g in master.get("blendShapeGroups") or [] if isinstance(master.get("blendShapeGroups"), list) else []:
            if isinstance(g, dict):
                preset = str(g.get("presetName") or "unknown").lower()
                names.append(VRM0_PRESETS.get(preset, preset) if preset != "unknown" else str(g.get("name") or ""))
    else:
        info.issues.append(("model.extensions", "no VRM data: this is a plain glTF model", "error"))
        return info
    names = [n for n in dict.fromkeys(names) if isinstance(n, str) and n]
    info.expressions = [n for n in names if n not in VRM_MECHANICS]
    info.lipsync = ["aa"] if "aa" in names else []
    for file in sorted(folder.rglob("*")):
        if file.suffix.lower() != ".vrma":
            continue
        name = file.relative_to(folder).as_posix()
        if is_animation(file):
            info.motions.append(name)
            info.labels[name] = file.stem
        else:
            info.issues.append((f"animations.{name}", "not a VRM animation: ignored", "warning"))
    if not info.expressions:
        info.issues.append(("model.expressions", "no expressions: faces are drawn by the app", "warning"))
    if not info.lipsync:
        info.issues.append(("model.expressions.aa", "no 'aa' mouth shape: the mouth does not move", "warning"))
    if "blink" not in names:
        info.issues.append(("model.expressions.blink", "no 'blink': the avatar does not blink", "warning"))
    return info


def inspect_avatar(folder: Path, avatar) -> ModelInfo:
    if not avatar.model:
        return ModelInfo([], [], {}, None, [], [])
    return (inspect_vrm if avatar.type == "vrm" else inspect_live2d)(folder, avatar.model)


def check_avatars(root: Path, avatars: dict[str, BaseModel], emotions: EmotionSet | None) -> list[Issue]:
    """A model that cannot be drawn is an error and the item is dropped (the scene falls back);
    a missing expression, motion or file is a warning."""
    issues, known = [], {n for e in emotions.emotions for n in (e.id, *e.also)} if emotions else set()
    for avatar_id, avatar in list(avatars.items()):
        file = str(root / "avatars" / f"{avatar_id}.json")
        info = inspect_avatar(root / "avatars" / avatar_id, avatar)
        issues += [Issue(file, f, m, level) for f, m, level in info.issues]
        if any(level == "error" for *_, level in info.issues):
            del avatars[avatar_id]
            continue
        for field, names in (("expressions", info.expressions), ("motions", info.motions)):
            for emotion, name in getattr(avatar, field).items():
                if known and emotion not in known:
                    issues.append(Issue(file, f"{field}.{emotion}", f"unknown emotion '{emotion}'", "warning"))
                elif name and name not in names:
                    issues.append(Issue(file, f"{field}.{emotion}", f"the model has no '{name}': matched automatically", "warning"))
        if avatar.idle and avatar.idle not in info.motions:
            issues.append(Issue(file, "idle", f"the model has no '{avatar.idle}': chosen automatically", "warning"))
    return issues
