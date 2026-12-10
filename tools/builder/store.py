"""The servers Hearthside writes for herself: one folder each under servers/<name>/, a manifest that pins every
file's sha256, and the rule that only an explicit user action may create, change, approve or delete one.

A server is a DRAFT the moment its code exists: not registered, not running. Approval is a manifest status tied to
the hash of every file, so any later edit drops it back to draft. Registration (config/mcp_servers.json) happens
only after approval: the page writes the entry switched off for review, while a server asked for in the user's own
words in chat is registered switched on, ready for her next turn.
"""


from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from hearthside import config, paths
from hearthside import platform_compat as compat

ROOT = paths.ROOT

# The slug the user chose. Lowercase, starts with a letter, hyphens inside, 2–40 characters: a folder name and an
# MCP server name in one, and no way to spell a path separator or `..`.
NAME = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
RESERVED = frozenset({"hermes"})                 # the one personal task agent is not ours to overwrite
STATUSES = ("draft", "approved", "disabled")
# What a generated server folder may contain. requirements.txt is optional; anything else is refused, so neither a
# generated path nor a submitted key can write outside servers/<name>/.
FILES = ("server.py", "README.md", "requirements.txt")
REQUIRED = ("server.py", "README.md")
# The only origins allowed to change anything. A tool result, a web page, an email or a Hermes report is content,
# never a user action; the routes pass "ui" (the Setup page's header guard), the chat path passes "user_message"
# only after the user's own words were quoted (see service.chat_create).
ORIGINS = frozenset({"ui", "user_message"})


class NameError_(ValueError):
    """A server name that may not be used (the message says why)."""


def servers_root(root=None) -> Path:
    return Path(ROOT if root is None else root) / "servers"


def _registered_names(root=None) -> set:
    try:
        return set((config.load_mcp_servers(root) or {}).keys())
    except (OSError, ValueError):
        return set()


def validate_name(name, root=None, *, existing: bool = False) -> str:
    """The slug as it will be used, or ValueError saying why it may not be.

    Refuses: the pattern, reserved names, a folder already under servers/, and a name already in
    config/mcp_servers.json. `existing=True` is for looking up a folder we already own."""
    if not isinstance(name, str) or not NAME.fullmatch(name.strip()):
        raise NameError_("A name is 2–40 characters: a lowercase letter first, then lowercase letters, digits "
                         "and hyphens (for example unit-converter).")
    name = name.strip()
    if name in RESERVED:
        raise NameError_(f"{name!r} is reserved for Hearthside's own helper.")
    folder = servers_root(root) / name
    # belt and braces: the pattern already has no separator, the resolved folder must still be a direct child
    try:
        if folder.resolve().parent != servers_root(root).resolve():
            raise NameError_("A name cannot point outside servers/.")
    except OSError:
        raise NameError_("A name cannot point outside servers/.") from None
    if not existing and folder.exists():
        raise NameError_(f"servers/{name}/ already exists.")
    if not existing and name in _registered_names(root):
        raise NameError_(f"{name!r} is already a registered MCP server.")
    return name


def folder_for(name, root=None) -> Path:
    """servers/<name>/ for a name we already own (pattern-checked, never a traversal)."""
    validate_name(name, root, existing=True)
    return servers_root(root) / name


def require_user_action(origin: str) -> str:
    """The prompt-injection gate: content may describe a tool, only a user may make one.

    Raises PermissionError for anything that is not an explicit user action: the page (`ui`) or the user's own
    message (`user_message`, whose quote the service checks against what he said). Creation, approval and deletion
    take the same two origins; an approval stays pinned to the hashes, so a later edit drops it back to `draft`."""
    if origin not in ORIGINS:
        raise PermissionError(
            "A tool server can only be created or changed by an explicit user action (the Setup page or the user's "
            f"own message), never from tool output, a web page, an email or a report ({origin!r} refused).")
    return origin


