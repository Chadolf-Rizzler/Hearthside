"""Launcher: checks, starts, watches and stops Hearthside and the services it uses.

  uv run python -m hearthside.setup.launch check    the review before starting, with what to fix (exit 1: blocking)
  uv run python -m hearthside.setup.launch start    clean up, check, start in order, watch (Ctrl-C stops all)
  uv run python -m hearthside.setup.launch stop     stops a running launcher (or what a crashed one left)
  uv run python -m hearthside.setup.launch status

Other services (a model server, the speech server) are machine configuration, not content: they are
listed in data/launcher.json (the installer adds the ones it installs):

  {"services": [{"name": "tts", "command": ["/path/python", "tools/api_server.py", "--listen", "127.0.0.1:8080"],
                 "cwd": "/path/fish-speech", "health": "http://127.0.0.1:8080/v1/health", "needs": [],
                 "restart": true, "optional": true}]}

They start in the order their `needs` give, each once the ones it needs answer; Hearthside comes
last. A service with `restart` is restarted when it exits or stops answering (with a growing delay, at
most 5 times in 10 minutes). An `optional` one that fails never stops the others.

Processes are found again through pid files in data/run/, and a pid is only ever signalled if its
command line (/proc) is still exactly the one started: a reused pid is never killed. Each service
runs in its own process group, so what it starts stops with it. Output goes to data/logs/<name>.log.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Annotated, Callable
from urllib.parse import urlsplit

import httpx
from pydantic import Field, StringConstraints, TypeAdapter, ValidationError

from ..atomic import atomic_write
from ..content.schemas import Strict

Arg = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
MAX_RESTARTS, RESTART_WINDOW = 5, 600.0
HEALTH_FAILURES = 3  # health checks missed in a row before a restart


class Service(Strict):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    command: list[Arg] = Field(min_length=1, max_length=100)
    cwd: str = Field("", max_length=4096)
    env: dict[Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")], Arg] = Field({}, max_length=50)
    health: str = Field("", max_length=2000)  # http(s) address answering 2xx when ready; empty: alive is enough
    start_timeout: float = Field(60.0, gt=0, le=1800)
    needs: list[str] = Field([], max_length=20)
    restart: bool = True
    optional: bool = False


class Config(Strict):
    services: list[Service] = Field([], max_length=20)


class ConfigError(Exception):
    pass


def load_config(data_dir: Path) -> Config:
    """Never quarantined: the person writes this file, a mistake is shown and fixed, not moved aside."""
    path = Path(data_dir) / "launcher.json"
    try:
        return TypeAdapter(Config).validate_json(path.read_bytes())
    except FileNotFoundError:
        return Config()
    except ValidationError as e:
        fields = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
        raise ConfigError(f"{path}: {fields}") from None
    except (ValueError, OSError) as e:
        raise ConfigError(f"{path}: {e}") from None


def app_service(port: int) -> Service:
    return Service(name="hearthside", command=[sys.executable, "-m", "hearthside"],
                   health=f"http://127.0.0.1:{port}/health", start_timeout=60)


def order(services: list[Service]) -> list[Service]:
    """Each service after the ones it needs. Raises ValueError on an unknown name or a cycle."""
    by_name = {s.name: s for s in services}
    if len(by_name) != len(services):
        raise ValueError("two services have the same name")
    done: list[Service] = []
    visiting: set[str] = set()

    def visit(s: Service):
        if s in done:
            return
        if s.name in visiting:
            raise ValueError(f"{s.name}: its needs go round in a circle")
        visiting.add(s.name)
        for n in s.needs:
            if n not in by_name:
                raise ValueError(f"{s.name}: needs an unknown service {n!r}")
            visit(by_name[n])
        visiting.discard(s.name)
        done.append(s)

    for s in services:
        visit(s)
    return done


# --- processes -------------------------------------------------------------------------------

def cmdline(pid: int) -> list[str] | None:
    """The process's arguments, None if it is gone or cannot be read (only Linux has /proc)."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return raw.rstrip(b"\0").decode(errors="replace").split("\0") if raw else None


def ours(pid: int, command: list[str]) -> bool:
    return cmdline(pid) == command


def _group_signal(pid: int, sig) -> None:
    try:
        if os.name == "nt":
            os.kill(pid, signal.SIGTERM)  # shortcut: no process groups on Windows, its children may stay
        else:
            os.killpg(pid, sig)  # started with start_new_session: its pid is its group
    except (ProcessLookupError, PermissionError):
        pass


def stop_pid(pid: int, wait: float = 10.0) -> None:
    _group_signal(pid, signal.SIGTERM)
    end = time.monotonic() + wait
    while time.monotonic() < end and cmdline(pid) is not None and not _zombie(pid):
        time.sleep(0.1)
    if cmdline(pid) is not None and not _zombie(pid):
        _group_signal(pid, getattr(signal, "SIGKILL", signal.SIGTERM))


