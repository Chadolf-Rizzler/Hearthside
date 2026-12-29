"""User settings in data/settings.json: model roles, active personality, speaking language.

The file holds API keys: it is never sent to the page (see public()) nor logged.
"""

import json
import logging
from pathlib import Path

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, TypeAdapter, model_validator

from core.atomic import atomic_write, load_json
from core.paths import PORT
from content.schemas import Gender, Strict
from conversation.llm import Role

log = logging.getLogger(__name__)


class EmbeddingsRole(Role):
    local: bool = False  # fastembed on this machine (knowledge/embeddings.py): no server, url and key unused


class VisionRole(Role):
    # Seconds between two pictures sent, at least. None: 1 if the server is this computer, else 5 (channels/vision.py).
    interval: Literal[1, 3, 5, 10] | None = None


class Roles(Strict):
    fast: Role = Field(default_factory=Role)
    considered: Role = Field(default_factory=Role)
    muse: Role = Field(default_factory=Role)
    memory: Role = Field(default_factory=Role)
    embeddings: EmbeddingsRole = Field(default_factory=EmbeddingsRole)  # recall by meaning; optional
    vision: VisionRole = Field(default_factory=VisionRole)  # describes the camera's pictures; optional

    @model_validator(mode="after")
    def _share_fast(self):
        for name in Roles.model_fields:
            getattr(self, name)._name = name
        # Copied at every load and save: a new fast address or key reaches them, and readers need nothing.
        for role in (self.considered, self.muse, self.memory, self.embeddings, self.vision):
            if role.same_as_fast:
                role.url, role.key = self.fast.url, self.fast.key
        return self


class Collection(Strict):
    """A group of the user's folders, indexed in place (documents.py). Never copied or moved."""
    id: str = Field(pattern=r"^[a-z0-9]{1,16}$")
    name: str = Field(min_length=1, max_length=100)
    folders: list[Annotated[str, StringConstraints(min_length=1, max_length=4096)]] = Field([], max_length=50)
    enabled: bool = True
    # Glob patterns left out: a name ("*.log", "drafts") or a path inside a folder ("old/*").
    exclude: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field([], max_length=50)


Arg = Annotated[str, StringConstraints(min_length=1, max_length=4096)]


class ToolServer(Strict):
    """An MCP server the person added (tools.py), started as a program: argv, never a shell.
    `env` holds its secrets (API keys): never sent to the page, masked in errors."""
    id: str = Field(pattern=r"^[a-z0-9]{1,16}$")
    name: str = Field(min_length=1, max_length=100)
    command: list[Arg] = Field(min_length=1, max_length=100)
    env: dict[Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")], Arg] = Field({}, max_length=50)
    enabled: bool = True
    isolated: bool = True  # only PATH and a private home: none of the person's environment variables
    off: list[Annotated[str, StringConstraints(max_length=200)]] = Field([], max_length=500)  # tools turned off
    # Tools that run without the person's click; any other one asks first. A name also in `off` is off.
    auto: list[Annotated[str, StringConstraints(max_length=200)]] = Field([], max_length=500)


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class TelegramSettings(Strict):
    """The messaging channel (telegram.py). `token` is the bot account's whole identity: never sent to
    the page, never logged. Changed through /api/telegram only."""
    enabled: bool = False
    token: str = Field("", max_length=100)
    allowed: list[Annotated[int, Field(gt=0)]] = Field([], max_length=20)  # numeric account ids, never usernames
    spontaneous: bool = False  # may the companion write first (muse, tool results)? Reminders always go out.
    quiet_start: str = Field("22:00", pattern=HHMM)  # the person's time zone; equal to quiet_end: no quiet hours
    quiet_end: str = Field("08:00", pattern=HHMM)
    daily_cap: int = Field(3, ge=0, le=50)  # spontaneous messages a day
    per_minute: int = Field(10, ge=1, le=60)  # messages accepted from one account
    max_length: int = Field(2000, ge=1, le=4000)


class HermesSettings(Strict):
    """The external agent (hermes.py), its Runs API. `key` is never sent to the page, never logged.
    Changed through /api/hermes only."""
    enabled: bool = False
    url: str = Field("", max_length=500, pattern=r"^(https?://\S+)?$")
    key: str = Field("", max_length=500)


class HomeEntity(Strict):
    """A Home Assistant device the person ticked. `mode`: read, ask before each action, or act at once (home.py says
    which kinds of device may be automatic)."""
    id: str = Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_]+$", max_length=255)  # it goes into a URL path
    name: str = Field(min_length=1, max_length=100)
    mode: Literal["read", "ask", "auto"] = "ask"


class HomeSettings(Strict):
    """Home Assistant (home.py). `token` is never sent to the page, never logged. Changed through /api/home only."""
    enabled: bool = False
    url: str = Field("", max_length=500, pattern=r"^(https?://[^\s/?#@]+(/[^\s?#@]*)?)?$")
    token: str = Field("", max_length=1000, pattern=r"^[A-Za-z0-9._~+/=-]*$")
    entities: list[HomeEntity] = Field([], max_length=50)  # the only ones the companion knows of


