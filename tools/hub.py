"""The MCP client: live sessions inside one asyncio loop thread, and every tool they expose — a stdio command
or a streamable-HTTP address; a dead server is retried once, then left alone for 60 s and reported as status."""


from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from tools import config
from tools.config import HEARTHSIDE as _HEARTHSIDE, _AUTOSTART, _HEALTH
from hearthside.config import HERMES
from hearthside import paths
from hearthside.platform_compat import expand_vars as _expand_vars     # the launcher's own expansion


_connect_fail_until = {}          # server -> monotonic time before which we do not retry connecting


def is_hermes_server(name: str) -> bool:
    """The one personal task agent: config/mcp_servers.json's "hermes" entry, nothing else."""
    return name == HERMES


class _Hub:
    """Holds live MCP sessions inside a dedicated asyncio loop thread.
    All public methods are thread-safe and swallow transport errors into status."""

    def __init__(self):
        self.loop = None
        self.thread = None
        self._sessions = {}   # name -> (AsyncExitStack, ClientSession)
        self._errlogs = {}    # name -> TemporaryFile receiving the child's stderr (builder servers only)
        self.tools = {}       # name -> [{name, description, schema}]
        self.status = {}      # name -> {"connected": bool, "error": str|None, "at": ts}
        self._lock = threading.Lock()

    def _ensure_loop(self):
        with self._lock:
            if self.loop is not None and self.thread is not None and self.thread.is_alive():
                return
            self.loop = asyncio.new_event_loop()

            def runner():
                asyncio.set_event_loop(self.loop)
                self.loop.run_forever()

            self.thread = threading.Thread(target=runner, name="hearthside-mcp", daemon=True)
            self.thread.start()

    def _run(self, coro, timeout):
        self._ensure_loop()
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    @staticmethod
    def _import_mcp():
        from mcp import ClientSession, StdioServerParameters  # imported here: the package is optional
        from mcp.client.stdio import stdio_client
        http_client = None
        for mod, attr in (("mcp.client.streamable_http", "streamablehttp_client"),
                          ("mcp.client.streamable_http", "streamable_http_client"),
                          ("mcp.client.sse", "sse_client")):
            try:
                http_client = getattr(__import__(mod, fromlist=[attr]), attr)
                break
            except Exception:
                continue
        return ClientSession, StdioServerParameters, stdio_client, http_client

    @staticmethod
    def _command(cfg):
        """`python` means the brain's own interpreter (it has the mcp SDK); anything else as given."""
        command = str(cfg.get("command") or "")
        if command.lower() in ("python", "python3", "python.exe"):
            return sys.executable
        return command

    @staticmethod
    def _cwd(cfg):
        cwd = cfg.get("cwd")
        if not cwd:
            return None
        from servers_builder import store
        return store.resolve_path(cwd, _HEARTHSIDE) or None

    @staticmethod
    def _launch(cfg):
        """(command, args, cwd) as the server is started. A builder entry ("scrub") has every relative path
        taken from the Hearthside folder, through the same helper the check used — never from the child's cwd."""
        if cfg.get("scrub"):
            from servers_builder import store
            fields = store.launch_fields(cfg, _HEARTHSIDE)
            return fields["command"], fields["args"], fields["cwd"]
        return _Hub._command(cfg), [str(a) for a in (cfg.get("args") or [])], _Hub._cwd(cfg)

    def _child_log(self, name):
        """A file the child's stderr is written to, kept while the session lives (and read if it dies)."""
        handle = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        self._errlogs[name] = handle
        return handle

    def _child_stderr(self, name, limit=800):
        """The tail of what the child wrote to stderr, secrets redacted; closes and forgets the file."""
        handle = self._errlogs.pop(name, None)
        if handle is None:
            return ""
        try:
            from servers_builder import store
            return store.child_output(handle, limit)
        finally:
            handle.close()

    def _drop_child_log(self, name):
        handle = self._errlogs.pop(name, None)
        if handle is not None:
            handle.close()

    async def _connect_async(self, name, cfg):
        from contextlib import AsyncExitStack
        ClientSession, StdioServerParameters, stdio_client, http_client = self._import_mcp()
        await self._close_async(name)
        stack = AsyncExitStack()
        try:
            if cfg.get("url"):
                if http_client is None:
                    raise RuntimeError("this mcp SDK build has no HTTP client transport")
                transport = await stack.enter_async_context(
                    http_client(cfg["url"], headers=cfg.get("headers") or None))
            else:
                if not cfg.get("command"):
                    raise RuntimeError("server needs a command (stdio) or url (http)")
                env = _server_env(name, cfg)
                command, args, cwd = self._launch(cfg)
                kwargs = dict(command=command, args=args, env=env)
                if cwd:
                    try:
                        params = StdioServerParameters(cwd=cwd, **kwargs)
                    except TypeError:
                        params = StdioServerParameters(**kwargs)
                else:
                    params = StdioServerParameters(**kwargs)
                if cfg.get("scrub"):
                    # keep the child's own words: a builder server that dies at startup says why on stderr
                    transport = await stack.enter_async_context(
                        stdio_client(params, errlog=self._child_log(name)))
                else:
                    transport = await stack.enter_async_context(stdio_client(params))
            read, write = transport[0], transport[1]
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            listing = await session.list_tools()
            tools = [{"name": t.name,
                      "description": (getattr(t, "description", "") or "")[:600],
                      "schema": getattr(t, "inputSchema", None) or {}}
                     for t in (listing.tools or [])]
        except BaseException as error:
            stderr = self._child_stderr(name)
            try:
                await stack.aclose()
            except Exception:
                logging.getLogger(__name__).debug("could not close the failed MCP session for %s", name, exc_info=True)
            if stderr:
                raise RuntimeError(f"{error} — stderr: {stderr}") from None
            raise
        self._sessions[name] = (stack, session)
        self.tools[name] = tools
        self.status[name] = {"connected": True, "error": None, "at": time.time()}
        return tools

    async def _close_async(self, name):
        entry = self._sessions.pop(name, None)
        if entry is not None:
            try:
                await entry[0].aclose()
            except Exception:
                logging.getLogger(__name__).debug("could not close the MCP session for %s", name, exc_info=True)
        self._drop_child_log(name)
        self.status[name] = {"connected": False, "error": self.status.get(name, {}).get("error"), "at": time.time()}

    async def _call_async(self, name, tool, arguments, timeout):
        if name not in self._sessions:
            raise RuntimeError(f"server {name!r} is not connected")
        session = self._sessions[name][1]
        result = await asyncio.wait_for(session.call_tool(tool, arguments or {}), timeout)
        texts = []
        for item in (getattr(result, "content", None) or []):
            text = getattr(item, "text", None)
            if isinstance(text, str) and text:
                texts.append(text)
        return ("\n".join(texts).strip() or "(no text result)"), bool(getattr(result, "isError", False))

    def connect(self, name, cfg, timeout=25):
        try:
            tools = self._run(self._connect_async(name, cfg), timeout)
        except BaseException as error:  # includes concurrent.futures.TimeoutError
            message = str(error)[:300]
            self.status[name] = {"connected": False, "error": message, "at": time.time()}
            self.tools.pop(name, None)
            _remember_connect(name, cfg, message)
            raise RuntimeError(message) from None
        _remember_connect(name, cfg, None)
        return tools

    def disconnect(self, name, timeout=10):
        try:
            self._run(self._close_async(name), timeout)
        except BaseException:
            pass            # a disconnect that times out still leaves the session closed

    def ensure_connected(self, name, cfg):
        if name in self._sessions and self.status.get(name, {}).get("connected"):
            return self.tools.get(name, [])
        return self.connect(name, cfg)

    def call(self, name, tool, arguments, timeout):
        try:
            return self._run(self._call_async(name, tool, arguments, timeout), timeout + 5)
        except BaseException as error:
            # one reconnect-and-retry: stdio servers die easily (sleep, crash)
            cfg = (config._config().get("mcpServers") or {}).get(name) or {}
            try:
                self.connect(name, cfg)
                return self._run(self._call_async(name, tool, arguments, timeout), timeout + 5)
            except BaseException:
                raise RuntimeError(str(error)[:300]) from None