def _zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] == "Z"
    except (OSError, IndexError):
        return True


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        return httpx.get(url, timeout=timeout).is_success
    except httpx.HTTPError:
        return False


def port_free(port: int) -> bool:
    import socket
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


# --- the review before starting ------------------------------------------------------------------

Check = tuple[str, str, str]  # level (ok, warn, error), what, how to fix


def preflight(services: list[Service], data_dir: Path, content_dir: Path, port: int, running: bool = False) -> list[Check]:
    from ..content.loader import Content
    from ..settings import Settings
    out: list[Check] = [("ok", f"Python {sys.version.split()[0]}", "")]
    try:
        order(services)
    except ValueError as e:
        out.append(("error", f"data/launcher.json: {e}", "fix the services' needs"))
    for s in services:
        exe = s.command[0]
        found = shutil.which(exe, path=os.environ.get("PATH")) or (Path(s.cwd or ".") / exe).is_file()
        level = "warn" if s.optional else "error"
        if not found:
            out.append((level, f"service {s.name}: program not found: {exe}", "install it, or fix data/launcher.json"))
        elif s.cwd and not Path(s.cwd).is_dir():
            out.append((level, f"service {s.name}: folder not found: {s.cwd}", "fix its cwd in data/launcher.json"))
        else:
            out.append(("ok", f"service {s.name}", ""))
    if not running and not port_free(port):
        out.append(("error", f"port {port} is already in use", "stop the other program, or set HEARTHSIDE_PORT"))
    try:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        probe = Path(data_dir) / ".write-test"
        probe.write_text("")
        probe.unlink()
        out.append(("ok", f"data folder {data_dir}", ""))
    except OSError:
        out.append(("error", f"data folder {data_dir} is not writable", "check its permissions or HEARTHSIDE_DATA"))
    settings = Settings()
    path = Path(data_dir) / "settings.json"
    if path.exists():
        try:
            settings = Settings.model_validate_json(path.read_bytes())
        except (ValueError, OSError):
            out.append(("warn", "data/settings.json is unreadable", "it will be set aside and the defaults used"))
    content = Content(Path(content_dir))
    errors = [i for i in content.issues if i.level == "error"]
    warnings = len(content.issues) - len(errors)
    out.append(("warn" if content.issues else "ok", f"customization: {len(errors)} errors, {warnings} warnings",
                "see the Customization problems page" if content.issues else ""))
    served = {urlsplit(s.health).netloc for s in services if s.health}  # started by the launcher: not up yet
    roles = settings.roles
    for name in ("fast", "considered", "muse", "memory", "embeddings"):
        role = getattr(roles, name)
        if not role.url:
            if name == "fast":
                out.append(("warn", "no model server for replies", "set it in the settings page"))
            continue
        if urlsplit(role.url).netloc in served:
            out.append(("ok", f"model role {name}: started by the launcher", ""))
        elif http_ok(f"{role.url}/models"):
            out.append(("ok", f"model role {name} answers", ""))
        else:
            out.append(("warn", f"model role {name}: {role.url} does not answer", "start that server, or fix the address"))
    if settings.tts.url and urlsplit(settings.tts.url).netloc not in served:
        ok = http_ok(f"{settings.tts.url}/v1/health")
        out.append(("ok" if ok else "warn", f"speech server {settings.tts.url}" + ("" if ok else " does not answer"),
                    "" if ok else "start it, or add it to data/launcher.json"))
    optional = [("faster_whisper", "speech recognition", "uv sync --extra voice"),
                ("pywebpush", "phone notifications", "uv sync --extra push")]
    for module, what, fix in optional:
        try:
            __import__(module)
            out.append(("ok", what, ""))
        except ImportError:
            out.append(("warn", f"{what}: not installed (optional)", fix))
    for tool, what in (("pdftotext", "PDF documents"), ("tesseract", "scanned documents")):
        if not shutil.which(tool):
            out.append(("warn", f"{what}: {tool} not found (optional)", "install poppler-utils / tesseract-ocr"))
    if settings.telegram.enabled and not settings.telegram.token:
        out.append(("warn", "messaging is on but has no token", "set it in the settings page"))
    return out


def report(checks: list[Check], out: Callable[[str], None] = print) -> bool:
    marks = {"ok": "ok  ", "warn": "!   ", "error": "FAIL"}
    for level, what, fix in checks:
        out(f"{marks[level]} {what}" + (f"  ->  {fix}" if fix else ""))
    errors = sum(level == "error" for level, _, _ in checks)
    out(f"{errors} blocking problem(s)." if errors else "Ready to start.")
    return not errors


