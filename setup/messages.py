"""What the installer and the launcher tell the person: what happened, the exact command that fixes it, then
what to run again. The texts are the `setup` section of setup/defaults/languages/*.json; English fills the gaps.
say.sh and say.ps1 read the same section, before there is a Python to run.

Standard library only, and no recent syntax: this file is also the one that says the Python is too old."""

import json
import locale
import os
import sys
from collections import namedtuple
from pathlib import Path

LANGUAGES = Path(__file__).resolve().parent / "defaults" / "languages"
DATA = Path(__file__).resolve().parents[1] / "data"
INSTALL, LAUNCH = (r"setup\install.bat", "hearthside.bat") if os.name == "nt" else ("./setup/install.sh", "./hearthside.sh")
MIN_PYTHON = (3, 12)

# level: ok, warn (something to do, the rest works) or error (blocking). fix: a command. again: what to run after it.
Check = namedtuple("Check", "level what fix again", defaults=("", ""))


def system_language():
    if os.name == "nt":
        import ctypes
        return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "en")[:2]
    return next((v for v in map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG")) if v), "en")[:2].lower()


def language(data_dir=DATA):
    """The one chosen in the page, else the system's. Not the settings' before the welcome page: the installer
    writes the default there."""
    try:
        saved = json.loads((Path(data_dir) / "settings.json").read_text(encoding="utf-8"))
        if saved.get("welcomed") and saved.get("speech_language"):
            return saved["speech_language"]
    except (OSError, ValueError, AttributeError):
        pass
    return system_language()


class Messages:
    """say("key", name=value): the text in this language."""

    def __init__(self, lang=""):
        self.texts = {}
        for name in ("en", lang or language()):
            path = LANGUAGES / (name + ".json")
            if name.isalpha() and path.is_file():
                self.texts.update(json.loads(path.read_text(encoding="utf-8")).get("setup", {}))

    def __call__(self, key, **values):
        text = self.texts[key]
        for name, value in values.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def show(self, check, out=print):
        """One line (`OK what`), and under it the command that fixes it and what to run then."""
        mark = self({"ok": "ok", "warn": "todo", "error": "blocking"}[check.level])
        out("  " + mark + "  " + check.what)
        if check.fix:
            out("      -> " + check.fix)
        if check.again:
            out("      " + self("then") + " " + check.again)


def require_python(again, version=tuple(sys.version_info[:3]), out=print):
    """Stops with the fix when this Python is too old. Called before the imports that would fail with it."""
    if tuple(version[:2]) < MIN_PYTHON:
        say = Messages()
        say.show(Check("error", say("python_old", found=".".join(map(str, version))), "uv python install 3.12", again), out)
        sys.exit(1)
