"""Her voice and her Live2D model: file checks only."""


import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from hearthside import platform_compat as compat
from hearthside import config as state
from hearthside.console import shown, fit, COLOR, RESET, SPINNER, dot, log
from hearthside.console import http_json, port_open
from hearthside.paths import is_asset_metadata
from hearthside.processes import kill_tree
from hearthside.config import app_python, speech_asr, tts_port, voice_pack
from hearthside.config import read_section


def voice_folder(folder):
    """(level, detail) for a voice in data/voice/: character.json, references/emotions.json
    and, per emotion tag, a reference clip and its transcript (Fish Speech clones from both)."""
    try:
        meta = json.loads((folder / 'character.json').read_text('utf-8-sig'))
    except (OSError, ValueError):
        return 'err', f'{shown(folder)} is not installed (no character.json)'
    # the folder may be data/voice itself (one pack) or a folder per voice: say which voice it is
    label = (str(meta.get('name') or '').strip() if isinstance(meta, dict) else '') or folder.name
    try:
        table = json.loads((folder / 'references' / 'emotions.json').read_text('utf-8-sig'))
    except (OSError, ValueError):
        return 'err', f'{shown(folder)}: references/emotions.json is missing'
    tags = {str(k): v for k, v in table.items() if not str(k).startswith('_') and isinstance(v, dict) and v.get('audio')}
    clips = {str(k).strip().lower() for k, v in tags.items()
             if (folder / 'references' / str(v.get('audio'))).is_file() and str(v.get('text') or '').strip()}
    if not clips:
        return 'err', f'{shown(folder)}: no reference clip with a transcript'
    return ('ok' if len(clips) == len(tags) else 'warn'), f'{label} · {len(clips)}/{len(tags)} emotion clips'


def avatar_folders():
    """[(folder, .model3.json, role, motions)] for every Live2D model in data/model/, in name order."""
    root = state.AVATAR_MODELS
    folders = []
    if root.is_dir():
        folders = ([root] if any(not is_asset_metadata(p) for p in root.glob('*.model3.json')) else []) + \
                  [d for d in sorted(root.iterdir()) if d.is_dir() and not is_asset_metadata(d)]
    out = []
    for folder in folders:
        model3 = sorted(p for p in folder.glob('*.model3.json') if not is_asset_metadata(p)) or \
            sorted(p for p in folder.rglob('*.model3.json') if not is_asset_metadata(p))
        if not model3:
            continue
        try:
            role = (json.loads((folder / 'banks.json').read_text('utf-8-sig')).get('config') or {}).get('role')
        except (OSError, ValueError, AttributeError):
            role = None
        out.append((folder, model3[0], 'agent' if role == 'agent' else None,
                    len([p for p in folder.rglob('*.motion3.json') if not is_asset_metadata(p)])))
    return out


def live2d_models():
    """(level, detail) for the Live2D models she can wear (data/model/ with a .model3.json; an agent avatar does not
    count). None is an error: the Use page's stage stays empty."""
    found = [f"{folder.name} ({model3.name}, {motions} motions)"
             for folder, model3, role, motions in avatar_folders() if role != 'agent']
    if not found:
        return 'err', ('no Live2D model in data/model/: put a Cubism 3/4 model there, its Name.model3.json directly in '
                       'data/model/ or in a folder inside it (data/model/Monika/Monika.model3.json); '
                       f'{state.SETUP} creates the folders and their README.txt')
    return 'ok', ' · '.join(found)


