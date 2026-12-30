"""User-editable content: loading, validation, fallback to built-in defaults, hot reload.

Each item is one file in user-content/<category>/; its id is the file name without extension.
An invalid or missing item never raises: get() falls back to the shipped defaults.
Languages are not user content: they ship with the app and are read from setup/defaults/ only.
"""

import asyncio
import hashlib
import json
import logging
import re
import shutil
import wave
from dataclasses import asdict
from pathlib import Path

from pydantic import BaseModel, ValidationError

from content.inspection import check_avatars
from content.schemas import Avatar, EmotionSet, Issue, Language, Personality, Voice
from conversation.expression import closest_emotion

log = logging.getLogger(__name__)

DEFAULTS_DIR = Path(__file__).parent.parent / "setup" / "defaults"
REFERENCE_LANGUAGE = "en"


# category -> (schema, file extension, id used when the requested one is unavailable)
CATEGORIES: dict[str, tuple[type[BaseModel], str, str]] = {
    "languages": (Language, ".json", REFERENCE_LANGUAGE),
    "emotions": (EmotionSet, ".json", "default"),
    "personalities": (Personality, ".md", "default"),
    "avatars": (Avatar, ".json", "default"),
    "voices": (Voice, ".json", "default"),
}


USER_CATEGORIES = [c for c in CATEGORIES if c != "languages"]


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


def check_voices(root: Path, voices: dict[str, BaseModel]) -> list[Issue]:
    """Beyond the schema: each recording is a readable PCM WAV of a usable length. All warnings: the item loads."""
    issues = []
    for voice_id, voice in voices.items():
        file = str(root / "voices" / f"{voice_id}.json")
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


def language_gaps(lang: Language, reference: Language) -> dict[str, list[str]]:
    """Keys of the reference missing from `lang`, and keys `lang` has that the reference lacks (likely typos)."""
    ui, ref_ui = lang.ui.keys(), reference.ui.keys()
    ph, ref_ph = lang.speech.phrases.keys(), reference.speech.phrases.keys()
    return {
        "missing ui": sorted(ref_ui - ui), "missing speech.phrases": sorted(ref_ph - ph),
        "extra ui": sorted(ui - ref_ui), "extra speech.phrases": sorted(ph - ref_ph),
    }


def fill_languages(languages: dict[str, Language], root: Path) -> list[Issue]:
    """Missing UI strings and phrases come from the reference language; each gap is reported."""
    issues = []
    reference = languages.get(REFERENCE_LANGUAGE)
    if reference is None:
        return issues
    for lang_id, lang in languages.items():
        if lang is reference:
            continue
        gaps = language_gaps(lang, reference)
        for field in ("ui", "speech.phrases"):
            if missing := gaps[f"missing {field}"]:
                issues.append(Issue(
                    str(root / "languages" / f"{lang_id}.json"), field,
                    f"incomplete, using '{REFERENCE_LANGUAGE}' for: {', '.join(missing)}", "warning",
                ))
        if gaps["missing ui"] or gaps["missing speech.phrases"]:
            phrases = {**reference.speech.phrases, **lang.speech.phrases}
            languages[lang_id] = lang.model_copy(update={"ui": {**reference.ui, **lang.ui},
                                                         "speech": lang.speech.model_copy(update={"phrases": phrases})})
    return issues


def fill_emotions(user: EmotionSet, builtin: EmotionSet) -> EmotionSet:
    """What an emotion's file leaves out comes from the built-in one of the same id, or the one it is `like`
    (not said: the closest name). A field written in the file, even empty, stays."""
    known, filled = {e.id: e for e in builtin.emotions}, []
    for e in user.emotions:
        if base := known.get(e.id):
            like, given = None, {"words": base.words, "also": base.also, "face": base.face}
        else:
            like = closest_emotion(e.like or e.id, builtin)
            given = {"words": [like, *known[like].words], "face": known[like].face}
        new = {k: v for k, v in given.items() if k not in e.model_fields_set}
        filled.append(e.model_copy(update={**new, "like": like}))
    return user.model_copy(update={"emotions": filled})


# The built-in items of older versions, as their files read: a copy nobody edited gets the current one.
OLD_DEFAULTS = {
    # Vita without her gestures: the current file differs by its `idle`, so that they are copied once, and stay deleted.
    "avatars": ({"name": "No avatar", "type": "live2d"}, {"name": "Vita", "type": "vrm", "model": "vita.vrm"}),
    "voices": ({"name": "No voice"}, {"name": "Caro", "reference": {"audio": "caro.wav", "text":
               "All LibriVox recordings are in the public domain. For more information or to volunteer, please visit librivox.org."}}),
    "personalities": ("54d82b02fb332aa62c73cfde8e23ad38f31e2ee250a29b0d70df0d7e4bb3e6df",),  # sha256 of the text
    "emotions": ("ba94ee11c4db3a6acf24cbb5d73d11d54035999180eeda9081fa6fcd290d044c",),
}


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
        for c in USER_CATEGORIES:
            source, target = self.defaults_dir / c, self.content_dir / c
            default = f"default{CATEGORIES[c][1]}"
            try:
                if not target.exists():
                    shutil.copytree(source, target)
                elif self._untouched(target / default, OLD_DEFAULTS[c]):
                    for new in source.iterdir():
                        if new.is_dir():
                            shutil.copytree(new, target / new.name, dirs_exist_ok=True)
                        elif not (target / new.name).exists():
                            shutil.copyfile(new, target / new.name)
                    shutil.copyfile(source / default, target / default)  # last: cut short, it is done again
            except OSError as e:
                log.warning("cannot create %s: %s", target, e.strerror)

    @staticmethod
    def _untouched(path: Path, old: tuple) -> bool:
        try:
            text = path.read_text(encoding="utf-8")  # line ends made the same: git may have written CRLF
            return hashlib.sha256(text.encode()).hexdigest() in old or (path.suffix == ".json" and json.loads(text) in old)
        except (OSError, ValueError):  # removed or broken: the person's to repair
            return False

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
        for c in USER_CATEGORIES:
            items[c], errs = load_dir(self.content_dir, c)
            issues += errs
        items["languages"] = dict(self.defaults["languages"])
        if builtin := self.defaults["emotions"].get("default"):
            items["emotions"] = {i: fill_emotions(s, builtin) for i, s in items["emotions"].items()}
        issues += fill_languages(items["languages"], self.defaults_dir)
        issues += check_assets(self.content_dir, items)
        for set_id, s in items["emotions"].items():  # a recording that is gone: the model is not told of the sound
            sounds = {k: v if self.asset("emotions", set_id, v) else "" for k, v in s.sounds.items()}
            items["emotions"][set_id] = s.model_copy(update={"sounds": sounds})
        issues += check_voices(self.content_dir, items["voices"])
        issues += check_avatars(self.content_dir, items["avatars"], items["emotions"].get("default") or builtin)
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