RemoteHost = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$", max_length=253)]


# Settings is strict: a field no longer used goes in REMOVED, so older files are read, not quarantined.
REMOVED = ("style", "ui_language", "relationship")


class Settings(Strict):
    personality: str = "default"
    speech_language: str = "en"  # the one language: the companion's, and the page's; the model can switch it ([lang:..])
    roles: Roles = Field(default_factory=Roles)
    # Most sent to the model per reply, in estimated tokens (chat.size). The default suits a 4096-token window: the
    # estimate runs high, which leaves room for the reply.
    prompt_tokens: int = Field(4000, ge=1000, le=1_000_000)
    user_name: str = Field("", max_length=100)
    # IANA name. Empty: the system's. Checked on PUT, not here: a bad value must not quarantine the file.
    timezone: str = Field("", max_length=64)
    city: str = Field("", max_length=100)  # told to the model (chat.prompt)
    user_gender: Gender = ""  # told to the model (chat.prompt), for the right agreements
    voice: str = "default"  # user-content/voices/<id>.json
    tts: Role = Field(default_factory=Role)  # speech server, without /v1; model unused
    tts_engine: Literal["fish-speech", "gpt-sovits"] = "fish-speech"  # how to talk to it (channels/voice.py)
    stt_model: str = Field("small", min_length=1, max_length=200)  # faster-whisper name or folder
    stt_device: Literal["cpu", "cuda"] = "cpu"  # cpu: leaves a small GPU to the speech server
    avatar: str = "default"  # user-content/avatars/<id>.json, the one on the scene
    collections: list[Collection] = Field([], max_length=100)  # reference documents
    rerank: bool = False  # documents: reorder by a cross-encoder (embeddings extra, 0.57 GB on first use)
    muse_frequency: Literal["normal", "rare", "off"] = "normal"  # private thoughts after a silence (muse.py)
    event_followup: bool = True  # the muse may ask how a dated event from the memories went, once
    tools: list[ToolServer] = Field([], max_length=50)  # changed through /api/tools only: env values are secret
    telegram: TelegramSettings = Field(default_factory=TelegramSettings)  # changed through /api/telegram only
    hermes: HermesSettings = Field(default_factory=HermesSettings)  # changed through /api/hermes only
    home: HomeSettings = Field(default_factory=HomeSettings)  # changed through /api/home only
    notify_hide_text: bool = False  # notifications say "a reminder", without its text (push.py, the page)
    # The phone: host names of a private-network HTTPS proxy (`tailscale serve`), "name" or "name:port"; read at start.
    remote: list[RemoteHost] = Field([], max_length=5)
    port: int = Field(PORT, ge=1, le=65535)  # moved to the next free one at start (core/ports.py)
    # Set by the page's first save (the welcome page's steps leave it for the last one). Not "the file exists": the
    # installer writes it too (speech models).
    welcomed: bool = False

    @model_validator(mode="before")
    @classmethod
    def _drop_removed(cls, data):
        return {k: v for k, v in data.items() if k not in REMOVED} if isinstance(data, dict) else data


def migrate(path: Path) -> bool:
    """Rewrites the file in this version's schema (REMOVED keys dropped, new fields at their defaults); True if
    it changed. Never quarantines: a file this version cannot read raises ValueError (the update rolls back)."""
    path = Path(path)
    if not path.exists():
        return False
    raw = path.read_bytes()
    new = Settings.model_validate_json(raw).model_dump_json(indent=2)
    if json.loads(raw) == json.loads(new):
        return False
    atomic_write(path, new)  # mkstemp: created 0600
    return True


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for k, v in patch.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


class SettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.value = load_json(self.path, TypeAdapter(Settings), Settings())

    @property
    def first_launch(self) -> bool:
        return not self.value.welcomed

    def preview(self, patch: dict) -> Settings:
        """The settings with the patch deep-merged: a field left out (an untouched key) keeps its value.
        Raises ValidationError."""
        return Settings.model_validate(_merge(self.value.model_dump(), patch))

    def save(self, value: Settings) -> None:
        atomic_write(self.path, value.model_dump_json(indent=2))  # mkstemp: created 0600
        self.value = value

    def update(self, patch: dict) -> Settings:
        self.save(self.preview(patch))
        return self.value

    def public(self) -> dict:
        data = self.value.model_dump()
        for role in (*data["roles"].values(), data["tts"]):
            role["has_key"] = bool(role.pop("key"))
        for server in data["tools"]:
            server["env"] = sorted(server["env"])  # the names only
        data["telegram"]["has_token"] = bool(data["telegram"].pop("token"))
        data["hermes"]["has_key"] = bool(data["hermes"].pop("key"))
        del data["home"]  # /api/home only, from this computer: the devices are not shown to the phone
        return data