def voice_checks(cfg, services):
    """[(level, name, detail)]: the voice server (installed? running?), her voice files and her Live2D model, each
    with the command that fixes it."""
    out = []
    fix = state.SETUP
    port = tts_port(cfg)
    tts_url = f'http://127.0.0.1:{port}'
    tts = next((s for s in services if s.name == 'tts'), None)      # the one the launcher builds from "tts" port
    weights = state.TTS_FISH / 'checkpoints' / 'fish-speech-1.5'
    missing = ['Fish Speech'] if not state.TTS_FISH_MODULE.is_file() else (
        ['its weights'] if any(not (weights / p).is_file() for p in state.TTS_WEIGHTS) else [])
    if http_json(tts_url + '/ping') is not None:
        # something answers on her voice port: it is used as it is, so it must serve her one voice pack
        listing = http_json(tts_url + '/api/voice')
        voice = listing.get('name') if isinstance(listing, dict) else None
        if voice:
            out.append(('ok', 'TTS (voice)', f'{tts_url} answers'))
        else:
            out.append(('err', 'TTS (voice)', f'port {port} answers but serves no voice (another voice server?) '
                                              f'— stop it, or move this one to another port: tts.port in settings.json'))
    elif tts is None:
        out.append(('err', 'TTS (voice)', f'her voice server is not installed — run {fix}'))
    elif missing:
        out.append(('err', 'TTS (voice)', f'her voice server is incomplete ({missing[0]} missing) — run {fix} again'))
    else:
        out.append(('warn', 'TTS (voice)', f'not running — will be started ({shown(tts.cmd[0])})'))
    pack = voice_pack()
    if pack is not None:
        level, detail = voice_folder(pack)
    else:
        level, detail = 'err', f'no voice pack in {state.TTS_VOICES}'
    out.append((level, 'her voice', detail if level == 'ok' else
                f'{detail} — put one there (character.json, references/emotions.json and a clip + transcript per emotion)'))
    level, detail = live2d_models()
    out.append((level, 'Live2D model', detail))      # the detail says which files to add, not just that one is missing
    return out


# ── The pre-flight checks of this machine: model server, clock, GPUs, models.
MODEL_ROLES = ('surface', 'deep', 'reflection', 'memory_write')


def llm_checks():
    """[(level, name, detail)] for her model servers: each role's provider answers and lists the model that role
    uses. A model typed by hand that its server does not list is a warning, not an error."""
    try:
        doc = read_section('llm', state.ROOT)
        if doc is None:
            raise ValueError('no llm section')
    except Exception:
        return [('warn', 'Model server', 'no model server is set up yet — config/settings.json → llm')]
    default = str(doc.get('base_url') or '').strip().rstrip('/')
    providers = doc.get('providers') if isinstance(doc.get('providers'), dict) else {}
    selections = doc.get('selections') if isinstance(doc.get('selections'), dict) else {}

    def base_of(role):
        entry = providers.get(role) if isinstance(providers.get(role), dict) else {}
        return str(entry.get('base_url') or '').strip().rstrip('/') or default

    # one row per provider, labelled with the roles it serves
    roles_by_base = {}
    for role in MODEL_ROLES:
        base = base_of(role)
        if base:
            roles_by_base.setdefault(base, []).append(role)
    bases = list(roles_by_base)
    if not bases:
        return [('err', 'Model server', 'config/settings.json has no model server address — config/settings.json → llm')]
    out, listed = [], {}
    for base in bases:
        name = 'Model server' if len(bases) == 1 else f'LLM · {", ".join(roles_by_base[base])}'
        try:
            with urlopen(base + '/models', timeout=5) as response:
                listed[base] = {str(m.get('id')) for m in json.loads(response.read()).get('data') or []
                                if isinstance(m, dict)}
            out.append(('ok', name, f'answers at {base}'))
        except HTTPError as error:
            if error.code in (401, 403):
                out.append(('warn', name, f'{base} answers and asks for its API key (enter it in config/settings.json → llm)'))
            else:
                out.append(('warn', name, f'answers at {base} (HTTP {error.code}); its models cannot be listed from here'))
        except Exception:
            out.append(('err', name, f'not answering at {base} — start it (or fix its address in config/settings.json → llm)'))
    for role in MODEL_ROLES:
        model = selections.get(role)
        names = listed.get(base_of(role))
        if not model or names is None:
            continue
        out.append(('ok', f'Model · {role}', str(model)) if model in names else
                   ('warn', f'Model · {role}', f'{model} is not listed by its server (a name typed by hand is fine)'))
    return out


def gpu_info():
    """[{name, driver, total_mb, used_mb, free_mb}] for each NVIDIA GPU (nvidia-smi); [] without one."""
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version,memory.total,memory.used,memory.free',
                              '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in (out or '').splitlines():
        parts = [p.strip() for p in line.split(',')]
        if len(parts) != 5:
            continue
        try:
            gpus.append({'name': parts[0], 'driver': parts[1], 'total_mb': int(float(parts[2])),
                         'used_mb': int(float(parts[3])), 'free_mb': int(float(parts[4]))})
        except ValueError:
            continue
    return gpus


