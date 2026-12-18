"""User-editable content: schemas, validation, fallback to built-in defaults, hot reload.

Each item is one file in content/<category>/; its id is the file name without extension.
An invalid or missing item never raises: get() falls back to the shipped defaults.
"""

import asyncio
import json
import logging
import re
import shutil
import struct
import wave
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

log = logging.getLogger(__name__)

DEFAULTS_DIR = Path(__file__).parent / "defaults"
REFERENCE_LANGUAGE = "en"

NonEmpty = Annotated[str, Field(min_length=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in a field name is reported, not ignored

    def assets(self) -> dict[str, str]:
        """Field -> file the item references, relative to its own folder content/<category>/<id>/."""
        return {}


def _asset_path(v: str) -> str:
    p = PurePosixPath(v)
    if v and (p.is_absolute() or ".." in p.parts or "\\" in v or ":" in v):
        raise ValueError("must be a file inside the item's own folder (<category>/<id>/)")
    return v


Asset = Annotated[str, AfterValidator(_asset_path)]

# Style values reach the page as CSS custom properties: no url(), quotes or other punctuation,
# so a shared style can neither load remote resources nor break out of its value.
CSS_FUNCTIONS = {"rgb", "rgba", "hsl", "hsla", "oklch", "oklab", "calc", "var", "min", "max", "clamp",
                 "color-mix", "linear-gradient", "radial-gradient"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _css_value(v: str) -> str:
    if not re.fullmatch(r"[\w\s#.,%()/+*-]*", v):
        raise ValueError("only letters, digits, spaces and # . , % ( ) / + * - are allowed")
    for fn in re.findall(r"([\w-]+)\s*\(", v):
        if fn.lower() not in CSS_FUNCTIONS:
            raise ValueError(f"CSS function '{fn}' is not allowed")
    return v


def _font_value(v: str) -> str:
    if not re.fullmatch(r"""[\w\s,'"-]*""", v):
        raise ValueError("a font list: names, spaces, commas, quotes and dashes only")
    return v


CssKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]*$")]
CssValue = Annotated[str, AfterValidator(_css_value)]
FontValue = Annotated[str, AfterValidator(_font_value)]


class Speech(Strict):
    instructions: NonEmpty
    style: str = ""
    phrases: dict[str, str] = {}


class Language(Strict):
    name: NonEmpty
    ui: dict[str, str]
    speech: Speech


# Lowercase so the model's tag `[joy]` matches it; see expression.py.
TagId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]*$")]


FaceChannel = Literal["smile", "eyes", "brows", "blush"]


class Emotion(Strict):
    id: TagId
    description: str = ""  # shown to the model next to the id
    expression: str | None = None  # a word to look for in an avatar's expression and motion names
    # Drawn on an avatar that has no expression for this emotion: -1..1 (eyes: -1 closed, 1 wide).
    face: dict[FaceChannel, Annotated[float, Field(ge=-1, le=1)]] = {}
    voice: str | None = None
    sound: str | None = None


class EmotionSet(Strict):
    emotions: Annotated[list[Emotion], Field(min_length=1)]
    registers: dict[str, list[str]] = {}
    sounds: dict[TagId, Asset] = {}  # empty file: declared, no recording yet

    def assets(self):
        return {f"sounds.{k}": v for k, v in self.sounds.items()}

    @model_validator(mode="after")
    def _check_references(self):
        ids = [e.id for e in self.emotions]
        for i, e in enumerate(self.emotions):
            if ids.index(e.id) != i:
                raise ValueError(f"emotions.{i}.id: duplicate emotion '{e.id}'")
            if e.sound and e.sound not in self.sounds:
                raise ValueError(f"emotions.{i}.sound: unknown sound '{e.sound}'")
        for reg, members in self.registers.items():
            for i, m in enumerate(members):
                if m not in ids:
                    raise ValueError(f"registers.{reg}.{i}: unknown emotion '{m}'")
        return self


class Personality(Strict):
    name: NonEmpty
    text: NonEmpty


class Level(Strict):
    """One relationship level. Reached when both counts are met (relationship.py)."""
    id: TagId
    name: Annotated[dict[str, NonEmpty], Field(min_length=1)]  # by interface language; "en" or the first otherwise
    messages: int = Field(ge=0)  # the person's messages counted
    days: int = Field(ge=0)  # distinct days of conversation
    tone: str = Field("", max_length=4000)  # how she talks at this level: tone only, never her limits


class Relationship(Strict):
    name: NonEmpty
    levels: Annotated[list[Level], Field(min_length=1, max_length=20)]
    reaction: str = ""  # the avatar's emotion when a level is reached

    @model_validator(mode="after")
    def _check_levels(self):
        if self.levels[0].messages or self.levels[0].days:
            raise ValueError("levels.0: the first level must need 0 messages and 0 days")
        for i, (a, b) in enumerate(zip(self.levels, self.levels[1:]), 1):
            if b.messages < a.messages or b.days < a.days:
                raise ValueError(f"levels.{i}: needs fewer messages or days than the level before")
        if len({lv.id for lv in self.levels}) != len(self.levels):
            raise ValueError("levels: duplicate id")
        return self


class Style(Strict):
    name: NonEmpty
    layout: CssKey = "default"  # only "default" exists until the avatar scene lands
    colors: dict[CssKey, CssValue] = {}
    fonts: dict[CssKey, FontValue] = {}
    bubbles: dict[CssKey, CssValue] = {}
    subtitles: dict[CssKey, CssValue] = {}
    background: str = ""  # an image file in styles/<id>/, or a CSS value

    @model_validator(mode="after")
    def _check_background(self):
        try:
            (_asset_path if self.is_image() else _css_value)(self.background)
        except ValueError as e:
            raise ValueError(f"background: {e}") from None
        return self

    def is_image(self) -> bool:
        return PurePosixPath(self.background).suffix.lower() in IMAGE_SUFFIXES

    def assets(self):
        return {"background": self.background} if self.is_image() else {}


class Avatar(Strict):
    name: NonEmpty
    type: Literal["live2d", "vrm"]
    model: Asset = ""  # empty: no avatar on the scene
    # Manual corrections, emotion -> model expression / motion ("Group:index"); "" means none.
    # Emotions left out are matched automatically (avatar.py).
    expressions: dict[TagId, str] = {}
    motions: dict[TagId, str] = {}
    # check_avatars reports a missing model: it is an error there, not a warning.


def _wav(v: str) -> str:
    if not v.lower().endswith(".wav"):
        raise ValueError("must be a .wav file")
    return v


class Clip(Strict):
    """A reference recording and its exact transcript: the synthesizer imitates it."""
    audio: Annotated[Asset, AfterValidator(_wav)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Voice(Strict):
    name: NonEmpty
    reference: Clip | None = None  # None: no voice, the companion only writes
    per_emotion: dict[TagId, Clip] = {}  # an emotion without its own clip uses the reference

    def assets(self):
        clips = {"reference": self.reference, **{f"per_emotion.{k}": c for k, c in self.per_emotion.items()}}
        return {f"{k}.audio": c.audio for k, c in clips.items() if c}

    def clip(self, emotion: str) -> Clip | None:
        return self.per_emotion.get(emotion) or self.reference


# category -> (schema, file extension, id used when the requested one is unavailable)
CATEGORIES: dict[str, tuple[type[BaseModel], str, str]] = {
    "languages": (Language, ".json", REFERENCE_LANGUAGE),
    "emotions": (EmotionSet, ".json", "default"),
    "personalities": (Personality, ".md", "default"),
    "styles": (Style, ".json", "default"),
    "avatars": (Avatar, ".json", "default"),
    "voices": (Voice, ".json", "default"),
    "relationships": (Relationship, ".json", "default"),
}


@dataclass(frozen=True)
class Issue:
    file: str
    field: str
    message: str
    level: Literal["error", "warning"] = "error"


class ParseError(Exception):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field, self.message = field, message


FRONT_MATTER = re.compile(r"---\n(.*?)\n---[ \t]*(?:\n|$)(.*)", re.S)


def parse_markdown(text: str) -> dict:
    """Optional `---` block of `key: value` lines, then the body as `text`."""
    text = text.replace("\r\n", "\n")
    meta = {}
    if text.startswith("---"):
        m = FRONT_MATTER.match(text)
        if not m:
            raise ParseError("(front matter)", "missing closing '---' line")
        for n, line in enumerate(m.group(1).splitlines(), start=2):
            if not line.strip():
                continue
            key, colon, value = line.partition(":")
            if not colon or not key.strip():
                raise ParseError(f"(front matter, line {n})", "expected 'key: value'")
            meta[key.strip()] = value.strip()
        text = m.group(2)
    return {**meta, "text": text.strip()}


def read_item(path: Path, model: type[BaseModel], data: bytes | None = None) -> tuple[BaseModel | None, list[Issue]]:
    """Reads and validates one item file, or `data` reported under `path` (a pack entry)."""
    file = str(path)

    def fail(field: str, message: str):
        return None, [Issue(file, field, message)]

    try:
        raw = path.read_text(encoding="utf-8") if data is None else data.decode("utf-8")
        data = parse_markdown(raw) if path.suffix == ".md" else json.loads(raw)
        return model.model_validate(data), []
    except json.JSONDecodeError as e:
        return fail(f"(line {e.lineno}, column {e.colno})", f"invalid JSON: {e.msg}")
    except ParseError as e:
        return fail(e.field, e.message)
    except UnicodeDecodeError:
        return fail("(file)", "not valid UTF-8 text")
    except OSError as e:
        return fail("(file)", f"cannot read: {e.strerror}")
    except ValidationError as e:
        # Built from loc/msg only: str(e) would echo the file's input values back.
        return None, [
            Issue(file, ".".join(map(str, err["loc"])) or "(root)", err["msg"]) for err in e.errors()
        ]


def load_dir(root: Path, category: str) -> tuple[dict[str, BaseModel], list[Issue]]:
    model, suffix, _ = CATEGORIES[category]
    items, issues = {}, []
    for path in sorted((root / category).glob(f"*{suffix}")):
        if path.name.startswith("."):
            continue
        item, errs = read_item(path, model)
        issues += errs
        if item is not None:
            items[path.stem] = item
    return items, issues


def check_assets(root: Path, items: dict[str, dict[str, BaseModel]]) -> list[Issue]:
    """A referenced file that does not exist is a warning: the item still loads."""
    issues = []
    for category, by_id in items.items():
        suffix = CATEGORIES[category][1]
        for item_id, item in by_id.items():
            for field, rel in item.assets().items():
                if rel and not (root / category / item_id / rel).is_file():
                    issues.append(Issue(
                        str(root / category / f"{item_id}{suffix}"), field,
                        f"file not found: {category}/{item_id}/{rel}", "warning",
                    ))
    return issues


CLIP_SECONDS = (3.0, 30.0)  # outside this, cloning is poor (too little voice) or slow (too much)


def check_voices(root: Path, voices: dict[str, BaseModel], emotions: EmotionSet | None) -> list[Issue]:
    """Beyond the schema: each recording is a readable PCM WAV of a usable length, and each
    per-emotion clip names a known emotion. All warnings: the item loads, a bad clip is skipped."""
    issues = []
    known = {e.id for e in emotions.emotions} if emotions else set()
    for voice_id, voice in voices.items():
        file = str(root / "voices" / f"{voice_id}.json")
        if voice.per_emotion and not voice.reference:
            issues.append(Issue(file, "reference", "missing: emotions without their own clip have no voice", "warning"))
        for emotion in voice.per_emotion:
            if known and emotion not in known:
                issues.append(Issue(file, f"per_emotion.{emotion}", f"unknown emotion '{emotion}'", "warning"))
        for field, rel in voice.assets().items():
            path = root / "voices" / voice_id / rel
            if not path.is_file():
                continue  # check_assets reports it
            try:
                with wave.open(str(path)) as w:
                    rate, seconds = w.getframerate(), w.getnframes() / max(w.getframerate(), 1)
            except (wave.Error, EOFError, OSError):
                issues.append(Issue(file, field, "not a readable PCM WAV file (export it as 16-bit PCM WAV)", "warning"))
                continue
            if not CLIP_SECONDS[0] <= seconds <= CLIP_SECONDS[1]:
                issues.append(Issue(file, field, f"{seconds:.1f} s long: use {CLIP_SECONDS[0]:.0f} to "
                                                 f"{CLIP_SECONDS[1]:.0f} s of clear speech", "warning"))
            if rate < 16000:
                issues.append(Issue(file, field, f"sample rate {rate} Hz: use at least 16000 Hz", "warning"))
    return issues


@dataclass
class ModelInfo:
    """What an avatar's model offers. motions are "Group:index"; labels give each one's file name."""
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
        warn("FileReferences.Expressions", "no expressions: faces are drawn from content/emotions")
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


def inspect_vrm(folder: Path, rel: str) -> ModelInfo:
    """A .vrm is a glTF binary: only its JSON chunk is read. VRM 1.0 (VRMC_vrm) and 0.x (VRM).
    No motions: a VRM has none, its idle and gestures are procedural."""
    info = ModelInfo([], [], {}, None, [], [])
    path = folder / rel
    try:
        with path.open("rb") as f:
            magic, version, _ = struct.unpack("<4sII", f.read(12))
            size, kind = struct.unpack("<II", f.read(8))
            if magic != b"glTF" or version != 2 or kind != 0x4E4F534A or size > 64 * 1024 * 1024:
                raise ValueError
            data = json.loads(f.read(size))
    except FileNotFoundError:
        info.issues.append(("model.(file)", f"file not found: {rel}", "error"))
        return info
    except (OSError, struct.error, ValueError, UnicodeDecodeError):  # JSONDecodeError is a ValueError
        info.issues.append(("model.(file)", "not a VRM file (glTF binary)", "error"))
        return info
    ext = data.get("extensions") if isinstance(data, dict) else None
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
    if not info.expressions:
        info.issues.append(("model.expressions", "no expressions: faces are drawn from content/emotions", "warning"))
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
    issues, known = [], {e.id for e in emotions.emotions} if emotions else set()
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
    return issues


def language_gaps(lang: Language, reference: Language) -> dict[str, list[str]]:
    """Keys of the reference missing from `lang`, and keys `lang` has that the reference lacks (likely typos)."""
    ui, ref_ui = lang.ui.keys(), reference.ui.keys()
    ph, ref_ph = lang.speech.phrases.keys(), reference.speech.phrases.keys()
    return {
        "missing ui": sorted(ref_ui - ui), "missing speech.phrases": sorted(ref_ph - ph),
        "extra ui": sorted(ui - ref_ui), "extra speech.phrases": sorted(ph - ref_ph),
    }


def fill_languages(languages: dict[str, Language], builtins: dict[str, Language], root: Path) -> list[Issue]:
    """Missing UI strings and phrases come first, silently, from the built-in language of the same id
    (a file seeded by an older version lacks keys added since), then from the reference language.
    Each gap the reference fills is reported."""
    issues = []
    for lang_id in sorted(languages, key=lambda i: i != REFERENCE_LANGUAGE):  # the reference first
        lang = languages[lang_id]
        for source in (builtins.get(lang_id), languages.get(REFERENCE_LANGUAGE)):
            if source is None or source is lang:
                continue
            gaps = language_gaps(lang, source)
            if source is not builtins.get(lang_id):
                for field in ("ui", "speech.phrases"):
                    if missing := gaps[f"missing {field}"]:
                        issues.append(Issue(
                            str(root / "languages" / f"{lang_id}.json"), field,
                            f"incomplete, using '{REFERENCE_LANGUAGE}' for: {', '.join(missing)}", "warning",
                        ))
            if gaps["missing ui"] or gaps["missing speech.phrases"]:
                phrases = {**source.speech.phrases, **lang.speech.phrases}
                lang = lang.model_copy(update={"ui": {**source.ui, **lang.ui},
                                               "speech": lang.speech.model_copy(update={"phrases": phrases})})
        languages[lang_id] = lang
    return issues


def fill_emotions(emotions: dict[str, EmotionSet], builtins: dict[str, EmotionSet]) -> None:
    """An emotion seeded by an older version lacks the avatar hints added since (`expression`, `face`):
    they come silently from the built-in emotion of the same id. A field written in the file, even empty, stays."""
    for set_id, user in emotions.items():
        known = {e.id: e for e in builtins[set_id].emotions} if set_id in builtins else {}
        filled = [e.model_copy(update={f: getattr(known[e.id], f) for f in ("expression", "face")
                                       if f not in e.model_fields_set})
                  if e.id in known else e for e in user.emotions]
        emotions[set_id] = user.model_copy(update={"emotions": filled})


class Content:
    def __init__(self, content_dir: Path, defaults_dir: Path = DEFAULTS_DIR):
        self.content_dir, self.defaults_dir = Path(content_dir), Path(defaults_dir)
        self.defaults = {c: load_dir(self.defaults_dir, c)[0] for c in CATEGORIES}
        for c, (_, _, fallback) in CATEGORIES.items():
            if fallback not in self.defaults[c]:
                log.error("built-in default '%s' missing or invalid for %s", fallback, c)
        self._seed()
        self._stamp = None
        self.items: dict[str, dict[str, BaseModel]] = {}
        self.issues: list[Issue] = []
        self.reload()

    def _seed(self) -> None:
        """A missing category folder is (re)created from the defaults: deleting it resets it."""
        for c in CATEGORIES:
            target = self.content_dir / c
            if not target.exists():
                try:
                    shutil.copytree(self.defaults_dir / c, target)
                except OSError as e:
                    log.warning("cannot create %s: %s", target, e.strerror)

    def _snapshot(self) -> tuple:
        stamp = []
        for p in self.content_dir.rglob("*"):
            try:
                st = p.stat()
            except OSError:  # removed while scanning
                continue
            if p.is_file():
                stamp.append((str(p), st.st_mtime_ns, st.st_size))
        return tuple(sorted(stamp))

    def reload(self) -> None:
        self._stamp = self._snapshot()
        items, issues = {}, []
        for c in CATEGORIES:
            items[c], errs = load_dir(self.content_dir, c)
            issues += errs
        issues += fill_languages(items["languages"], self.defaults["languages"], self.content_dir)
        fill_emotions(items["emotions"], self.defaults["emotions"])
        issues += check_assets(self.content_dir, items)
        emotions = items["emotions"].get("default") or self.defaults["emotions"].get("default")
        issues += check_voices(self.content_dir, items["voices"], emotions)
        issues += check_avatars(self.content_dir, items["avatars"], emotions)
        self.items, self.issues = items, issues  # swapped in one step: readers never see half a reload
        for i in issues:
            log.log(logging.ERROR if i.level == "error" else logging.WARNING, "%s: %s: %s", i.file, i.field, i.message)

    def check(self) -> bool:
        """Reload if any content file was added, removed or changed. Returns True if it reloaded."""
        if self._snapshot() == self._stamp:
            return False
        self.reload()
        return True

    def get(self, category: str, item_id: str | None = None) -> BaseModel | None:
        """User item, else the default with the same id, else the category's fallback."""
        fallback = CATEGORIES[category][2]
        for item in (item_id, fallback):
            for source in (self.items, self.defaults):
                if item in source.get(category, {}):
                    return source[category][item]
        return None

    def ids(self, category: str) -> list[str]:
        """Every id get() can serve for a category: the user's valid items and the built-in ones."""
        return sorted(self.defaults.get(category, {}).keys() | self.items.get(category, {}).keys())

    def asset(self, category: str, item_id: str, rel: str) -> Path | None:
        """A user item's referenced file, if it exists and stays inside the item's folder."""
        folder = (self.content_dir / category / item_id).resolve()
        path = (folder / rel).resolve()
        return path if rel and path.is_relative_to(folder) and path.is_file() else None

    def issue_list(self) -> list[dict]:
        return [asdict(i) for i in self.issues]


async def watch(content: Content, interval: float = 1.0, on_change=None) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            if await asyncio.to_thread(content.check) and on_change:
                on_change()
        except Exception:  # a failed reload must not stop the watcher
            log.exception("content reload failed")
