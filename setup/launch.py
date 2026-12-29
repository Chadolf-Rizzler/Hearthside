"""Launcher: checks, starts, watches and stops Hearthside and the services it uses.

  ./hearthside.sh check    the review before starting, with what to fix (exit 1: blocking)
  ./hearthside.sh          clean up, check, start in order, watch (Ctrl-C stops all)
  ./hearthside.sh stop     stops a running launcher (or what a crashed one left)
  ./hearthside.sh status
  ./hearthside.sh diagnose a zip for a bug report, without anything private (diagnose.py)
  ./hearthside.sh update   [--check] [--yes] brings this copy up to date (update.py)

Other services (a model server, the speech server) are machine configuration, not content: they are
listed in data/launcher.json (the installer adds the ones it installs):

  {"services": [{"name": "tts", "command": ["/path/python", "tools/api_server.py", "--listen", "127.0.0.1:8080"],
                 "cwd": "/path/fish-speech", "health": "http://127.0.0.1:8080/v1/health", "needs": [],
                 "restart": true, "optional": true}]}

They start in the order their `needs` give, each once the ones it needs answer; Hearthside comes
last. A service with `restart` is restarted when it exits or stops answering (with a growing delay, at
most 5 times in 10 minutes). An `optional` one that fails never stops the others.

Processes are found again through pid files in data/run/, and a pid is only ever signalled if its
command line (psutil) is still exactly the one started: a reused pid is never killed. A service is
stopped with every process it started (processes.py). On Windows each runs in a new process group, so
a Ctrl-C in the console reaches the launcher only, which stops them in order. Output goes to
data/logs/<name>.log.
"""

from setup.messages import INSTALL, LAUNCH, Check, Messages, language, require_python

require_python(INSTALL)

# ruff: noqa: E402  the imports come after the check: an old Python stops above, with the fix
import argparse
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import webbrowser
from collections import deque
from pathlib import Path
from typing import Annotated, Callable
from urllib.parse import urlsplit

import httpx
from pydantic import Field, StringConstraints, TypeAdapter, ValidationError

try:
    import psutil

    from core import processes
except ImportError:  # an install from before psutil: ./hearthside.sh never syncs
    _say = Messages()
    _say.show(Check("error", _say("old_install"), INSTALL, LAUNCH))
    sys.exit(1)

from core.access import access_code
from core.atomic import atomic_write
from core.paths import CONTENT_DIR, DATA_DIR, PORT, PROJECT
from core.ports import LAST_PORT, find_port, is_hearthside, save_port
from core.settings import Settings
from content.schemas import Strict
from setup.install import components

