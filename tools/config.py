"""The tool layer's shared records, created once here and changed in place; nothing in this module acts."""


from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from hearthside import paths
from hearthside import config


HEARTHSIDE = paths.ROOT
SECTION = "tools"       # in config/settings.json

AGENT_TOOLS = frozenset({"ask", "status", "answer", "stop"})
TERMINAL = ("done", "failed", "stopped")
_STATE_NAMES = {"running": "running", "waiting_approval": "waiting for approval", "waiting_question": "waiting for his answer",
                "done": "done", "failed": "failed", "stopped": "stopped"}
AGENT_SYSTEM_TOOLS = frozenset({"status", "health"})   # the brain's own plumbing on an agent bridge; never offered to the clerk

_LOG = deque(maxlen=120)          # {ts, turn_id, server, tool, arguments, ok, result, ms, outcome, quote}
_JOBS = {}                        # "server:job" -> job record (agent delegations)
_HEALTH = {}                      # server -> {"ok", "reason", "detail", "version", "at"}  (agent probes, see tools_health)
_AUTOSTART = {}                   # server -> {"attempts", "last", "proc", "cmd", "started_at", "error"}  (see tools_autostart)
_RELAY_QUEUE = deque()            # (note, context, reply_lang, attempts, key, tag) waiting for a quiet moment
_DELIVERIES = []                  # relay turns started and not yet known to be spoken (see tools_relay)
_DIALOGUE = deque(maxlen=200)     # the tool dialogue: what she told her helpers and what they said back (Use page)

_ctx = None                       # the brain's AppContext, set by tools.routes.register_tools


# ── The "tools" section of config/settings.json: enabled servers, clerk role and limits.
_cache = {"sig": None, "doc": None}
_cfg_lock = threading.Lock()


_OLD_BRIDGE = ("hearthside_agents", "hearthside.agents", "tools.bridge")


def modern_agent_entries(servers):
    """Rewrite agent entries kept from the earlier layouts: `-m hearthside_agents` and `-m hearthside.agents` are now
    `-m tools`, and the old bridge folder is the project folder."""
    changed = False
    for scfg in servers.values():
        if not isinstance(scfg, dict):
            continue
        args = scfg.get("args")
        if isinstance(args, list) and any(a in _OLD_BRIDGE for a in args):
            scfg["args"] = ["tools" if a in _OLD_BRIDGE else a for a in args]
            changed = True
        cwd = str(scfg.get("cwd") or "").replace("\\", "/").rstrip("/")
        if cwd.endswith("servers/hearthside-agents") or cwd == "../servers/hearthside-agents":
            scfg["cwd"] = "."
            changed = True
    if changed:
        print("[tools] the \"tools\" section still names an earlier agent bridge; using `python -m tools`")
    return servers


def _config():
    """mtime-gated load of the "tools" section with last-good retention."""
    default = {"enabled": False, "clerk_role": "surface", "limits": {}, "mcpServers": {}}
    with _cfg_lock:
        sig = (config.settings_mtime(HEARTHSIDE), config.mcp_servers_mtime(HEARTHSIDE))
        if sig == _cache["sig"] and _cache["doc"] is not None:
            return _cache["doc"]
        try:
            raw = config.read_section(SECTION, HEARTHSIDE)
            if raw is None:                    # no section: the tool layer is off
                _cache["sig"], _cache["doc"] = None, None
                return default
            raw.setdefault("enabled", False)
            raw.setdefault("clerk_role", "surface")
            raw.setdefault("limits", {})
            raw["mcpServers"] = config.load_mcp_servers(HEARTHSIDE) or {}     # only config/mcp_servers.json
            modern_agent_entries(raw.get("mcpServers") or {})
            _cache["sig"], _cache["doc"] = sig, raw
        except Exception as error:
            print(f"[tools] config unreadable, keeping last good: {error}")
    return _cache["doc"] or default


def _save_config(doc: dict):
    doc = dict(doc)
    servers = doc.pop("mcpServers", None)
    if servers is not None:
        config.write_mcp_servers(servers, HEARTHSIDE)
    config.write_section(SECTION, doc, HEARTHSIDE)
    with _cfg_lock:
        _cache["sig"] = None