HUB = _Hub()


def _server_env(name: str, cfg: dict) -> dict:
    """The environment a stdio server starts with: the brain's, then the entry's own `env`.

    A server Hearthside wrote for herself carries "scrub": true: it gets only its own env and the minimum a Python
    process needs, because the brain's environment holds her API keys and Hermes's."""
    own = {str(k): str(v) for k, v in (cfg.get("env") or {}).items()}
    if cfg.get("scrub"):
        from servers_builder import store
        return {**store.scrubbed_env(), **own}   # the minimum an interpreter needs, none of her secrets
    return {**os.environ, "PYTHONIOENCODING": "utf-8", **own}


def _remember_connect(name: str, cfg: dict, error) -> None:
    """Persist (or clear, with error=None) a builder server's last start failure, for `hearthside check`."""
    if not cfg.get("scrub"):
        return
    try:
        from servers_builder import store
        store.record_connect_error(name, error, _HEARTHSIDE)
    except Exception:
        logging.getLogger(__name__).debug("could not record the builder start failure for %s", name, exc_info=True)


def _active_tools(cfg):
    """[(server, server_cfg, tool_dict)] for enabled servers: every tool they expose is callable.
    A server that fails to connect is left alone for 60 s so a dead server cannot slow every turn."""
    out = []
    now = time.monotonic()
    for name, scfg in (cfg.get("mcpServers") or {}).items():
        if not isinstance(scfg, dict) or not scfg.get("enabled"):
            continue
        if _connect_fail_until.get(name, 0) > now and not HUB.status.get(name, {}).get("connected"):
            continue
        try:
            tools = HUB.ensure_connected(name, scfg)
            _connect_fail_until.pop(name, None)
        except Exception as error:
            _connect_fail_until[name] = now + 60
            print(f"[tools] {name}: connect failed: {error}")
            continue
        for tool in tools:
            out.append((name, scfg, tool))
    return out


