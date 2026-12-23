"""Schemas of user-editable content: one pydantic model per category, validated on load."""

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonEmpty = Annotated[str, Field(min_length=1)]


class Strict(BaseModel):
    # A typo in a field name is reported, not ignored; the error never shows the value (it may be a key).
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    def assets(self) -> dict[str, str]:
        """Field -> file the item references, relative to its own folder user-content/<category>/<id>/."""
        return {}


def _asset_path(v: str) -> str:
    p = PurePosixPath(v)
    if v and (p.is_absolute() or ".." in p.parts or "\\" in v or ":" in v):
        raise ValueError("must be a file inside the item's own folder (<category>/<id>/)")
    return v


Asset = Annotated[str, AfterValidator(_asset_path)]

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}  # the scene's background (routes/content.py)


class Speech(Strict):
    instructions: NonEmpty
    style: str = ""
    phrases: dict[str, str] = {}


class Language(Strict):
    name: NonEmpty
    ui: dict[str, str]
    speech: Speech
    setup: dict[str, str] = {}  # the installer's and the launcher's messages (setup/messages.py)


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


Gender = Literal["", "female", "male", "neutral"]  # "": not said, nothing goes in the prompt


class Personality(Strict):
    name: NonEmpty
    text: NonEmpty
    gender: Gender = ""  # front matter `gender:`; tells the model how to speak of itself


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


@dataclass(frozen=True)
class Issue:
    file: str
    field: str
    message: str
    level: Literal["error", "warning"] = "error"