def _limits():
    lim = _config().get("limits") or {}

    def num(key, default, lo, hi):
        try:
            return min(hi, max(lo, float(lim.get(key, default))))
        except (TypeError, ValueError):
            return default
    return {"max_calls": int(num("max_calls_per_turn", 3, 1, 10)),
            "call_timeout": num("call_timeout_s", 20, 3, 120),
            "poll_interval": num("poll_interval_s", 2.5, 1, 30)}


# ── Reading the clerk's reply.
def _parse_llm_json(text):
    """Tolerant JSON object extraction: code fences, prose around the object, trailing commas."""
    if not isinstance(text, str) or not text.strip():
        return None
    body = text.strip()
    fence = re.search(r"```(?:json|JSON)?\s*(\{.*?\})\s*```", body, re.S)
    if fence:
        body = fence.group(1)
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    candidate = body[start:end + 1]
    for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
        try:
            doc = json.loads(attempt, strict=False)
            return doc if isinstance(doc, dict) else None
        except Exception:
            continue
    return None


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", text or "", flags=re.UNICODE).lower()


def quote_ok(quote, user_text: str) -> bool:
    """The clerk's quote must be the user's own words from this turn (punctuation/space-insensitive)."""
    if not isinstance(quote, str):
        return False
    normalized, haystack = _norm(quote), _norm(user_text)
    return len(normalized) >= 2 and normalized in haystack


# ── Her outbox and the tool dialogue.
TYPE_MS_PER_CHAR = 26
TYPE_MS_MAX = 2600
_SEND_LOCK = threading.Lock()
_EVENT_KINDS = {"progress": "progress", "text": "text", "question": "question", "approval": "approval",
                "done": "result", "failed": "error", "stopped": "stopped"}


def _say(server: str, who: str, kind: str, text, job=None, **extra) -> dict:
    """One line of the tool dialogue. who: persona (her words to the helper) · agent (the helper's words back) ·
    you (a Tools-page click) · system (the brain itself: not sent, retracted…)."""
    entry = {"ts": round(time.time(), 3), "server": server, "job": job, "who": who, "kind": kind,
             "text": ("" if text is None else str(text))[:2000]}
    entry.update({k: v for k, v in extra.items() if v is not None})
    _DIALOGUE.append(entry)
    return entry


def _typing_ms(text) -> int:
    """How long her bubble takes to type `text` (the same rule as web/static/js/use.js: the shown line, ≤220 characters)."""
    shown = re.sub(r"\s+", " ", str(text or "").replace("**", "").replace("__", "")).strip()[:220]
    return min(TYPE_MS_MAX, len(shown) * TYPE_MS_PER_CHAR)


def _type_and_send(server: str, line: str, send, kind: str = "ask", job=None, **extra):
    """She types `line` to the helper, then sends: send() runs the moment the typing is done; returns
    (send()'s result, the dialogue entry). Typing is serialized, so her outbox is a queue."""
    with _SEND_LOCK:
        ms = _typing_ms(line)
        entry = _say(server, "persona", kind, line, job=job, typing_ms=ms, **extra)
        time.sleep(ms / 1000.0)
    return send(), entry


def _command_line(server: str, scfg: dict, tool: str, arguments: dict, agent: bool) -> str:
    """What she types to the helper: a task in her words for an agent, a plain instruction for a device."""
    if agent and tool == "ask":
        context = str(arguments.get("context") or "")
        return str(arguments.get("task") or "") + (f"\n(context: {context})" if context else "")
    return f"{tool} {json.dumps(arguments, ensure_ascii=False)}"


def _note_events(job: dict, events) -> None:
    """Bridge events newer than the job's cursor become dialogue lines. A step of the bridge's own
    ("sent", "started"…) keeps its `internal` mark: the transcript shows it, the paper doll does not."""
    for event in events or []:
        if not isinstance(event, dict):
            continue
        kind = _EVENT_KINDS.get(str(event.get("kind") or ""))
        text = str(event.get("text") or "").strip()
        if kind is None or (not text and kind not in ("result", "error", "stopped")):
            continue
        _say(job["server"], "agent", kind, text or {"result": "(nothing came back)", "error": "no reason given", "stopped": "stopped"}[kind],
             job=job["job"], internal=True if event.get("internal") else None)


def _user_name() -> str:
    name = _ctx.user_name if _ctx is not None else None
    return name if isinstance(name, str) and name.strip() else "the user"