# ── Autostart: the brain brings an agent's own process up when it is not running.
_AUTOSTART_GRACE = 90.0           # seconds an agent gets to come up after we launched it
_AUTOSTART_MIN_GAP = 120.0        # never relaunch more often than this
_AUTOSTART_MAX_ATTEMPTS = 3       # per enable cycle (reset by a config save, the Start button, or the agent coming up)


def autostart_config(scfg: dict):
    """Normalized {"command", "args", "cwd", "env"} from scfg["autostart"] (a dict, or one command line); None if unset."""
    raw = (scfg or {}).get("autostart")
    if isinstance(raw, str):
        try:
            parts = shlex.split(raw.strip(), posix=False)
        except ValueError:
            parts = raw.strip().split()
        parts = [p.strip('"') for p in parts]
        raw = {"command": parts[0], "args": parts[1:]} if parts else None
    if not isinstance(raw, dict) or not str(raw.get("command") or "").strip():
        return None
    env = raw.get("env") if isinstance(raw.get("env"), dict) else {}
    return {"command": str(raw["command"]).strip(), "args": [str(a) for a in (raw.get("args") or [])],
            "cwd": str(raw.get("cwd") or "") or None, "env": {str(k): str(v) for k, v in env.items()}}


def launch_path(value: str, command: bool = False) -> str:
    """An autostart path as it is run, by hearthside/__main__.py's launch_path rule: %VARIABLES% expanded, a
    relative path taken from the Hearthside folder, a bare command name (`hermes`) left to the PATH."""
    text = _expand_vars(value)
    if command and not ("/" in text or "\\" in text):
        return text
    if Path(text).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", text) or text.startswith(("\\\\", "//")):
        return text
    return str(_HEARTHSIDE / text)


