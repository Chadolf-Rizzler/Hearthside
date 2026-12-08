"""Processes on this machine, and the grace cleanup of an earlier instance."""


import json
import os
import sys
import time
from pathlib import Path
from hearthside import platform_compat as compat
from hearthside import config as state
from hearthside.console import log
from hearthside.config import her_ports


# ── processes on this machine (/proc, in platform_compat) ──
def list_processes():
    return compat.list_processes()


def listeners():
    """port -> pid for every listening TCP port this user can see."""
    return compat.listeners()


def kill_tree(pid):
    """Stop a process and its children (SIGTERM then SIGKILL to its process group)."""
    compat.kill_tree(pid)


# ── grace: stop an earlier instance of this folder ───────────────────────────────────────
def interpreter():
    """This install's app interpreter, normalized for comparison."""
    try:
        return os.path.normcase(str(Path(sys.executable).resolve())).lower()
    except OSError:
        return os.path.normcase(str(sys.executable)).lower()


def same_interpreter(process, wanted):
    """Whether a process runs on the interpreter `wanted` (its own `exe`, when it cannot be resolved)."""
    exe = process.get('exe') or ''
    if not exe:
        return False
    try:
        exe = os.path.normcase(str(Path(exe).resolve())).lower()
    except OSError:
        exe = os.path.normcase(str(exe)).lower()
    return exe == wanted


def core_command(command):
    """True for this folder's launcher or one of its core modules on a command line."""
    text = (command or '').lower()
    return state.LAUNCHER_MARK in text or any(module in text for module in state.CORE_MODULES)


def own_pids(procs):
    """pids of this folder's running Hearthside: its core modules under this install's interpreter, plus the
    services this folder's launcher recorded in data/logs/instance.json."""
    mine = interpreter()
    pids = {p['pid'] for p in procs if p['cmd'] and same_interpreter(p, mine) and core_command(p['cmd'])}
    recorded = []
    try:
        if state.INSTANCE.exists():
            recorded = json.loads(state.INSTANCE.read_text('utf-8')).get('processes') or []
    except (OSError, ValueError, AttributeError):   # no instance file yet, or a torn one
        pass
    by_pid = {p['pid']: p for p in procs}
    for entry in recorded:
        live = by_pid.get(int(entry.get('pid') or 0)) if isinstance(entry, dict) else None
        exe = str(entry.get('exe') or '').lower() if live else ''
        if live and exe and (live['exe'].lower() == exe or exe in live['cmd'].lower()):
            pids.add(live['pid'])
    return pids


def grace_cleanup(procs):
    me, parent = os.getpid(), os.getppid()
    victims = {}
    try:
        previous = json.loads(state.INSTANCE.read_text('utf-8')) if state.INSTANCE.exists() else {}
    except Exception:
        previous = {}
    by_pid = {p['pid']: p for p in procs}
    # the previous launcher itself (`python -m hearthside`)
    old_launcher = by_pid.get(int(previous.get('launcher_pid') or 0))
    if old_launcher and old_launcher['pid'] not in (me, parent) and old_launcher['name'].lower().startswith('python') \
            and state.LAUNCHER_MARK in old_launcher['cmd'].lower():
        victims[old_launcher['pid']] = 'launcher'
    for entry in previous.get('processes') or []:
        live = by_pid.get(int(entry.get('pid') or 0))
        exe = str(entry.get('exe') or '').lower()
        if live and live['pid'] not in (me, parent) and exe and (live['exe'].lower() == exe or exe in live['cmd'].lower()):
            victims[live['pid']] = entry.get('name') or 'service'
    my_exe = str(Path(sys.executable).resolve()).lower()
    for p in procs:
        if p['pid'] in (me, parent) or not p['name'].lower().startswith('python'):
            continue
        command = p['cmd'].lower()
        if core_command(command) and p['exe'].lower() == my_exe:
            victims.setdefault(p['pid'], 'core')
        elif state.LAUNCHER_MARK in command and p['exe'].lower() == my_exe:
            victims.setdefault(p['pid'], 'launcher')      # another launcher run from this install's own interpreter
    for pid, name in victims.items():
        log(f'grace: stopping previous {name} (pid {pid})')
        kill_tree(pid)
    if victims:
        time.sleep(2.0)
    try:
        state.INSTANCE.unlink()
    except OSError:
        pass
    return victims


# ── Window close, log-off and shutdown: stop what this launcher started.
def install_close_handler():
    """Ctrl+C keeps its normal path; SIGTERM (hearthside stop, a service manager) and SIGHUP (the terminal window
    closed) run the same cleanup as Ctrl+C."""
    compat.install_signals()


# ── hearthside stop: what this folder started, and nothing else.
def port_hints(out=print):
    """After a stop: which of her ports a python still holds, and whose it is. A component started from an
    administrator window is invisible to a normal one, so it survives the stop above. Nothing is stopped by port."""
    try:
        cfg = json.loads((state.settings_file()).read_text('utf-8-sig'))
    except (OSError, ValueError):
        return
    held, me, procs = listeners(), os.getpid(), {p['pid']: p for p in list_processes()}
    for port in her_ports(cfg):
        pid = held.get(port)
        live = procs.get(pid) or {}
        if not pid or pid == me or not str(live.get('name') or '').lower().startswith('python'):
            continue
        command = str(live.get('cmd') or '').lower()
        if not command:
            out(f'Still running: python pid {pid} holds port {port} and its command line cannot be read (another '
                f'user) — stop it from that account.')
        elif str(state.ROOT).lower() in command:
            out(f'Still running: python pid {pid} of this Hearthside holds port {port}; it could not be stopped.')
        else:
            out(f'Port {port} is held by python pid {pid}, which is not this folder\'s Hearthside: left alone.')


def stop_running(out=print):
    """`hearthside stop`: stop what this folder started (the victims grace_cleanup finds), naming each one, then say
    which of her ports a python still holds. Exit code: 0 stopped, 3 nothing was running from this folder."""
    victims = grace_cleanup(list_processes())
    for pid, name in victims.items():
        out(f'Stopped PID {pid}: {name}')
    if not victims:
        out(f'{state.APP} is not running from this folder.')
    else:
        out(f'{state.APP}: stopped {len(victims)} process(es) started from this folder.')
        time.sleep(2.0)              # let them release their ports before looking
    port_hints(out)
    return 0 if victims else 3