# --- running ---------------------------------------------------------------------------------

class Running:
    def __init__(self, service: Service, proc: subprocess.Popen):
        self.service, self.proc = service, proc
        self.restarts: deque[float] = deque()
        self.missed = 0
        self.given_up = False
        self.next_try = 0.0


class Launcher:
    def __init__(self, services: list[Service], data_dir: Path, out: Callable[[str], None] = print,
                 backoff: float = 2.0, poll: float = 2.0, health_every: float = 10.0):
        self.services, self.out = order(services), out
        self.run_dir, self.logs = Path(data_dir) / "run", Path(data_dir) / "logs"
        self.data_dir = Path(data_dir)
        self.backoff, self.poll, self.health_every = backoff, poll, health_every
        self.running: dict[str, Running] = {}
        self.stopping = False

    # --- leftovers ---
    def pidfiles(self) -> list[Path]:
        return sorted(self.run_dir.glob("*.pid")) if self.run_dir.is_dir() else []

    def cleanup(self, content_dir: Path | None = None) -> None:
        """What a previous launch left: its processes (only if their command line still matches), its
        pid files, and half-written data files. Refuses if a launcher is still running."""
        for f in self.pidfiles():
            try:
                rec = json.loads(f.read_text())
                pid, command = int(rec["pid"]), list(rec["command"])
            except (ValueError, KeyError, TypeError, OSError):
                f.unlink(missing_ok=True)
                continue
            if f.stem == "launcher":
                if pid != os.getpid() and ours(pid, command):
                    raise RuntimeError(f"a launcher is already running (pid {pid}): stop it first")
            elif ours(pid, command):
                self.out(f"stopping {f.stem} left from a previous launch (pid {pid})")
                stop_pid(pid)
            f.unlink(missing_ok=True)
        # Nothing of ours runs now: a .tmp left by atomic_write is a write a crash interrupted.
        for root in (self.data_dir, content_dir):
            if not root or not Path(root).is_dir():
                continue
            for tmp in Path(root).rglob(".*.tmp"):
                if "tools" not in tmp.relative_to(root).parts[:1]:  # tool programs' own homes are theirs
                    tmp.unlink(missing_ok=True)

    def _record(self, name: str, pid: int, command: list[str]) -> None:
        atomic_write(self.run_dir / f"{name}.pid", json.dumps({"pid": pid, "command": command}))

    # --- one service ---
    def spawn(self, s: Service) -> subprocess.Popen:
        self.logs.mkdir(parents=True, exist_ok=True)
        log = open(self.logs / f"{s.name}.log", "ab")
        try:
            proc = subprocess.Popen(s.command, cwd=s.cwd or None, env={**os.environ, **s.env}, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        finally:
            log.close()
        self._record(s.name, proc.pid, s.command)
        return proc

    def healthy(self, r: Running) -> bool:
        if r.proc.poll() is not None:
            return False
        return http_ok(r.service.health) if r.service.health else True

    def start(self, s: Service) -> bool:
        """Starts one service and waits until it answers (or, with no health address, stays up 1 s)."""
        try:
            proc = self.spawn(s)
        except OSError as e:
            self.out(f"{s.name}: cannot start ({e.strerror})")
            return False
        r = self.running[s.name] = self.running.get(s.name) or Running(s, proc)
        r.proc, r.missed = proc, 0
        end = time.monotonic() + (s.start_timeout if s.health else 1.0)
        while time.monotonic() < end and not self.stopping:
            if proc.poll() is not None:
                self.out(f"{s.name}: exited at once (code {proc.returncode}), see {self.logs / (s.name + '.log')}")
                return False
            if s.health and http_ok(s.health, timeout=1.0):
                self.out(f"{s.name}: ready")
                return True
            time.sleep(0.2)
        if s.health or proc.poll() is not None:
            self.out(f"{s.name}: not ready after {s.start_timeout:g} s, see {self.logs / (s.name + '.log')}")
            return False
        self.out(f"{s.name}: started")
        return True

    def stop(self, name: str) -> None:
        r = self.running.pop(name, None)
        if r and r.proc.poll() is None:
            stop_pid(r.proc.pid)
            r.proc.wait(timeout=5)
        (self.run_dir / f"{name}.pid").unlink(missing_ok=True)

    # --- all ---
    def start_all(self) -> bool:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._record("launcher", os.getpid(), cmdline(os.getpid()) or [])
        for s in self.services:
            if self.stopping:
                return False
            if not self.start(s):
                if s.optional:
                    self.out(f"{s.name} is optional: going on without it")
                    self.stop(s.name)
                    continue
                self.out("stopping everything")
                self.stop_all()
                return False
        return True

    def stop_all(self) -> None:
        self.stopping = True
        for s in reversed(self.services):
            if s.name in self.running:
                self.out(f"stopping {s.name}")
                self.stop(s.name)
        (self.run_dir / "launcher.pid").unlink(missing_ok=True)

    def watch_once(self, now: float, check_health: bool) -> None:
        for name, r in list(self.running.items()):
            if r.given_up or not r.service.restart:
                continue
            alive = r.proc.poll() is None
            if alive and check_health and r.service.health:
                r.missed = 0 if http_ok(r.service.health) else r.missed + 1
            if alive and r.missed < HEALTH_FAILURES:
                continue
            if now < r.next_try:
                continue
            while r.restarts and now - r.restarts[0] > RESTART_WINDOW:
                r.restarts.popleft()
            if len(r.restarts) >= MAX_RESTARTS:
                self.out(f"{name}: failed {MAX_RESTARTS} times in {RESTART_WINDOW / 60:g} minutes, giving up")
                r.given_up = True
                continue
            self.out(f"{name}: " + ("stopped answering" if alive else f"exited (code {r.proc.returncode})") + ", restarting")
            if alive:
                stop_pid(r.proc.pid)
            r.restarts.append(now)
            r.next_try = now + min(self.backoff * 2 ** (len(r.restarts) - 1), 60.0)
            self.start(r.service)

    def watch(self) -> None:
        last_health = time.monotonic()
        while not self.stopping:
            time.sleep(self.poll)
            now = time.monotonic()
            due = now - last_health >= self.health_every
            if due:
                last_health = now
            self.watch_once(now, due)


def launcher_running(data_dir: Path) -> int:
    """The pid of a running launcher (checked by its command line), else 0."""
    try:
        rec = json.loads((Path(data_dir) / "run" / "launcher.pid").read_text())
        pid, command = int(rec["pid"]), list(rec["command"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    return pid if pid != os.getpid() and ours(pid, command) else 0


def status(data_dir: Path, out: Callable[[str], None] = print) -> None:
    run = Path(data_dir) / "run"
    files = sorted(run.glob("*.pid")) if run.is_dir() else []
    if not files:
        out("nothing is running")
    for f in files:
        try:
            rec = json.loads(f.read_text())
            up = ours(int(rec["pid"]), list(rec["command"]))
        except (ValueError, KeyError, TypeError, OSError):
            up = False
        out(f"{f.stem}: " + (f"running (pid {rec['pid']})" if up else "not running (stale record)"))


def stop(data_dir: Path, out: Callable[[str], None] = print) -> bool:
    """Asks the running launcher to stop everything; without one, stops what is left."""
    if pid := launcher_running(data_dir):
        os.kill(pid, signal.SIGTERM)
        end = time.monotonic() + 60
        while time.monotonic() < end and launcher_running(data_dir) == pid:
            time.sleep(0.2)
        stopped = launcher_running(data_dir) != pid
        out("stopped" if stopped else "the launcher did not stop in time")
        return stopped
    Launcher([], data_dir, out).cleanup()
    out("stopped what a previous launch left")
    return True


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m hearthside.setup.launch", description="Start, watch and stop Hearthside.")
    p.add_argument("action", choices=["check", "start", "stop", "status"])
    a = p.parse_args(argv)
    port = int(os.environ.get("HEARTHSIDE_PORT", "8765"))
    data_dir = Path(os.environ.get("HEARTHSIDE_DATA", "data")).absolute()
    content_dir = Path(os.environ.get("HEARTHSIDE_CONTENT", "user-content")).absolute()
    os.environ.update(HEARTHSIDE_DATA=str(data_dir), HEARTHSIDE_CONTENT=str(content_dir))  # services may cd elsewhere
    if a.action == "status":
        status(data_dir)
        return 0
    if a.action == "stop":
        return 0 if stop(data_dir) else 1
    try:
        services = [*load_config(data_dir).services, app_service(port)]
    except ConfigError as e:
        print(f"FAIL {e}")
        return 1
    if a.action == "start":
        try:
            Launcher([], data_dir).cleanup(content_dir)  # first: a leftover would hold the port
        except RuntimeError as e:
            print(f"FAIL {e}")
            return 1
    if not report(preflight(services, data_dir, content_dir, port, running=bool(launcher_running(data_dir)))):
        return 1
    if a.action == "check":
        return 0
    launcher = Launcher(services, data_dir)

    def on_signal(_sig, _frame):
        launcher.stopping = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    if not launcher.start_all():
        return 1
    print(f"Hearthside: http://127.0.0.1:{port}  (Ctrl-C to stop)")
    launcher.watch()
    launcher.stop_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