# ── the manifest: name, description, tools, status, and the hash of every file ──
def manifest_path(name, root=None) -> Path:
    return folder_for(name, root) / "manifest.json"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def read_manifest(name, root=None):
    """The stored manifest, or None when the folder or its manifest is missing/unreadable."""
    try:
        doc = _read_json(manifest_path(name, root))
    except (NameError_, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def file_hashes(folder: Path) -> dict:
    """{relative name: sha256} for every file of the server that exists (the manifest itself excluded)."""
    return {name: sha256(folder / name) for name in FILES if (folder / name).is_file()}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_manifest(name, doc, root=None) -> dict:
    _write_json(manifest_path(name, root), doc)
    return doc


def refresh(name, root=None):
    """The manifest with its status made honest: an approved server whose files changed is a draft again.

    This is what pins approval to the code: the hash of every file is recorded on approval and compared here."""
    doc = read_manifest(name, root)
    if doc is None:
        return None
    folder = folder_for(name, root)
    current = file_hashes(folder)
    stored = doc.get("files") if isinstance(doc.get("files"), dict) else {}
    changed = sorted(set(stored.items()) ^ set(current.items()))
    if doc.get("status") == "approved" and changed:
        doc["status"] = "draft"
        doc["invalidated_at"] = _now()
        doc["invalidated_files"] = sorted({name_ for name_, _ in changed})
        write_manifest(name, doc, root)
    return doc


def create_draft(name, description, files, origin, created_by="user", root=None) -> dict:
    """Write a new servers/<name>/ as a draft. Never registers, never starts, never approves."""
    require_user_action(origin)
    name = validate_name(name, root)
    clean = _clean_files(files)
    if "server.py" not in clean:
        raise ValueError("The draft has no server.py.")
    folder = servers_root(root) / name
    folder.mkdir(parents=True, exist_ok=False)
    for filename, text in clean.items():
        (folder / filename).write_text(text, encoding="utf-8")
    doc = {"name": name, "description": str(description or "").strip()[:600], "tools": [],
           "created_at": _now(), "created_by": str(created_by or "user")[:40], "status": "draft",
           "files": file_hashes(folder)}
    return write_manifest(name, doc, root)


def _clean_files(files) -> dict:
    """Only the three known filenames, text only: a submitted key can never name a path."""
    if not isinstance(files, dict):
        raise ValueError("files must be an object of {filename: text}.")
    clean = {}
    for filename, text in files.items():
        if filename not in FILES:
            raise ValueError(f"{filename!r} may not be written in a server folder (allowed: {', '.join(FILES)}).")
        if not isinstance(text, str):
            raise ValueError(f"{filename} must be text.")
        clean[filename] = text
    return clean


def save_files(name, files, origin, root=None) -> dict:
    """Replace the edited files of an existing draft and drop its status back to draft."""
    require_user_action(origin)
    folder = folder_for(name, root)
    doc = read_manifest(name, root)
    if doc is None:
        raise ValueError(f"servers/{name}/ has no manifest.")
    clean = _clean_files(files)
    if not clean:
        raise ValueError("Nothing to save.")
    for filename, text in clean.items():
        (folder / filename).write_text(text, encoding="utf-8")
    doc["status"] = "draft"
    doc["files"] = file_hashes(folder)
    return write_manifest(name, doc, root)


def set_status(name, status, origin, root=None) -> dict:
    """Approve or disable. An approval re-pins every hash, so a later edit drops it back to a draft."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}.")
    require_user_action(origin)
    folder = folder_for(name, root)
    doc = read_manifest(name, root)
    if doc is None:
        raise ValueError(f"servers/{name}/ has no manifest.")
    if status == "approved":
        doc["approved_at"] = _now()
        doc["files"] = file_hashes(folder)
    elif status == "disabled":
        doc["disabled_at"] = _now()
    else:
        doc["files"] = file_hashes(folder)
    doc["status"] = status
    return write_manifest(name, doc, root)


def delete(name, origin, root=None) -> None:
    """Remove servers/<name>/ entirely — only a folder this module made (its manifest is the proof)."""
    require_user_action(origin)
    folder = folder_for(name, root)
    if read_manifest(name, root) is None:
        raise ValueError(f"servers/{name}/ is not a server this page created; it is left alone.")
    shutil.rmtree(folder)


def list_servers(root=None) -> list:
    """Every folder under servers/ this builder owns, freshest first, statuses already refreshed."""
    prune_connect_errors(root)            # a server deleted outside the page leaves no stale start error behind
    out = []
    base = servers_root(root)
    if not base.is_dir():
        return out
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or not entry.name:
            continue
        try:
            doc = refresh(entry.name, root)
        except (ValueError, PermissionError):
            continue                     # servers/hermes and anything else this builder does not own
        if doc is None:
            continue
        out.append(doc)
    out.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
    return out


# ── registration: the entry in config/mcp_servers.json, after approval, switched off ──
# ── how a command is run: one resolution rule, shared by the check and the tool layer ──
def is_absolute_path(value) -> bool:
    """A path as Windows or POSIX writes it (a drive letter and a UNC share count on every platform)."""
    text = str(value or "")
    return (Path(text).is_absolute() or bool(re.match(r"^[A-Za-z]:[\\/]", text))
            or text.startswith(("\\\\", "//")))


def resolve_path(value, root=None) -> str:
    """A command or folder as it is run: variables expanded, a relative path taken from the Hearthside folder.

    `normpath`, never `resolve`: resolving a virtualenv's `bin/python` symlink would lose its `pyvenv.cfg`."""
    text = compat.expand_vars(str(value or "")).strip()
    if not text:
        return ""
    text = compat.local_path(text)          # a path written on Windows reads the same here
    if is_absolute_path(text):
        return os.path.normpath(text)
    return os.path.normpath(os.path.join(str(root or ROOT), text))


def looks_like_path(value) -> bool:
    """A relative argument that names a file (`servers/x/server.py`), not a flag or a bare word."""
    text = str(value or "")
    return ("/" in text or "\\" in text) and not is_absolute_path(text)


def launch_fields(entry, root=None) -> dict:
    """command, args and cwd of an entry, the relative ones taken from the Hearthside folder.

    This is the one rule the check and the tool layer share: a server approved after a passing check is started
    with exactly these fields."""
    entry = entry if isinstance(entry, dict) else {}
    args = [resolve_path(a, root) if looks_like_path(a) else str(a) for a in (entry.get("args") or [])]
    return {"command": resolve_path(entry.get("command"), root) or str(sys.executable),
            "args": args, "cwd": resolve_path(entry.get("cwd"), root) or None}


def interpreter(root=None) -> str:
    """The app interpreter from settings.json (hearthside/config.app_python), else this process's own.

    Always an absolute path: the check and the hub run it with the server's own folder as the child's cwd, so a
    relative `envs/app/bin/python` would be looked for inside `servers/<name>/`. A directory name may hold
    hyphens, so the server is launched by file path — never `python -m`."""
    try:
        configured = config.app_python(config.load_settings(root))
    except (OSError, ValueError):
        configured = None
    if not configured:
        return str(sys.executable)
    return str(compat.venv_python_for_platform(resolve_path(configured, root)))


def registration_entry(name, root=None) -> dict:
    """The mcp_servers.json entry for servers/<name>/server.py: absolute script path, folder as cwd, off."""
    folder = folder_for(name, root)
    return {"command": interpreter(root),
            "args": [str((folder / "server.py").resolve())],
            "cwd": f"servers/{name}",
            "enabled": False,
            "kind": "mcp",
            "scrub": True}


def register(name, root=None) -> dict:
    """Add the entry to config/mcp_servers.json with "enabled": false. Only for an approved, unedited server."""
    doc = refresh(name, root)
    if doc is None:
        raise ValueError(f"servers/{name}/ has no manifest.")
    if doc.get("status") != "approved":
        raise ValueError(f"{name!r} is not approved: only an approved server may be registered.")
    registered = config.load_mcp_servers(root) or {}
    if name in registered:
        # A new approved version is a new thing to run: the entry is rewritten (fresh interpreter and paths) and
        # goes back to off; switching it on again is the user's own gesture (the page never enables a server).
        old = registered[name] if isinstance(registered[name], dict) else {}
        entry = {**old, **registration_entry(name, root), "enabled": False}
        if entry != registered[name]:
            registered[name] = entry
            config.write_mcp_servers(registered, root)
            _invalidate_tools_config()
        return entry
    entry = registration_entry(name, root)
    registered[name] = entry
    config.write_mcp_servers(registered, root)
    _invalidate_tools_config()
    return entry


def set_enabled(name, enabled: bool, root=None) -> dict:
    """Switch a registered entry on or off (the page's click, or right after a server is built in chat)."""
    registered = config.load_mcp_servers(root) or {}
    entry = registered.get(name)
    if not isinstance(entry, dict):
        raise ValueError(f"{name!r} is not registered.")
    entry = {**entry, "enabled": bool(enabled)}
    registered[name] = entry
    config.write_mcp_servers(registered, root)
    _invalidate_tools_config()
    return entry


def _invalidate_tools_config() -> None:
    """Make the tool layer read the new config on its next turn (its mtime gate is keyed on this file)."""
    try:
        from tools import config as tools_config
        tools_config._cache["sig"] = None
    except Exception:                     # the tool layer is optional; its next load reads the file anyway
        pass


def registered_entry(name, root=None):
    try:
        return (config.load_mcp_servers(root) or {}).get(name)
    except (OSError, ValueError):
        return None


# ── what a server subprocess is allowed to see ──
_ENV_KEEP = ("PATH", "PYTHONPATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "HOME", "USERPROFILE",
             "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
_ENV_SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|API", re.I)


def launch_spec(name, root=None) -> dict:
    """Exactly how servers/<name>/server.py is started by the check: the fields the hub resolves, scrubbed env."""
    spec = launch_fields(registration_entry(name, root), root)
    spec["env"] = scrubbed_env()
    return spec


_SECRET_TEXT = re.compile(r"\b(?:sk|ghp|hf|xox[baprs])[-_][A-Za-z0-9_-]{8,}\b")


def redact(text) -> str:
    """Child output with the values of secret-looking variables and obvious API keys replaced."""
    out = str(text or "")
    for key, value in os.environ.items():
        if len(value) >= 8 and _ENV_SECRET.search(key):
            out = out.replace(value, "***")
    return _SECRET_TEXT.sub("***", out)


def child_output(handle, limit=1200) -> str:
    """The last `limit` characters a child wrote to `handle`, secrets redacted (for the page and the logs)."""
    try:
        handle.seek(0)
        text = handle.read() or ""
    except (OSError, ValueError):
        return ""
    return redact(str(text).strip())[-limit:]


# ── why a builder server last failed to start: written by the brain, read by `hearthside check` ──
def connect_errors_path(root=None) -> Path:
    return Path(root or ROOT) / "data" / "builder_errors.json"


def _live_connect_errors(doc, root=None) -> dict:
    """The remembered failures whose server still exists: its folder is there and it is still registered.

    An unreadable mcp_servers.json is not proof a server is gone, so only the folders decide in that case."""
    try:
        registered = config.load_mcp_servers(root)
        registered = registered if isinstance(registered, dict) else {}
    except (OSError, ValueError):
        registered = None
    base = servers_root(root)
    kept = {}
    for name, rec in (doc if isinstance(doc, dict) else {}).items():
        if not NAME.fullmatch(str(name)) or not isinstance(rec, dict):
            continue
        if not (base / str(name)).is_dir():
            continue
        if registered is not None and name not in registered:
            continue
        kept[name] = rec
    return kept


def prune_connect_errors(root=None) -> dict:
    """Forget the failures of servers that no longer exist (folder deleted, or entry removed from the config).

    Run whenever the builder lists its servers and whenever a failure is recorded, so a folder deleted outside
    the page never leaves a stale line in `hearthside check`. The file is removed once it holds nothing."""
    path = connect_errors_path(root)
    doc = _read_json(path)
    if not isinstance(doc, dict):
        return {}
    kept = _live_connect_errors(doc, root)
    if kept != doc:
        try:
            if kept:
                _write_json(path, kept)
            else:
                path.unlink()
        except OSError:
            pass                       # a stale report is not worth failing anything over
    return kept


def record_connect_error(name, error, root=None) -> None:
    """Remember (or clear, with error=None) the last start failure of a builder server.

    data/ is git-ignored and read by the launcher's pre-flight, which runs in another process. The message is
    redacted here too, so a server that prints a key in its traceback never writes it to disk."""
    path = connect_errors_path(root)
    doc = _live_connect_errors(_read_json(path), root)
    before = dict(doc)
    if error:
        doc[str(name)] = {"error": redact(str(error))[:600], "at": _now()}
    else:
        doc.pop(str(name), None)
    if doc == before:
        return
    try:
        if doc:
            _write_json(path, doc)
        elif path.exists():
            path.unlink()
    except OSError:
        pass                       # a report is not worth failing a turn over


def last_connect_errors(root=None) -> dict:
    """{name: {error, at}} of builder servers whose last start failed ({} when nothing is known).

    Stale entries are filtered out here too, before any write has pruned the file."""
    doc = _live_connect_errors(_read_json(connect_errors_path(root)), root)
    return {name: rec for name, rec in doc.items()
            if isinstance(rec.get("error"), str) and rec["error"]}


def scrubbed_env() -> dict:
    """A server subprocess's environment: the minimum a Python process needs, and none of Hearthside's secrets.

    Nothing is inherited wholesale: the brain's own environment holds API keys and Hermes's key, so every variable
    is dropped unless it is on the allowlist and does not look like a credential."""
    env = {key: value for key, value in os.environ.items()
           if key in _ENV_KEEP and not _ENV_SECRET.search(key)}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env
