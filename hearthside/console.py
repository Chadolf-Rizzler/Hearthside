"""The launcher console: colours, the dashboard marker, text fitted to a width."""


import errno
import json
import logging
import os
import shutil
import socket
import sys
import threading
import time
import unicodedata
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from hearthside import platform_compat as compat
from hearthside import config as state


# ── console primitives ───────────────────────────────────────────────────────────────────
RESET, BOLD, DIM = '\x1b[0m', '\x1b[1m', '\x1b[2m'
COLOR = {'ok': '\x1b[32m', 'warn': '\x1b[33m', 'err': '\x1b[31m', 'off': '\x1b[90m', 'info': '\x1b[36m'}

SPINNER = '◐◓◑◒'

_print_lock = threading.Lock()


def log(text):
    """The launcher's own trail (data/logs/launcher.log): what it stopped, started and saw die — the dashboard
    shows only the present state."""
    try:
        state.LOGS.mkdir(parents=True, exist_ok=True)
        with open(state.LOGS / 'launcher.log', 'a', encoding='utf-8') as handle:
            handle.write(f'{datetime.now():%Y-%m-%d %H:%M:%S} [{os.getpid()}] {text}\n')
    except OSError:
        pass


def dot(level):
    return f"{COLOR.get(level, '')}{'○' if level == 'off' else '●'}{RESET}"


def display_width(text):
    return sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else (0 if unicodedata.combining(ch) else 1) for ch in text)


def fit(text, width):
    """Cut plain text to a display width (CJK counts double) with an ellipsis."""
    text = ' '.join(str(text or '').split())
    if display_width(text) <= width:
        return text
    out, used = [], 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
        if used + w > max(0, width - 1):
            break
        out.append(ch)
        used += w
    return ''.join(out) + '…'


def pad(text, width):
    return text + ' ' * max(0, width - display_width(text))


def shown(path):
    """A path as the person types it: relative to this folder when it is inside it. os.path, not pathlib: the
    pre-flight prints paths, and Path would refuse to build a WindowsPath on Linux."""
    try:
        text = os.path.realpath(os.fspath(path))
        base = os.path.realpath(os.fspath(state.ROOT))
        rel = os.path.relpath(text, base)
        return str(path) if rel == os.pardir or rel.startswith(os.pardir + os.sep) else rel
    except (ValueError, OSError, TypeError):
        return str(path)


# ── The dashboard, the plain summary and the page opener.
# ── the dashboard ────────────────────────────────────────────────────────────────────────
class Dashboard(threading.Thread):
    """Redraws one screen in place: header, pre-flight (what is not green), one row per service."""

    def __init__(self, state):
        super().__init__(daemon=True, name='dashboard')
        self.state = state
        self.stop_flag = threading.Event()
        self.frame = 0
        self.out = sys.stdout

    def run(self):
        self.out.write('\x1b[?25l\x1b[2J')
        self.out.flush()
        while not self.stop_flag.is_set():
            try:
                self.draw()
            except Exception:
                logging.getLogger(__name__).debug("the dashboard frame failed to draw", exc_info=True)
            self.frame += 1
            time.sleep(0.12)
        try:
            self.draw()
        finally:
            self.out.write('\x1b[?25h\n')
            self.out.flush()

    def compose(self, width):
        st = self.state
        rows = []
        clock = f'{datetime.now():%H:%M:%S}'
        phase = st.get('phase', '')
        head = f" {BOLD}{state.APP}{RESET}  {st.get('url', '')}  {DIM}{clock}{RESET}"
        rows.append((head, pad(f' {state.APP}  {st.get("url", "")}  {clock}', 0)))
        rows.append((f" {DIM}{phase}{RESET}", ' ' + phase))
        grace = st.get('grace')
        if grace is not None:
            text = ('stopped the previous instance: ' + ', '.join(sorted(set(grace.values())))) if grace else 'no previous instance running'
            rows.append((f"  {dot('ok')} grace            {text}", f'  * grace            {text}'))
        services = st.get('services', [])
        # tts is one of her core components: it stays with the embedder, the brain and speech, never apart
        groups = (('Services', [s for s in services if s.kind != 'core' and s.name != 'tts']),
                  ('Core', [s for s in services if s.kind == 'core' or s.name == 'tts']))
        for title, items in groups:
            if not items:
                continue
            rows.append((f" {BOLD}{title}{RESET}", ' ' + title))
            for svc in items:
                marker, _level, desc = svc.light(self.frame)
                rows.append((f"  {marker} {pad(fit(svc.name, 16), 16)} {fit(desc, width - 23)}", f'  * {svc.name} {desc}'))
        llm = st.get('llm') or []
        if llm:
            rows.append((f" {BOLD}LLM{RESET}", ' LLM'))
            for level, name, detail in llm:
                rows.append((f"  {dot(level)} {pad(fit(name, 20), 20)} {fit(detail, width - 27)}",
                             f'  * {name} {detail}'))
        rows.append(('', ''))
        where = os.path.join('data', 'logs', '<name>.log')
        rows.append((f" {DIM}Ctrl+C stops everything started here · full output: {where} · spinning = launching or working{RESET}", ''))
        return rows

    def draw(self):
        width, height = shutil.get_terminal_size((110, 32))
        rows = self.compose(max(60, width))
        visible = rows[:max(1, height - 1)]
        frame = '\x1b[H' + '\n'.join(text + '\x1b[K' for text, _plain in visible) + '\x1b[J'
        with _print_lock:
            self.out.write(frame)
            self.out.flush()


