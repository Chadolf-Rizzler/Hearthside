"""Schemas of user-editable content: one pydantic model per category, validated on load."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonEmpty = Annotated[str, Field(min_length=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in a field name is reported, not ignored

    def assets(self) -> dict[str, str]:
        """Field -> file the item references, relative to its own folder user-content/<category>/<id>/."""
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


@dataclass(frozen=True)
class Issue:
    file: str
    field: str
    message: str
    level: Literal["error", "warning"] = "error"
