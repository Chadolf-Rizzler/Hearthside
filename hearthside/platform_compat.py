"""Platform differences in one place (stdlib only): venv layout, data dirs, process trees; no third-party import."""


from __future__ import annotations

import errno
import os
import re
import shutil
import signal
import time
from pathlib import Path


# ── paths ────────────────────────────────────────────────────────────────────────────────────────────────────────
def venv_python(folder) -> Path:
    """The interpreter of a virtual environment: bin/python."""
    return Path(folder) / "bin/python"


def venv_python_for_platform(path) -> Path:
    """A venv interpreter from a config file: a Windows Scripts/python.exe maps to bin/python when that exists."""
    path = Path(path)
    if path.is_file():
        return path
    parts = list(path.parts)
    if path.name == "python.exe" and "Scripts" in parts:
        cut = len(parts) - 1 - parts[::-1].index("Scripts")
        other = Path(*parts[:cut], "bin", "python")
        return other if other.is_file() else path
    return path


def data_home(app: str = "Hearthside") -> Path:
    """Where a user's data goes: $XDG_DATA_HOME/<app> (or ~/.local/share/<app>)."""
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / app


def config_home(app: str = "Hearthside") -> Path:
    """Where a user's configuration goes: $XDG_CONFIG_HOME/<app> (or ~/.config/<app>)."""
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / app


def local_path(value) -> str:
    """A path from a config file as this system reads it: a Windows-written path uses '/' instead of backslashes."""
    return str(value).replace("\\", "/")


def expand_vars(value) -> str:
    """%NAME% (as Windows writes it, and as the shipped examples are written) and $NAME, expanded on every platform."""
    text = os.path.expanduser(str(value).strip())
    text = os.path.expandvars(text)
    return re.sub(r"%([A-Za-z_][A-Za-z0-9_()]*?)%", lambda m: os.environ.get(m.group(1), m.group(0)), text)


# ── starting processes ──────────────────────────────────────────────────────────────────────────────────────────
def popen_kwargs() -> dict:
    """Extra Popen() arguments for a service: its own process group (start_new_session), so kill_tree() can stop it
    and everything it started with one signal."""
    return {"start_new_session": True}


def install_signals() -> None:
    """SIGTERM (hearthside/__main__.py stop, a service manager) and SIGHUP (the terminal window closing) run the same
    cleanup as Ctrl+C (they raise KeyboardInterrupt, as SIGINT does)."""

    def _raise(signum, _frame):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP"):
        try:
            signal.signal(getattr(signal, name), _raise)
        except (AttributeError, OSError, ValueError):
            pass


# ── processes on this machine ───────────────────────────────────────────────────────────────────────────────────
def list_processes() -> list:
    """[{pid, ppid, name, exe, cmd}] for every process this user can see, from /proc."""
    return _list_processes_proc()


def _read_text(path: Path) -> str:
    try:
        return path.read_text("utf-8", errors="replace")
    except OSError:
        return ""


def _exe_of(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return ""


def _cmd_of(pid: int) -> str:
    """The command line of a process, as one string (its arguments joined by spaces)."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return " ".join(part.decode("utf-8", "replace") for part in raw.split(b"\0") if part)


def _ppid_of(pid: int) -> int:
    text = _read_text(Path(f"/proc/{pid}/stat"))
    close = text.rfind(")")
    if close < 0:
        return 0
    fields = text[close + 2:].split()
    try:
        return int(fields[1])
    except (IndexError, ValueError):
        return 0


def _list_processes_proc() -> list:
    base = Path("/proc")
    if not base.is_dir():
        return []
    out = []
    for entry in base.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        comm = _read_text(entry / "comm").strip()
        exe = _exe_of(pid)
        out.append({"pid": pid, "ppid": _ppid_of(pid), "name": comm or os.path.basename(exe),
                    "exe": exe, "cmd": _cmd_of(pid)})
    return out


def process_group(pid) -> int:
    """The process group a pid belongs to (0 when it is gone)."""
    try:
        return os.getpgid(int(pid))
    except (OSError, ValueError):
        return 0


def wait_gone(pid, timeout: float) -> bool:
    """True when the process has ended within timeout seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(int(pid), 0)
        except OSError as error:
            if error.errno != errno.EPERM:
                return True
        else:
            if not Path(f"/proc/{pid}").exists():
                return True
        time.sleep(0.1)
    return not Path(f"/proc/{pid}").exists()


def kill_tree(pid, grace: float = 5.0) -> None:
    """Stop a process and the children it started: SIGTERM to its process group (each service is started in its own
    session, see popen_kwargs), then SIGKILL after `grace` seconds."""
    pid = int(pid)
    if pid <= 1:
        return
    group = process_group(pid)
    ours = os.getpgrp()

    def send(signum):
        try:
            if group > 1 and group != ours:
                os.killpg(group, signum)          # the whole tree: it was started in its own session
            else:
                os.kill(pid, signum)              # not ours to group-kill (a reused pid, a hand-started service)
        except OSError:
            pass

    send(signal.SIGTERM)
    if wait_gone(pid, grace):
        return
    send(signal.SIGKILL)
    wait_gone(pid, 2.0)


def listeners() -> dict:
    """{port: pid} for every listening TCP socket this user can see: /proc/net/tcp* (the socket inode matched to the
    process that holds it in /proc/<pid>/fd)."""
    return _listeners_proc()


def parse_proc_net_tcp(text: str) -> list:
    """[(port, inode)] of the LISTEN sockets in /proc/net/tcp or tcp6 (state 0A). The local address is HEX:PORT."""
    out = []
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 10 or parts[3] != "0A":
            continue
        try:
            port = int(parts[1].rsplit(":", 1)[1], 16)
            inode = int(parts[9])
        except (IndexError, ValueError):
            continue
        if 0 < port <= 65535 and inode:
            out.append((port, inode))
    return out


def socket_owners() -> dict:
    """{socket inode: pid} from /proc/<pid>/fd (the processes this user may look into)."""
    owners = {}
    for entry in Path("/proc").iterdir() if Path("/proc").is_dir() else []:
        if not entry.name.isdigit():
            continue
        try:
            fds = list((entry / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:["):
                try:
                    owners.setdefault(int(target[8:-1]), int(entry.name))
                except ValueError:
                    continue
    return owners


def _listeners_proc() -> dict:
    found = {}
    for name in ("tcp", "tcp6"):
        found.update(dict(parse_proc_net_tcp(_read_text(Path("/proc/net") / name))))
    owners = socket_owners()
    return {port: owners[inode] for port, inode in found.items() if inode in owners}


# ── her setup command, in the shell the person has ──────────────────────────────────────────────────────────────
def setup_command() -> str:
    """The command that installs her environments and models and then her voice (scripts/install.py), as the person types it."""
    return "python -m scripts.install"


# ── small helpers used by the setup scripts ─────────────────────────────────────────────────────────────────────
def python_on_path(*names) -> list:
    """The interpreters found on PATH among `names` (python3.11, python3.12), in the order given."""
    return [shutil.which(name) for name in names if shutil.which(name)]
