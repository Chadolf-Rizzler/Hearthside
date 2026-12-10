"""The messengers' config: config/messengers.json (non-secret) and the Telethon login in config/settings.json.

Read the way tools/config.py reads the tool layer: mtime-gated, last-good retention, so an allowlist or a login
change applies without a restart. The login (api_id, api_hash, StringSession) never leaves this module as text:
`public()` drops it, `redact()` scrubs the session out of anything that is printed, answered or reported.
"""


from __future__ import annotations

import copy
import re
import threading

from hearthside import config, paths

ROOT = paths.ROOT
SECTION = "messengers"          # settings.json → messengers {"telegram_api_id", "telegram_api_hash", "telegram_session"}
DEFAULT_PORT = config.MESSENGERS_PORT
MAX_ALLOWED = 50

DEFAULTS = {
    "enabled": False,
    "telegram": {
        "enabled": False,
        "allowed_user_ids": [],
        "proactive": False,
        "port": DEFAULT_PORT,
        "quiet_hours": "",
        "daily_cap": 6,
        "max_message_chars": 4000,
        "messages_per_minute": 10,
    },
}

_QUIET = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d$")
_TOKEN_SHAPED = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")

_cache = {"sig": None, "doc": None}
_lock = threading.Lock()


def _number(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, number))


def _allowed_ids(value):
    """The allowlist as numeric ids: strings of digits accepted, anything else dropped, duplicates removed."""
    out = []
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, bool):
            continue
        try:
            ident = int(entry)
        except (TypeError, ValueError):
            continue
        if ident > 0 and ident not in out:
            out.append(ident)
    return out[:MAX_ALLOWED]


def normalize(doc) -> dict:
    """A submitted document as it is saved and used (ValueError says what is wrong)."""
    if not isinstance(doc, dict):
        raise ValueError("Send {config: {...}} with the messengers document.")
    telegram = doc.get("telegram") if isinstance(doc.get("telegram"), dict) else {}
    quiet = str(telegram.get("quiet_hours") or "").strip()
    if quiet and not _QUIET.fullmatch(quiet):
        raise ValueError('quiet_hours must be "" or "HH:MM-HH:MM".')
    # the port is not clamped: the launcher watches it, so a bad one must be refused, not silently moved
    port = telegram.get("port", DEFAULT_PORT)
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise ValueError("port must be a number between 1024 and 65535") from None
    if not 1024 <= port <= 65535:
        raise ValueError("port must be a number between 1024 and 65535")
    return {
        "enabled": bool(doc.get("enabled")),
        "telegram": {
            "enabled": bool(telegram.get("enabled")),
            "allowed_user_ids": _allowed_ids(telegram.get("allowed_user_ids")),
            "proactive": bool(telegram.get("proactive")),
            "port": port,
            "quiet_hours": quiet,
            "daily_cap": _number(telegram.get("daily_cap"), DEFAULTS["telegram"]["daily_cap"], 0, 100),
            "max_message_chars": _number(telegram.get("max_message_chars"),
                                         DEFAULTS["telegram"]["max_message_chars"], 100, 4000),
            "messages_per_minute": _number(telegram.get("messages_per_minute"),
                                           DEFAULTS["telegram"]["messages_per_minute"], 1, 60),
        },
    }


def _credentials(root=None) -> dict:
    """The Telethon login: settings.json → messengers (0600, never committed); empty fields when it is absent."""
    try:
        section = config.read_section(SECTION, ROOT if root is None else root) or {}
    except (OSError, ValueError):
        return {"api_id": 0, "api_hash": "", "session": ""}
    try:
        api_id = int(section.get("telegram_api_id") or 0)
    except (TypeError, ValueError):
        api_id = 0
    return {"api_id": max(0, api_id),
            "api_hash": str(section.get("telegram_api_hash") or "").strip(),
            "session": str(section.get("telegram_session") or "").strip()}


def credentials_from(root=None) -> dict:
    return _credentials(root)


def credentials_complete(doc) -> bool:
    """Whether the saved login has all three parts the client needs."""
    credentials = doc.get("credentials") or {}
    return bool(credentials.get("api_id") and credentials.get("api_hash") and credentials.get("session"))


def current(root=None) -> dict:
    """The effective config: the normalized document plus "credentials", mtime-gated with last-good retention."""
    root = ROOT if root is None else root
    with _lock:
        sig = (str(root), config.settings_mtime(root), config.messengers_mtime(root))
        if sig == _cache["sig"] and _cache["doc"] is not None:
            return _cache["doc"]
        try:
            raw = config.load_messengers(root)
            doc = normalize(raw if raw is not None else DEFAULTS)
            doc["credentials"] = _credentials(root)
            _cache["sig"], _cache["doc"] = sig, doc
        except Exception as error:                    # a torn file: keep serving what worked
            print(f"[messengers] config unreadable, keeping last good: {type(error).__name__}: {error}")
    if _cache["doc"] is not None:
        return _cache["doc"]
    return {**copy.deepcopy(DEFAULTS), "credentials": {"api_id": 0, "api_hash": "", "session": ""}}


def public(doc) -> dict:
    """The document as the page sees it: never the login, only whether one is saved."""
    telegram = {key: value for key, value in (doc.get("telegram") or {}).items()}
    return {"enabled": bool(doc.get("enabled")), "telegram": telegram,
            "session_set": credentials_complete(doc)}


def save(doc, root=None) -> dict:
    """Validate and write config/messengers.json; the Telegram login in settings.json is left as it is."""
    root = ROOT if root is None else root
    clean = normalize(doc)
    config.write_messengers(clean, root)
    with _lock:
        _cache["sig"] = None
    return current(root)


def write_credentials(api_id, api_hash, session, root=None) -> None:
    """Save the userbot login in settings.json → messengers, keeping the section's other keys."""
    root = ROOT if root is None else root
    section = config.read_section(SECTION, root) or {}
    section.update({"telegram_api_id": int(api_id),
                    "telegram_api_hash": str(api_hash).strip(),
                    "telegram_session": str(session).strip()})
    config.write_section(SECTION, section, root)
    with _lock:
        _cache["sig"] = None


def service_port(doc=None, root=None) -> int:
    """The messenger service's health port (also what the launcher watches and the brain calls)."""
    doc = current(root) if doc is None else doc
    return int((doc.get("telegram") or {}).get("port") or DEFAULT_PORT)


def channel_enabled(doc) -> bool:
    """True when the stack should run the service: the master switch, the channel switch and a saved login."""
    return bool(doc.get("enabled") and (doc.get("telegram") or {}).get("enabled") and credentials_complete(doc))


def redact(text, secret=None) -> str:
    """Scrub the session (or a bot-token-shaped string) out of anything printed, answered or reported."""
    value = str(text or "")
    if secret:
        value = value.replace(str(secret), "<session>")
    return _TOKEN_SHAPED.sub("<token>", value)


def in_quiet_hours(hhmm: str, spec: str) -> bool:
    """Whether a clock reading ("HH:MM") falls inside "HH:MM-HH:MM" (a window may wrap midnight)."""
    if not spec or not _QUIET.fullmatch(spec):
        return False
    start, _, end = spec.partition("-")
    if start == end:
        return True
    if start < end:
        return start <= hhmm < end
    return hhmm >= start or hhmm < end
