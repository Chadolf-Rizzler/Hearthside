"""User settings in data/settings.json: model roles, active personality, speaking language.

The file holds API keys: it is never sent to the page (see public()) nor logged.
"""

import logging
from pathlib import Path

from pydantic import Field, ValidationError

from .atomic import atomic_write, quarantine
from .content import Strict
from .llm import Role

log = logging.getLogger(__name__)


class Roles(Strict):
    fast: Role = Field(default_factory=Role)  # the only role in use so far
    considered: Role = Field(default_factory=Role)
    muse: Role = Field(default_factory=Role)
    memory: Role = Field(default_factory=Role)


class Settings(Strict):
    personality: str = "default"
    speech_language: str = "en"  # separate from the interface language, which follows the browser
    roles: Roles = Field(default_factory=Roles)


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for k, v in patch.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


class SettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.value = self._load()

    def _load(self) -> Settings:
        try:
            return Settings.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return Settings()
        except (ValidationError, OSError):
            quarantine(self.path)
            return Settings()

    def update(self, patch: dict) -> Settings:
        """Deep-merges the patch: a field left out (an untouched key field) keeps its value.
        Raises ValidationError; the stored settings change only if the result is valid and saved."""
        value = Settings.model_validate(_merge(self.value.model_dump(), patch))
        atomic_write(self.path, value.model_dump_json(indent=2))  # mkstemp: created 0600
        self.value = value
        return value

    def public(self) -> dict:
        data = self.value.model_dump()
        for role in data["roles"].values():
            role["has_key"] = bool(role.pop("key"))
        return data
