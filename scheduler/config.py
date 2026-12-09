"""settings.json → scheduler: the switch, how many reminders may be active, how old a missed one may be, and how
many she may create in an hour (a looping model must not be able to fill the file).

Read the way messengers/config.py reads its document: mtime-gated, last-good retention, so a save on the page
applies without a restart.
"""


from __future__ import annotations

import copy
import threading

from hearthside import config as hearthside_config
from hearthside import paths

SECTION = "scheduler"

DEFAULTS = {
    "enabled": True,             # the off switch: no reminders are created, fired or delivered
    "max_active": 50,            # a hard cap on the reminders waiting (1..500)
    "missed_age_minutes": 720,   # a reminder missed while the stack was off fires at start-up when younger than this
    "max_creates_per_hour": 20,  # creation rate limit, however eagerly a model transcribes agreements
}

_cache = {"sig": None, "doc": None}
_lock = threading.Lock()


def _number(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, number))


def normalize(doc) -> dict:
    """A submitted document as it is saved and used (ValueError says what is wrong)."""
    if doc is None:
        doc = {}
    if not isinstance(doc, dict):
        raise ValueError("Send {config: {...}} with the scheduler document.")
    return {
        "enabled": bool(doc.get("enabled", DEFAULTS["enabled"])),
        "max_active": _number(doc.get("max_active"), DEFAULTS["max_active"], 1, 500),
        "missed_age_minutes": _number(doc.get("missed_age_minutes"), DEFAULTS["missed_age_minutes"], 0, 10080),
        "max_creates_per_hour": _number(doc.get("max_creates_per_hour"), DEFAULTS["max_creates_per_hour"], 1, 200),
    }


def current(root=None) -> dict:
    """The effective config: settings.json → scheduler, mtime-gated with last-good retention."""
    root = paths.ROOT if root is None else root
    with _lock:
        sig = (str(root), hearthside_config.settings_mtime(root))
        if sig == _cache["sig"] and _cache["doc"] is not None:
            return _cache["doc"]
        try:
            raw = hearthside_config.read_section(SECTION, root)
            doc = normalize(raw if raw is not None else DEFAULTS)
            _cache["sig"], _cache["doc"] = sig, doc
        except Exception as error:                    # a torn file: keep serving what worked
            print(f"[scheduler] config unreadable, keeping last good: {type(error).__name__}: {error}")
    return _cache["doc"] if _cache["doc"] is not None else copy.deepcopy(DEFAULTS)


def app_timezone(root=None) -> str:
    """The zone reminders are read and spoken in: settings.json → app "timezone", UTC until it is set."""
    try:
        app = hearthside_config.read_section("app", paths.ROOT if root is None else root) or {}
    except (OSError, ValueError):
        return "UTC"
    return str(app.get("timezone") or "").strip() or "UTC"