def plain_summary(screen):
    """After the dashboard closes (or when stdout is not a console): the final state as plain lines."""
    lines = [f"{state.APP}  {screen.get('url', '')}  {datetime.now():%Y-%m-%d %H:%M:%S}"]
    for svc in screen.get('services', []):
        _marker, level, desc = svc.light(0)
        lines.append(f"  [{level}] {svc.name}: {desc}")
    for level, name, detail in screen.get('llm') or []:
        lines.append(f"  [{level}] {name}: {detail}")
    return '\n'.join(lines)


class PageOpener:
    """Opens the web UI once, when the speech gateway answers: right after the start, or later, when a slow first start
    (new environments spend a minute or more on their first imports) answers after its start timeout."""

    def __init__(self, url, speech, enabled=True, opener=None):
        self.url, self.speech, self.done = url, speech, not enabled
        self.opener = opener or webbrowser.open

    def check(self):
        """Open the page now if speech is up and it was not opened yet; True when it did."""
        if self.done or self.speech.state != 'up':
            return False
        self.done = True
        self.opener(self.url)
        return True


# ── Small probes: ports, HTTP JSON, interpreters, .env files.
# ── small probes ─────────────────────────────────────────────────────────────────────────
def port_open(port, host='127.0.0.1', timeout=0.5):
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, int(port))) == 0


def bind_state(port, host='127.0.0.1'):
    """'' when a server could bind the port right now (a plain bind, as hers do), 'in use' when a program holds it,
    else the error. A connect cannot tell the two apart on a port nothing answers on."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
        return ''
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            return 'in use'
        return f'{type(error).__name__}: {error}'
    finally:
        sock.close()


def http_json(url, timeout=2):
    try:
        with urlopen(url, timeout=timeout) as response:
            body = response.read()
    except Exception:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return {'_text': body.decode('utf-8', 'replace')}


def resolve(path):
    path = Path(compat.local_path(path))     # a settings.json written on Windows reads the same on Linux
    path = path if path.is_absolute() else state.ROOT / path
    return compat.venv_python_for_platform(path)     # ... and names this platform's venv interpreter (bin/python)


def read_env(path):
    values = {}
    try:
        for raw in Path(path).read_text('utf-8', errors='replace').splitlines():
            text = raw.strip()
            if not text or text.startswith('#') or '=' not in text:
                continue
            key, value = text.split('=', 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


# ── The pre-flight report: one check per line, saved for the health light of her pages.
# ── pre-flight ───────────────────────────────────────────────────────────────────────────
class Report:
    def __init__(self, printer=None):
        self.checks = []
        self.printer = printer

    def add(self, level, name, detail):
        self.checks.append({'level': level, 'name': name, 'detail': detail})
        if self.printer:
            self.printer(level, name, detail)

    def count(self, level):
        return sum(1 for c in self.checks if c['level'] == level)

    def save(self):
        state.LOGS.mkdir(parents=True, exist_ok=True)
        state.PREFLIGHT.write_text(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), 'checks': self.checks,
                                         'summary': {k: self.count(k) for k in ('ok', 'warn', 'err')}},
                                        ensure_ascii=False, indent=2), 'utf-8')