def her_clock(zone_info=None):
    """(level, detail) for her clock: settings.json "app" timezone; the brain needs tzdata even to import."""
    if zone_info is None:
        from zoneinfo import ZoneInfo as zone_info
    try:
        zone = str((read_section('app', state.ROOT) or {}).get('timezone') or 'Asia/Tokyo')
    except Exception as error:
        return 'warn', f'config/settings.json cannot be read ({error}) — the brain falls back to Asia/Tokyo'
    try:
        now = datetime.now(zone_info(zone))
        return 'ok', f'{zone} · {now:%a %H:%M} {now.tzname()}'
    except Exception as error:
        problem = error
    try:
        zone_info('Asia/Tokyo')
    except Exception:
        python = shown(sys.executable)
        return 'err', (f'{python} has no time-zone database (the tzdata package), so the brain cannot start — run the '
                       f'setup again ({state.SETUP}), or {python} -m pip install tzdata')
    return 'warn', f'the "app" timezone {zone!r} is not a time zone ({problem}) — the brain falls back to Asia/Tokyo'


def speech_model_state(cfg):
    """(level, detail) for the speech model: scripts/install_voice.py --speech-model --verify runs in her environment
    and looks in the Hugging Face cache (HF_HOME). None when that environment is not installed (its own row says so)."""
    python = app_python(cfg)
    if not python or not Path(python).is_file():
        return None, None
    _, model, _ = speech_asr(cfg)
    try:
        p = subprocess.run([python, '-X', 'utf8', '-m', 'scripts.install_voice', '--speech-model', model, '--verify'],
                           cwd=str(state.ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=120, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        if p.returncode == 0:
            return 'ok', f'{model} in the Hugging Face cache'
        return 'err', (f'the speech model {model} is not downloaded yet: run {state.SETUP}, or '
                       f'{python} -m scripts.install_voice --speech-model {model}')
    except (OSError, subprocess.SubprocessError) as error:
        return 'err', f'could not check the speech model {model}: {error}'


def messenger_credentials_set():
    """Whether a Telethon userbot login is saved (api_id, api_hash, session), without reading it out."""
    try:
        section = read_section('messengers', state.ROOT) or {}
    except (OSError, ValueError):
        return False
    try:
        api_id = int(section.get('telegram_api_id') or 0)
    except (TypeError, ValueError):
        return False
    return bool(api_id and str(section.get('telegram_api_hash') or '').strip()
                and str(section.get('telegram_session') or '').strip())


def messenger_checks(services, credentials_set):
    """[(level, name, detail)] for Text her (Telegram): off is fine, misconfigured is an error with the fix."""
    label = 'text her (telegram)'
    try:
        doc = state.load_messengers()
    except ValueError as error:
        return [('err', label, f'config/messengers.json is not valid JSON: {error}')]
    if not isinstance(doc, dict) or not doc.get('enabled'):
        return [('ok', label, 'off (Text her is disabled)')]
    telegram = doc.get('telegram') if isinstance(doc.get('telegram'), dict) else {}
    if not telegram.get('enabled'):
        return [('ok', label, 'off (the Telegram channel is disabled)')]
    if not credentials_set:
        return [('err', label, 'no userbot login saved — run python -m messengers.login')]
    if not telegram.get('allowed_user_ids'):
        return [('err', label, 'no allowed user id yet: nobody can message her — message her account and add the id '
                                'in Settings → Text her')]
    svc = next((s for s in services if s.name == 'messengers'), None)
    if svc is None:
        return [('err', label, 'the messenger service is not in the start plan — restart with hearthside start')]
    if svc.is_up():
        light = svc.live or {}
        return [(light.get('level') or 'ok', label, str(light.get('detail') or 'answering'))]
    if not (Path(svc.exe).is_file() or shutil.which(svc.cmd[0])):
        return [('err', label, f'command missing: {svc.cmd[0]} — run {state.SETUP}')]
    return [('warn', label, f'not running — will be started on port {int(telegram.get("port") or state.MESSENGERS_PORT)}')]


def embedder_check(python, model, report):
    """The embedder's own check (memory.embed_server --check: the model loads and the tokenizer answers), run
    in her environment; its last line is the report's."""
    label = 'embedder check'
    try:
        result = subprocess.run([python, '-X', 'utf8', '-m', 'memory.embed_server', '--check', '--model', model],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300,
                                cwd=str(state.ROOT))
    except (OSError, subprocess.SubprocessError) as error:
        report.add('err', label, f'could not run {python}: {error} — run {state.SETUP}')
        return
    # its last line says it all (a traceback ends with the error); long paths are cut at the end, not the start
    lines = [ln.strip() for ln in (result.stdout or result.stderr or '').splitlines() if ln.strip()]
    text = fit(lines[-1], 240) if lines else 'ok'
    if result.returncode != 0:
        report.add('err', label, f'{text} — run {state.SETUP}')
    elif 'not cached yet' in text:
        report.add('warn', label, f'{text} (or run {state.SETUP} to download it now)')
    else:
        report.add('ok', label, text)


# ── Why a component did not start, in words.
def log_since_start(name):
    """data/logs/<name>.log since the launcher's last '--- … starting <name>:' line (its newest start), as lines."""
    try:
        with open(state.LOGS / f'{name}.log', 'rb') as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 262144))
            text = handle.read().decode('utf-8', 'replace')
    except OSError:
        return []
    cut = text.rfind(f' starting {name}: ')
    if cut >= 0:
        text = text[text.rfind('\n', 0, cut) + 1:]
    return text.splitlines()