def _agent_log_path(name: str) -> Path:
    logs = paths.LOGS_DIR
    logs.mkdir(parents=True, exist_ok=True)
    return logs / f"agent-{name}.log"


def _starting_record(name: str, rec: dict, now: float) -> dict:
    if rec.get("error"):
        return {"ok": False, "reason": "start_failed", "version": None, "at": now,
                "detail": f"could not start {name}: {rec['error']}"}
    proc = rec.get("proc")
    if proc is not None and proc.poll() is not None:
        return {"ok": False, "reason": "start_failed", "version": None, "at": now,
                "detail": f"{rec['cmd']} exited with code {proc.returncode} — see data/logs/agent-{name}.log"}
    return {"ok": False, "reason": "starting", "version": None, "at": now,
            "detail": f"starting {name} ({int(now - float(rec.get('started_at') or now))}s): {rec['cmd']}"}


def start_agent(name: str, scfg: dict, *, force: bool = False):
    """Launch the agent's process (config `autostart`) detached from the brain, throttled unless force."""
    cfg = autostart_config(scfg)
    if cfg is None:
        return None
    now = time.time()
    rec = _AUTOSTART.get(name) or {"attempts": 0, "last": 0.0, "proc": None, "cmd": "", "started_at": 0.0, "error": None}
    proc = rec.get("proc")
    if force:
        rec["attempts"] = 0
    else:
        if proc is not None and proc.poll() is None and now - float(rec.get("started_at") or 0) < _AUTOSTART_GRACE:
            return rec
        if rec["attempts"] >= _AUTOSTART_MAX_ATTEMPTS or now - float(rec.get("last") or 0) < _AUTOSTART_MIN_GAP:
            return None
    cmd = [launch_path(cfg["command"], command=True), *(_expand_vars(a) for a in cfg["args"])]
    rec.update({"attempts": rec["attempts"] + 1, "last": now, "started_at": now, "cmd": " ".join(cmd), "error": None})
    try:
        with open(_agent_log_path(name), "ab") as log:
            log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} Hearthside starting {name}: {rec['cmd']}\n".encode("utf-8"))
            kwargs = dict(cwd=launch_path(cfg["cwd"]) if cfg["cwd"] else None,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", **cfg["env"]},
                          stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            else:
                kwargs["start_new_session"] = True
            rec["proc"] = subprocess.Popen(cmd, **kwargs)
        print(f"[tools] {name}: starting agent (pid {rec['proc'].pid}): {rec['cmd']}")
    except Exception as error:
        rec["proc"], rec["error"] = None, f"{type(error).__name__}: {str(error)[:200]}"
        print(f"[tools] {name}: could not start agent: {rec['error']}")
    _AUTOSTART[name] = rec
    _HEALTH[name] = _starting_record(name, rec, now)
    return rec


def _after_unreachable(name: str, scfg: dict | None, record: dict) -> dict:
    """An unreachable probe: launch the agent when autostart is configured; report 'starting' while a launch
    is within its grace period; 'start_failed' once the budget is spent."""
    if not scfg or autostart_config(scfg) is None:
        return record
    now = time.time()
    rec = _AUTOSTART.get(name)
    if rec and rec.get("started_at") and now - float(rec["started_at"]) < _AUTOSTART_GRACE:
        return _starting_record(name, rec, now)
    launched = start_agent(name, scfg)
    if launched is not None:
        return _starting_record(name, launched, now)
    if rec and rec.get("attempts", 0) >= _AUTOSTART_MAX_ATTEMPTS:
        record = dict(record)
        record["reason"] = "start_failed"
        record["detail"] = (f"{name} did not come up after {rec['attempts']} start attempts ({rec.get('cmd')}) — "
                            f"see data/logs/agent-{name}.log; press Start to try again")
    return record


# ── Agent health: is the agent behind a bridge really up.
_HEALTH_TTL = 30.0                # seconds a health probe stays fresh
_HEALTH_TIMEOUT = 8.0             # a `health` call through the bridge must answer within this
_HEALTH_NOTES = {"unreachable": "its program is not running (cannot connect)", "timeout": "it is not responding",
                 "unauthorized": "the key is wrong (API key / token refused)",
                 "http_error": "it returned an error", "starting": "it is starting up and not ready yet",
                 "start_failed": "it failed to start (see data/logs/agent-*.log)",
                 "refused": "it is up but refuses work",
                 "bridge": "the bridge is not responding", "error": "it ran into an error"}
_health_wake = threading.Event()  # set to make the health loop probe now (config saved, Start button)
_health_probe = {"thread": None}
_health_lock = threading.Lock()


def _health_note(record) -> str:
    return _HEALTH_NOTES.get(str((record or {}).get("reason") or ""), "something went wrong on its side")


def probe_health(name: str, scfg: dict | None = None, force: bool = False):
    """Ask the bridge whether Hermes is really up (its `health` tool), cached for
    _HEALTH_TTL seconds unless forced; None for servers without a health tool. Never raises."""
    tools = HUB.tools.get(name) or []
    if not is_hermes_server(name) or not any(t.get("name") == "health" for t in tools):
        return None
    if scfg is None:
        scfg = (config._config().get("mcpServers") or {}).get(name) or {}
    now = time.time()
    cached = _HEALTH.get(name)
    if cached and not force and now - float(cached.get("at") or 0) < _HEALTH_TTL:
        return cached
    try:
        text, is_error = HUB.call(name, "health", {}, _HEALTH_TIMEOUT)
        doc = config._parse_llm_json(text) if not is_error else None
        if not isinstance(doc, dict):
            raise RuntimeError(text[:160])
        record = {"ok": bool(doc.get("ok")), "reason": str(doc.get("reason") or ("ok" if doc.get("ok") else "error")),
                  "detail": str(doc.get("detail") or "")[:300], "version": doc.get("version"), "at": now,
                  "note": str(doc.get("note") or "")[:300] or None}   # e.g. "using session X instead of the configured one"
    except Exception as error:
        record = {"ok": False, "reason": "bridge", "version": None, "at": now,
                  "detail": f"the {name} bridge did not answer the health check: {str(error)[:160]}"}
    if record["ok"]:
        _AUTOSTART.pop(name, None)            # it is up: a fresh start budget for the next time it dies
    elif record["reason"] in ("unreachable", "timeout"):
        record = _after_unreachable(name, scfg, record)
    if record["ok"] != (cached.get("ok") if cached else None):
        print(f"[tools] {name}: {'online' if record['ok'] else 'UNREACHABLE'} — {record['detail']}")
    _HEALTH[name] = record
    return record


def mark_unreachable(name: str, detail: str):
    """A job just died of a connection error: reflect it at once instead of waiting for the next probe."""
    _HEALTH[name] = {"ok": False, "reason": "unreachable", "detail": detail[:300], "version": None, "at": time.time()}


def _kick_health():
    _health_wake.set()


def _ensure_health_thread():
    with _health_lock:
        if _health_probe["thread"] is not None and _health_probe["thread"].is_alive():
            return
        _health_probe["thread"] = threading.Thread(target=_health_loop, daemon=True, name="hearthside-tools-health")
        _health_probe["thread"].start()


def _health_loop():
    """Every _HEALTH_TTL seconds: connect the enabled servers and probe Hermes, so the setup health
    and her capability block know he is down before anyone asks him for something."""
    while True:
        try:
            cfg = config._config()
            if cfg.get("enabled"):
                seen = set()
                for name, scfg, tool in _active_tools(cfg):
                    if name in seen or tool.get("name") != "health":
                        continue
                    seen.add(name)
                    probe_health(name, scfg)
        except Exception as error:
            print(f"[tools] health loop error: {error}")
        _health_wake.wait(_HEALTH_TTL)
        _health_wake.clear()