Arg = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
MAX_RESTARTS, RESTART_WINDOW = 5, 600.0
# The speech servers write the sentences they say: GPT-SoVITS on its standard output, fish-speech through loguru at the
# INFO level (and the values of variables in its errors). The person's conversation stays out of the logs.
QUIET = {"LOGURU_LEVEL": "WARNING", "LOGURU_DIAGNOSE": "NO"}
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
    return Service(name="hearthside", command=[sys.executable, "-m", "core.hearthside"],
                   cwd=str(Path(__file__).resolve().parents[1]),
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
    """The process's arguments, None if it is gone, a zombie or cannot be read."""
    try:
        p = psutil.Process(pid)
        return None if p.status() == psutil.STATUS_ZOMBIE else p.cmdline() or None
    except psutil.Error:
        return None


def _normal(command: list[str]) -> list[str]:
    # Windows rebuilds argv from one command-line string, and paths there ignore case and slash direction.
    return [os.path.normcase(os.path.normpath(a)) for a in command] if os.name == "nt" else command


def ours(pid: int, command: list[str]) -> bool:
    found = cmdline(pid)
    return found is not None and _normal(found) == _normal(command)


def stop_pid(pid: int, wait: float = 10.0) -> None:
    """Stops the process and every process it started."""
    processes.stop(processes.tree(pid), wait)


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        return httpx.get(url, timeout=timeout).is_success
    except httpx.HTTPError:
        return False


# --- the review before starting ------------------------------------------------------------------

def log_command(path: Path) -> str:
    return f'type "{path}"' if os.name == "nt" else f'tail -n 50 "{path}"'


def who_listens() -> str:
    """The command listing the programs that hold ports here."""
    if os.name == "nt":
        return "netstat -ano"
    return "lsof -nP -iTCP -sTCP:LISTEN" if sys.platform == "darwin" else "ss -ltnp"


def read_settings(data_dir: Path) -> Settings:
    """Read only, for the checks: SettingsStore would set an unreadable file aside. Raises ValueError, OSError."""
    path = Path(data_dir) / "settings.json"
    return Settings.model_validate_json(path.read_bytes()) if path.exists() else Settings()


def preflight(services: list[Service], data_dir: Path, content_dir: Path, port: int, running: bool = False,
              say: Messages | None = None, saved_port: int = PORT) -> list[Check]:
    """`port`: the one Hearthside will take (find_port), 0 if none is free; `saved_port`: the one it would have."""
    from content.loader import Content
    say = say or Messages(language(data_dir))
    out = [Check("ok", f"Python {sys.version.split()[0]}"), *components(say, Path(data_dir))]
    try:
        order(services)
    except ValueError as e:
        out.append(Check("error", say("config_bad", detail=e), again=LAUNCH))
    for s in services:
        exe = s.command[0]
        found = shutil.which(exe, path=os.environ.get("PATH")) or (Path(s.cwd or ".") / exe).is_file()
        lacks = exe if not found else s.cwd if s.cwd and not Path(s.cwd).is_dir() else ""
        if lacks:
            out.append(Check("warn" if s.optional else "error", say("service_program", name=s.name, what=lacks),
                             f"{INSTALL} --only tts" if s.name == "tts" else "", LAUNCH))
        else:
            out.append(Check("ok", say("service_ok", name=s.name)))
    if running:
        pass
    elif not port:
        out.append(Check("error", say("ports_taken", first=PORT, last=LAST_PORT), who_listens(), LAUNCH))
    elif is_hearthside(port):
        out.append(Check("error", say("already_running", url=f"http://127.0.0.1:{port}"), f"{LAUNCH} stop", LAUNCH))
    elif port != saved_port:
        out.append(Check("ok", say("port_taken", port=saved_port, new=port)))
    folder = Path(data_dir).absolute()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write-test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        out.append(Check("ok", say("data_ok", folder=folder)))
    except OSError:
        fix = f'icacls "{folder}" /grant "%USERNAME%":F /T' if os.name == "nt" else f'sudo chown -R "$USER" "{folder}"'
        out.append(Check("error", say("data_locked", folder=folder), fix, LAUNCH))
    settings = Settings()
    try:
        settings = read_settings(data_dir)
    except (ValueError, OSError):
        out.append(Check("warn", say("settings_bad")))
    content = Content(Path(content_dir))
    errors = sum(i.level == "error" for i in content.issues)
    out.append(Check("warn", say("content_bad", errors=errors, warnings=len(content.issues) - errors)) if content.issues
               else Check("ok", say("content_ok")))
    served = {urlsplit(s.health).netloc for s in services if s.health}  # started by the launcher: not up yet
    for name in ("fast", "considered", "muse", "memory", "embeddings", "vision"):
        role = getattr(settings.roles, name)
        if getattr(role, "local", False):  # fastembed: the embeddings component's line
            continue
        if not role.url:
            if name == "fast":
                out.append(Check("warn", say("model_none")))
        elif urlsplit(role.url).netloc in served or http_ok(f"{role.url}/models"):
            out.append(Check("ok", say("model_ok", role=name)))
        else:
            out.append(Check("warn", say("model_silent", role=name, url=role.url)))
    if settings.tts.url and urlsplit(settings.tts.url).netloc not in served:
        ok = http_ok(f"{settings.tts.url}{'/docs' if settings.tts_engine == 'gpt-sovits' else '/v1/health'}")  # api_v2 has no health route
        out.append(Check("ok" if ok else "warn", say("voice_ok" if ok else "voice_silent", url=settings.tts.url)))
    if settings.telegram.enabled and not settings.telegram.token:
        out.append(Check("warn", say("telegram_no_token")))
    return out


def report(checks: list[Check], out: Callable[[str], None] = print, say: Messages | None = None) -> bool:
    say = say or Messages()
    for check in checks:
        say.show(check, out)
    errors = sum(c.level == "error" for c in checks)
    out(say("blocked", n=errors) if errors else say("ready"))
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
                 backoff: float = 2.0, poll: float = 2.0, health_every: float = 10.0, say: Messages | None = None):
        self.say = say or Messages(language(data_dir))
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
                rec = json.loads(f.read_text(encoding="utf-8"))
                pid, command = int(rec["pid"]), list(rec["command"])
            except (ValueError, KeyError, TypeError, OSError):
                f.unlink(missing_ok=True)
                continue
            if f.stem == "launcher":
                if pid != os.getpid() and ours(pid, command):
                    raise RuntimeError("a launcher is already running")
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
        speech = s.name == "tts"
        try:
            proc = subprocess.Popen(s.command, cwd=s.cwd or None, env={**os.environ, **(QUIET if speech else {}), **s.env},
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if speech else log, stderr=log,
                                    start_new_session=os.name != "nt",
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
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
            self.say.show(Check("warn", f"{self.say('service_failed', name=s.name)} ({e.strerror})"), self.out)
            return False
        r = self.running[s.name] = self.running.get(s.name) or Running(s, proc)
        r.proc, r.missed = proc, 0
        end = time.monotonic() + (s.start_timeout if s.health else 1.0)
        while time.monotonic() < end and not self.stopping:
            if proc.poll() is not None:
                self.trouble("service_failed", s)
                return False
            if s.health and http_ok(s.health, timeout=1.0):
                self.out(f"{s.name}: ready")
                return True
            time.sleep(0.2)
        if s.health or proc.poll() is not None:
            self.trouble("service_slow", s, n=f"{s.start_timeout:g}")
            return False
        self.out(f"{s.name}: started")
        return True

    def trouble(self, key: str, s: Service, **values) -> None:
        self.say.show(Check("warn" if s.optional else "error", self.say(key, name=s.name, **values),
                            log_command(self.logs / f"{s.name}.log"), LAUNCH), self.out)

    def stop(self, name: str) -> None:
        r = self.running.pop(name, None)
        if r and r.proc.poll() is None:
            stop_pid(r.proc.pid)
            r.proc.wait(timeout=5)
        (self.run_dir / f"{name}.pid").unlink(missing_ok=True)

    # --- all ---
    def start_all(self, services: list[Service]) -> bool:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._record("launcher", os.getpid(), cmdline(os.getpid()) or [])
        for s in services:
            if self.stopping:
                return False
            if not self.start(s):
                if s.optional:
                    self.out(f"      {self.say('going_on', name=s.name)}")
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
                self.trouble("gave_up", r.service, n=MAX_RESTARTS)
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
        rec = json.loads((Path(data_dir) / "run" / "launcher.pid").read_text(encoding="utf-8"))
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
            rec = json.loads(f.read_text(encoding="utf-8"))
            up = ours(int(rec["pid"]), list(rec["command"]))
        except (ValueError, KeyError, TypeError, OSError):
            up = False
        out(f"{f.stem}: " + (f"running (pid {rec['pid']})" if up else "not running (stale record)"))


def stop(data_dir: Path, out: Callable[[str], None] = print) -> bool:
    """Asks the running launcher to stop everything; without one, stops what is left."""
    done = "stopped what a previous launch left"
    if pid := launcher_running(data_dir):
        with contextlib.suppress(psutil.Error):
            psutil.Process(pid).terminate()
        end = time.monotonic() + 60
        while time.monotonic() < end and launcher_running(data_dir) == pid:
            time.sleep(0.2)
        if launcher_running(data_dir) == pid:
            out("the launcher did not stop in time")
            return False
        # On Windows terminate() is TerminateProcess: the launcher could not stop its services itself.
        # shortcut: they are killed, not shut down gracefully; send CTRL_BREAK_EVENT if one needs it
        done = "stopped"
    Launcher([], data_dir, out).cleanup()
    out(done)
    return True


def banner(*lines: str) -> str:
    rule = "=" * max(map(len, lines))
    return "\n".join(["", rule, *lines, rule, ""])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=LAUNCH, description="Start, watch and stop Hearthside.")
    p.add_argument("action", choices=["check", "start", "stop", "status", "diagnose", "update"])
    p.add_argument("--check", action="store_true", help="update: only say whether there is one (exit 2: yes)")
    p.add_argument("--yes", action="store_true", help="update: do not ask")
    a = p.parse_args(argv)
    data_dir, content_dir = DATA_DIR, CONTENT_DIR
    say = Messages(language(data_dir))
    if a.action == "update":
        from setup.update import update
        return update(PROJECT, data_dir, content_dir, check=a.check, yes=a.yes)
    if a.action == "diagnose":
        from setup.diagnose import diagnose
        return diagnose(PROJECT, data_dir, content_dir, say)
    if a.action == "status":
        status(data_dir)
        return 0
    if a.action == "stop":
        return 0 if stop(data_dir) else 1
    try:
        mine = load_config(data_dir).services
    except ConfigError as e:
        say.show(Check("error", say("config_bad", detail=e), again=LAUNCH))
        return 1
    try:
        saved_port = read_settings(data_dir).port
    except (ValueError, OSError):  # said by the review
        saved_port = PORT
    if a.action == "start":
        try:
            Launcher([], data_dir).cleanup(content_dir)  # first: a leftover would hold the port
        except RuntimeError:
            say.show(Check("error", say("already_running", url=f"http://127.0.0.1:{saved_port}"), f"{LAUNCH} stop", LAUNCH))
            return 1
    running = bool(launcher_running(data_dir))
    port = saved_port if running else find_port(saved_port)
    # The optional ones last: the page does not wait for a speech server that takes minutes to load.
    services = [*(s for s in mine if not s.optional), app_service(port), *(s for s in mine if s.optional)]
    if not report(preflight(services, data_dir, content_dir, port, running, say, saved_port), say=say):
        return 1
    if a.action == "check":
        return 0
    if port != saved_port:
        save_port(data_dir, port)  # before the app starts: it reads it there
    launcher = Launcher(services, data_dir, say=say)

    def on_signal(_sig, _frame):
        launcher.stopping = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl-Break
        signal.signal(signal.SIGBREAK, on_signal)
    services = order(services)
    page = next(i for i, s in enumerate(services) if s.name == "hearthside") + 1
    if not launcher.start_all(services[:page]):
        return 1
    moved = [say("port_taken", port=saved_port, new=port)] if port != saved_port else []
    code = access_code(data_dir)
    shown = [say("access_code", code=code)] if sys.stdout.isatty() else []  # a service's output is a log
    print(banner(f"Hearthside: http://127.0.0.1:{port}", *moved, *shown, say("ctrl_c")))
    webbrowser.open(f"http://127.0.0.1:{port}/unlock#{code}")  # no browser (a server, a service): returns False, nothing else
    # shortcut: nothing is restarted until these are up; start them from watch() if that matters
    launcher.start_all(services[page:])
    launcher.watch()
    launcher.stop_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