def start_failure(svc):
    """Why core component svc is not up, in words ('' when nothing specific is known): its own log since its last
    start."""
    lines = log_since_start(svc.name)
    text = '\n'.join(lines)
    for pattern, words in state.START_FAILURES:
        match = pattern.search(text)
        if match:
            return words.format(*match.groups(), setup=state.SETUP, match=fit(match.group(0), 90))
    tail = [line.strip() for line in lines if line.strip() and not line.startswith('---')]
    return f'its log ends with: {fit(tail[-1], 160)}' if tail else ''


def brain_caveat():
    """What keeps a running brain from answering ('' when nothing): a provider down or without a model a role needs.
    Read again each time (settings.json changes under the launcher as she runs)."""
    problems = [(name, detail) for level, name, detail in llm_checks() if level == 'err']
    return ' · '.join(f'the model server: {detail}' if name == 'Model server' else f'{name}: {detail}'
                      for name, detail in problems)


# ── One process of the stack, and the log watcher that feeds its row.
# ── what to run ──────────────────────────────────────────────────────────────────────────
class Service:
    def __init__(self, name, cmd, cwd=None, env=None, health=None, port=None, expect_app=False, expect_ok=False,
                 timeout=60, kind='service', log=None, after=None, url=None, live_light=False):
        self.name, self.cmd, self.cwd = name, [str(c) for c in cmd], str(cwd or state.ROOT)
        self.env, self.health, self.port = dict(env or {}), health, port
        self.expect_app, self.expect_ok, self.timeout, self.kind = expect_app, expect_ok, timeout, kind
        self.log = log or state.LOGS / f'{name}.log'
        self.after, self.url = after, url
        self.live_light = live_light  # its health JSON carries {"light": {level, detail}}: polled while up, shown as its row
        self.live = None
        self.proc = None
        self.started_by_me = False
        self.state = 'off'          # off | starting | up | external | failed | timeout | exited
        self.detail = ''
        self.started_at = None
        self.last_line = ''         # latest meaningful log line (LogWatch)
        self.last_activity = 0.0    # monotonic time of that line
        self.why = ''               # why it is not up, in words (start_failure)
        self.caveat = ''            # up, but she cannot answer: why (the brain row; brain_caveat)
        self.exe = shutil.which(self.cmd[0]) or self.cmd[0]

    def is_up(self):
        if self.health:
            data = http_json(self.health)
            if data is None:
                return False
            if self.live_light:
                self.live = data.get('light') if isinstance(data.get('light'), dict) else None
            if self.expect_app:
                return data.get('app') == state.APP
            if self.expect_ok:
                return bool(data.get('ok'))
            return True
        if self.port:
            return port_open(self.port)
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        self.detail = ''
        if self.is_up():
            self.state, self.detail = 'external', 'running already — started elsewhere, left alone at exit'
            return
        state.LOGS.mkdir(parents=True, exist_ok=True)
        with open(self.log, 'ab') as handle:
            handle.write(f"\n--- {datetime.now():%Y-%m-%d %H:%M:%S} {state.APP} starting {self.name}: {' '.join(self.cmd)}\n".encode('utf-8'))
            handle.flush()
            env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1', **self.env}
            kwargs = dict(cwd=self.cwd, env=env, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                          **compat.popen_kwargs())     # Linux: its own session, so kill_tree stops the whole tree
            try:
                self.proc = subprocess.Popen(self.cmd, **kwargs)
            except OSError as error:
                self.state, self.detail = 'failed', f'could not start: {error}'
                log(f'{self.name}: could not start: {error}')
                return
        self.started_by_me = True
        self.started_at = time.monotonic()
        self.state = 'starting'
        log(f'{self.name}: started pid {self.proc.pid}: {" ".join(self.cmd)}')

    def poll(self):
        """Advance a starting/up service: exited → failed/exited; starting and answering → up; late → timeout."""
        if self.proc is not None and self.started_by_me and self.proc.poll() is not None and self.state in ('starting', 'up', 'timeout'):
            was_up = self.state == 'up'
            self.state = 'exited' if was_up else 'failed'
            self.detail = f'exited with code {self.proc.returncode} — see data/logs/{self.log.name}'
            log(f'{self.name}: {self.detail}')
            return
        if self.state in ('starting', 'timeout') and self.is_up():
            self.state, self.detail = 'up', ''
            log(f'{self.name}: up')
        elif self.state == 'starting' and self.started_at and time.monotonic() - self.started_at > self.timeout:
            self.state, self.detail = 'timeout', f'no answer after {int(self.timeout)}s — still running, see data/logs/{self.log.name}'
            log(f'{self.name}: {self.detail}')

    def wait_up(self, timeout=None, tick=None):
        deadline = time.monotonic() + (timeout or self.timeout)
        while self.state == 'starting' and time.monotonic() < deadline:
            self.poll()
            if tick:
                tick()
            time.sleep(0.4)
        self.poll()
        return self.state in ('up', 'external')

    def stop(self):
        if not self.started_by_me or self.proc is None or self.proc.poll() is not None:
            return
        if self.kind == 'core':
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        else:
            kill_tree(self.proc.pid)

    def busy(self):
        return self.state == 'up' and time.monotonic() - self.last_activity < state.BUSY_WINDOW_S

    def light(self, frame):
        """(marker, level, description) for the dashboard row."""
        if self.state == 'starting':
            age = int(time.monotonic() - (self.started_at or time.monotonic()))
            tail = f' · {self.last_line}' if self.last_line else ''
            return f"{COLOR['warn']}{SPINNER[frame % len(SPINNER)]}{RESET}", 'warn', f'starting… {age}s{tail}'
        if self.state == 'up':
            if self.busy():
                return f"{COLOR['ok']}{SPINNER[frame % len(SPINNER)]}{RESET}", 'ok', f'working · {self.last_line}'
            if self.live and self.live.get('level') in ('ok', 'warn', 'err'):
                return dot(self.live['level']), self.live['level'], str(self.live.get('detail') or '')
            if self.caveat:
                return dot('warn'), 'warn', f'up, but she cannot answer: {self.caveat}'
            where = self.url or self.health or (f'port {self.port}' if self.port else '')
            pid = f'pid {self.proc.pid}' if self.proc is not None else ''
            return dot('ok'), 'ok', ' · '.join(x for x in ('ready', pid, where) if x)
        why = f' — {self.why}' if self.why else ''
        if self.state == 'external':
            if self.caveat:
                return dot('warn'), 'warn', f'{self.detail} — but she cannot answer: {self.caveat}'
            return dot('ok'), 'ok', self.detail
        if self.state == 'timeout':
            return dot('warn'), 'warn', self.detail + why
        if self.state in ('failed', 'exited'):
            return dot('err'), 'err', self.detail + why
        return dot('off'), 'off', self.detail or self.why or 'not started'


class LogWatch(threading.Thread):
    """Follows a service's log: keeps its latest meaningful line and when it arrived (drives "working")."""

    def __init__(self, service):
        super().__init__(daemon=True, name=f'watch-{service.name}')
        self.service = service
        self.stop_flag = threading.Event()
        self.noise = state.NOISE.get(service.name)

    def run(self):
        path = self.service.log
        position = path.stat().st_size if path.exists() else 0
        buffer = b''
        while not self.stop_flag.is_set():
            try:
                size = path.stat().st_size
            except OSError:
                time.sleep(0.5)
                continue
            if size < position:
                position = 0
            if size > position:
                with open(path, 'rb') as handle:
                    handle.seek(position)
                    buffer += handle.read(size - position)
                position = size
                *lines, buffer = buffer.split(b'\n')
                for raw in lines:
                    text = raw.decode('utf-8', 'replace').rstrip('\r').strip()
                    if not text or text.startswith('--- ') or (self.noise and self.noise.search(text)):
                        continue
                    self.service.last_line = re.sub(r'\x1b\[[0-9;]*m', '', text)
                    self.service.last_activity = time.monotonic()
            time.sleep(0.25)
