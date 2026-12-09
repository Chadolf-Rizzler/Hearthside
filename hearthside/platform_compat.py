"""Platform differences in one place: venv layout, data dirs, process trees, port owners.

psutil is used when it is installed (Linux, macOS and Windows all work); the stdlib `/proc` readers below are the
fallback for a Linux machine where it is not. Nothing here imports torch or any of her runtimes.
"""


from __future__ import annotations

import contextlib
import errno
import os
import re
import signal
import subprocess
import time
from pathlib import Path

try:                                   # the cross-platform reader; optional so a bare checkout still checks ports
    import psutil as _psutil
except Exception:                      # not installed (or an unusable build): Linux keeps its /proc reader
    _psutil = None

# the errors a per-process lookup raises for a process that ended or belongs to someone else
_PROC_ERRORS = (_psutil.NoSuchProcess, _psutil.AccessDenied, _psutil.ZombieProcess) if _psutil is not None else ()


# ── paths ────────────────────────────────────────────────────────────────────────────────────────────────────────
def venv_python(folder) -> Path:
    """The interpreter of a virtual environment: bin/python, or Scripts\\python.exe on Windows.

    The folder is not required to exist yet; whichever layout is present decides. A POSIX machine that only has a
    Windows-written environment still finds it, and a Windows machine that only has `bin/python` finds that.
    """
    folder = Path(folder)
    posix = folder / "bin" / "python"
    windows = folder / "Scripts" / "python.exe"
    if os.name == "nt":
        return windows if windows.is_file() or not posix.is_file() else posix
    return posix if posix.is_file() or not windows.is_file() else windows


def venv_python_for_platform(path) -> Path:
    """A venv interpreter from a config file: Scripts/python.exe and bin/python map to whichever one exists."""
    path = Path(path)
    if path.is_file():
        return path
    parts = list(path.parts)
    if path.name == "python.exe" and "Scripts" in parts:
        cut = len(parts) - 1 - parts[::-1].index("Scripts")
        other = Path(*parts[:cut], "bin", "python")
        return other if other.is_file() else path
    if path.name == "python" and "bin" in parts:
        cut = len(parts) - 1 - parts[::-1].index("bin")
        other = Path(*parts[:cut], "Scripts", "python.exe")
        return other if other.is_file() else path
    return path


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
    """Extra Popen() arguments for a service, so kill_tree() can stop it and everything it started.

    POSIX: a new session (setsid), which is what makes one process-group signal reach the whole tree. Windows has no
    sessions: a new process group, and kill_tree() walks the children instead."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)}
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
    """[{pid, ppid, name, exe, cmd}] for every process this user can see: psutil where installed, else /proc."""
    if _psutil is not None:
        return _list_processes_psutil()
    return _list_processes_proc()


def _list_processes_psutil() -> list:
    """The same list on Linux, macOS and Windows. A process this user may not look into is skipped, not fatal."""
    out = []
    for proc in _psutil.process_iter(["pid", "ppid", "name", "exe", "cmdline"]):
        try:
            info = proc.info
            out.append({"pid": int(info["pid"]), "ppid": int(info.get("ppid") or 0),
                        "name": str(info.get("name") or ""), "exe": str(info.get("exe") or ""),
                        "cmd": " ".join(str(part) for part in (info.get("cmdline") or []))})
        except (ValueError, TypeError, *_PROC_ERRORS):
            continue
    return out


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
    """The process group a pid belongs to (0 when it is gone, or on a platform without process groups)."""
    if not hasattr(os, "getpgid"):
        return 0
    try:
        return os.getpgid(int(pid))
    except (OSError, ValueError):
        return 0


def pid_exists(pid) -> bool:
    """Whether a process id is alive. Never sends a real signal: on Windows os.kill(pid, 0) would end the process."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if _psutil is not None:
        return bool(_psutil.pid_exists(pid))
    if os.name == "nt":
        return False                  # no psutil on Windows: nothing safe to probe with
    try:
        os.kill(pid, 0)
    except OSError as error:
        return error.errno == errno.EPERM
    return True


def _gone(pid) -> bool:
    if not pid_exists(pid):
        return True
    # a zombie still answers kill(0) until its parent reaps it; without psutil, /proc is what tells them apart
    if _psutil is None and os.name != "nt":
        return not Path(f"/proc/{pid}").exists()
    return False


def wait_gone(pid, timeout: float) -> bool:
    """True when the process has ended within timeout seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _gone(pid):
            return True
        time.sleep(0.1)
    return _gone(pid)


def _kill_tree_windows(pid: int, grace: float) -> None:
    """Windows has no process groups to signal: stop the children first, then the process itself."""
    if _psutil is not None:
        try:
            parent = _psutil.Process(pid)
            victims = parent.children(recursive=True) + [parent]
        except Exception:
            victims = []
        for victim in victims:
            with contextlib.suppress(Exception):
                victim.terminate()
        _, alive = _psutil.wait_procs(victims, timeout=grace)
        for victim in alive:
            with contextlib.suppress(Exception):
                victim.kill()
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       timeout=grace + 5, check=False)      # the last resort: Windows' own tree kill


def kill_tree(pid, grace: float = 5.0) -> None:
    """Stop a process and the children it started: SIGTERM to its process group (each service is started in its own
    session, see popen_kwargs), then SIGKILL after `grace` seconds. Windows walks the children (psutil, else taskkill)."""
    pid = int(pid)
    if pid <= 1:
        return
    if os.name == "nt":
        _kill_tree_windows(pid, grace)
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
    """{port: pid} for every listening TCP socket this user can see: psutil where installed (Linux, macOS,
    Windows), else /proc/net/tcp* matched to /proc/<pid>/fd."""
    if _psutil is not None:
        found = _listeners_psutil()
        if found is not None:
            return found
    return _listeners_proc()


def _listeners_psutil():
    """{port: pid} from psutil; None when the OS refuses the socket table (the /proc reader then answers)."""
    try:
        connections = _psutil.net_connections(kind="tcp")
    except (OSError, RuntimeError, AttributeError):
        return None
    found = {}
    for conn in connections:
        if conn.status != _psutil.CONN_LISTEN or not conn.laddr or not conn.pid:
            continue
        address = conn.laddr
        port = int(getattr(address, "port", 0) or (address[1] if len(address) > 1 else 0) or 0)
        if 0 < port <= 65535:
            found[port] = int(conn.pid)
    return found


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
