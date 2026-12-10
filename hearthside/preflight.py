"""What to run, in what order, and the instance record the next launcher reads."""


import json
import os
import re
import shlex
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from hearthside import platform_compat as compat
from hearthside import config as state
from hearthside import console as probes
from hearthside import processes
from hearthside.service import voice_checks
from hearthside.service import embedder_check, her_clock, llm_checks, messenger_checks, messenger_credentials_set, speech_model_state
from hearthside.console import shown
from hearthside.console import resolve, read_env
from hearthside.console import Report
from hearthside.service import Service
from hearthside.config import app_python, speech_asr, tts_port, user_language


def configured_services(cfg):
    """settings.json "services": {name: {enabled, command, cwd, env, health|port, timeout_s, after}}."""
    out = []
    for name, spec in (cfg.get('services') or {}).items():
        if not isinstance(spec, dict) or not spec.get('enabled', True) or not spec.get('command'):
            continue
        cmd = list(spec['command'])
        cmd[0] = str(resolve(cmd[0])) if ('/' in cmd[0] or '\\' in cmd[0]) and not Path(cmd[0]).is_absolute() else cmd[0]
        env = {k: (str(resolve(v)) if isinstance(v, str) and v.startswith(('Hermes', 'vendor', 'data', 'servers')) else str(v))
               for k, v in (spec.get('env') or {}).items()}
        out.append(Service(name, cmd, cwd=resolve(spec.get('cwd') or '.'), env=env, health=spec.get('health'),
                           port=spec.get('port'), timeout=int(spec.get('timeout_s', 60)), after=spec.get('after'),
                           url=spec.get('url')))
    return out


def voice_service(cfg):
    """Her voice server once its environment is installed; None while not, and the pre-flight says to run setup."""
    python = state.TTS_PYTHON
    if not python.is_file():
        return None
    port = tts_port(cfg)
    cmd = [str(python), '-m', 'voice.voice_server', '--port', str(port), '--host', '127.0.0.1']
    return Service('tts', cmd,
                   cwd=state.ROOT, health=f'http://127.0.0.1:{port}/ping', timeout=240,
                   url=f'http://127.0.0.1:{port}')


def messenger_doc():
    """(config/messengers.json, its telegram block); ({}, {}) when the file is absent or unreadable."""
    try:
        doc = state.load_messengers()
    except ValueError:
        return {}, {}
    if not isinstance(doc, dict):
        return {}, {}
    telegram = doc.get("telegram") if isinstance(doc.get("telegram"), dict) else {}
    return doc, telegram


def messenger_port():
    """The chat service's health port while Text her is enabled, else None."""
    doc, telegram = messenger_doc()
    if not (doc.get("enabled") and telegram.get("enabled")):
        return None
    return int(telegram.get("port") or state.MESSENGERS_PORT)


def messenger_service(cfg):
    """The chat service once config/messengers.json enables it with a saved login; None while it is off."""
    doc, telegram = messenger_doc()
    if not (doc.get("enabled") and telegram.get("enabled") and messenger_credentials_set()):
        return None
    python = app_python(cfg)
    if not python:
        return None
    port = int(telegram.get("port") or state.MESSENGERS_PORT)
    env = {"HEARTHSIDE_BRAIN_URL": f"http://127.0.0.1:{int(cfg['brain_port'])}"}
    return Service('messengers', [python, '-u', '-m', 'messengers'], cwd=state.ROOT, env=env,
                   health=f'http://127.0.0.1:{port}/health', expect_ok=True, timeout=60, live_light=True,
                   url=f'http://127.0.0.1:{port}')


def start_plan(cfg, tools):
    """What the launcher starts before the core: (services, Hermes's services)."""
    services = configured_services(cfg)
    voice = voice_service(cfg)
    if voice is not None:
        services.append(voice)
    messengers = messenger_service(cfg)
    if messengers is not None:
        services.append(messengers)
    hermes_services = agent_services(tools) if tools and tools.get('enabled') else []
    return services, hermes_services


def hermes_entry(tools):
    """The one personal task agent: config/mcp_servers.json's "hermes" entry, or None."""
    scfg = ((tools or {}).get('mcpServers') or {}).get(state.HERMES)
    return scfg if isinstance(scfg, dict) else None


def autostart_spec(raw):
    """{"command", "args", "cwd", "env"} from an entry's `autostart`: one command line (quotes keep a path with spaces
    together, as in the brain's tools.autostart_config) or such an object; None when unset."""
    if isinstance(raw, str):
        try:
            parts = shlex.split(raw.strip(), posix=False)
        except ValueError:
            parts = raw.strip().split()
        parts = [p.strip('"') for p in parts]
        raw = {'command': parts[0], 'args': parts[1:]} if parts else None
    if not isinstance(raw, dict) or not str(raw.get('command') or '').strip():
        return None
    env = raw.get('env') if isinstance(raw.get('env'), dict) else {}
    return {'command': str(raw['command']).strip(), 'args': [str(a) for a in (raw.get('args') or [])],
            'cwd': str(raw.get('cwd') or '') or None, 'env': {str(k): str(v) for k, v in env.items()}}


def is_absolute(path):
    return Path(path).is_absolute() or bool(re.match(r'^[A-Za-z]:[\\/]', path)) or path.startswith(('\\\\', '//'))


def launch_path(value, command=False):
    """An autostart path as it is run: %VARIABLES% expanded, relative to this folder, bare names left to PATH."""
    text = compat.expand_vars(value)
    if command and not ('/' in text or '\\' in text):
        return text
    return text if is_absolute(text) else str(state.ROOT / text)


def agent_services(tools):
    """Hermes from its autostart entry, so it comes up here, before the brain needs it."""
    scfg = hermes_entry(tools)
    if scfg is None or not scfg.get('enabled') or not scfg.get('autostart'):
        return []
    auto = autostart_spec(scfg['autostart'])
    if auto is None:
        return []
    env_key, path = state.HERMES_HEALTH
    base = ((scfg.get('env') or {}).get(env_key) or '').rstrip('/')
    health = base + path if base else None
    cmd = [launch_path(auto['command'], command=True), *(os.path.expandvars(a) for a in auto['args'])]
    return [Service(state.HERMES, cmd, cwd=launch_path(auto['cwd']) if auto['cwd'] else state.ROOT,
                    env=auto['env'], health=health, timeout=90, kind='agent',
                    log=state.LOGS / f'agent-{state.HERMES}.log', url=base or None)]


# ── main ─────────────────────────────────────────────────────────────────────────────────
def core_services(cfg, emb):
    ports = [int(cfg['brain_port']), int(cfg['chat_port'])]
    device, model, compute_type = speech_asr(cfg)
    # config/settings.json → app "Language you speak" reaches the recogniser through the same variable. Read when
    # the speech service starts, so a change needs a restart.
    language = user_language(cfg.get('app'))
    env = dict(PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1',
               HEARTHSIDE_BRAIN_HOST='127.0.0.1', HEARTHSIDE_BRAIN_PORT=str(ports[0]),
               HEARTHSIDE_CHAT_URL=f'http://localhost:{ports[1]}',
               HEARTHSIDE_BRAIN_URL=f'http://127.0.0.1:{ports[0]}',
               HEARTHSIDE_HOST='127.0.0.1', HEARTHSIDE_PORT=str(ports[1]),
               HEARTHSIDE_DEVICE=device, HEARTHSIDE_WHISPER_MODEL=model, HEARTHSIDE_COMPUTE_TYPE=compute_type,
               HEARTHSIDE_LANGUAGE=language,
               HEARTHSIDE_TTS_URL=f'http://127.0.0.1:{tts_port(cfg)}')
    if emb:
        env['HEARTHSIDE_EMBEDDING_URL'] = f"http://127.0.0.1:{int(emb['port'])}"
    python = app_python(cfg)
    out = []
    if emb:
        out.append(Service('embedder', [python, '-u', '-m', 'memory.embed_server',
                                        '--port', str(int(emb['port'])), '--model', emb['model'], '--tag', emb['tag'], '--dims', str(int(emb['dims'])),
                                        '--dtype', emb['dtype'], '--device', emb['device']],
                           cwd=state.ROOT, env=env, health=f"http://127.0.0.1:{int(emb['port'])}/health", expect_ok=True,
                           timeout=int(emb['load_timeout_s']), kind='core', url=f"http://127.0.0.1:{int(emb['port'])}"))
    out.append(Service('brain', [python, '-u', '-m', 'brain'], cwd=state.ROOT, env=env,
                       health=f'http://127.0.0.1:{ports[0]}/api/health', expect_app=True, timeout=90, kind='core',
                       url=f'http://127.0.0.1:{ports[0]}'))
    out.append(Service('speech', [python, '-u', '-m', 'web'], cwd=state.ROOT, env=env,
                       health=f'http://127.0.0.1:{ports[1]}/health', expect_app=True, timeout=90, kind='core',
                       url=f'http://localhost:{ports[1]}'))
    return out


def write_instance(all_services):
    state.LOGS.mkdir(parents=True, exist_ok=True)
    state.INSTANCE.write_text(json.dumps({
        'app': state.APP, 'launcher_pid': os.getpid(), 'started_at': datetime.now().isoformat(timespec='seconds'),
        'processes': [{'name': s.name, 'pid': s.proc.pid, 'exe': s.exe, 'cmd': ' '.join(s.cmd), 'kind': s.kind}
                      for s in all_services if s.started_by_me and s.proc is not None and s.proc.poll() is None]},
        ensure_ascii=False, indent=2), 'utf-8')


# ── The pre-flight: what is not ready, without starting anything.
def preflight(cfg, emb, tools, tools_error, services, hermes_services, procs, deep=False, printer=None):
    report = Report(printer)
    python = app_python(cfg)
    host_checks(report, cfg, python, emb)
    port_checks(report, cfg, emb, procs, services)
    media_checks(report, cfg, services)
    service_checks(report, services)
    messenger_rows(report, services)
    scheduler_rows(report)
    knowledge_rows(report)
    tool_checks(report, tools, tools_error, hermes_services)
    if deep:
        deep_checks(report, python, emb)
    return report


def host_checks(report, cfg, python, emb):
    """Her interpreter, the files she needs, her speech model, her model server and her clock."""
    if python is not None:
        report.add('ok' if Path(python).is_file() else 'err', 'app python', python if Path(python).is_file() else
                   f'missing: {python} — run {state.SETUP} (or fix app_python in settings.json)')
    needed = ['memory/embed_server.py'] if emb else []
    missing = [p for p in needed if not (state.ROOT / p).is_file()]
    report.add('ok' if not missing else 'err', 'required files',
               'all present' if not missing else ', '.join(f'{p} (missing)' for p in missing))
    level, detail = speech_model_state(cfg)
    if level:
        report.add(level, 'speech model', detail)
    for level, name, detail in llm_checks():
        report.add(level, name, detail)
    level, detail = her_clock()
    report.add(level, 'her clock', detail)


def service_module(svc):
    """The module a service runs (`-m X`), or '': what its own command line carries."""
    cmd = list(getattr(svc, 'cmd', None) or [])
    for i, part in enumerate(cmd[:-1]):
        if part == '-m':
            return cmd[i + 1]
    return ''


def service_pids(services, procs):
    """pids running one of this folder's own services, read from the module on its command line. A service the
    launcher adopts as already running (`external`) is in no instance file, and her voice server runs on its own
    interpreter, so `processes.own_pids` cannot see either: the module name is what says the port is hers."""
    modules = {m for m in (service_module(s) for s in services or []) if m}
    if not modules:
        return set()
    out = set()
    for p in procs:
        command = f" {p.get('cmd') or ''} "
        if p.get('pid') and any(f' -m {module} ' in command for module in modules):
            out.add(p['pid'])
    return out


def port_checks(report, cfg, emb, procs, services=()):
    """One row per port of hers: free, hers, or someone else's."""
    taken = processes.listeners()
    names = {p['pid']: p['name'] for p in procs}
    unreadable = {p['pid'] for p in procs if not p['cmd']}      # another user's process
    ours = processes.own_pids(procs) | service_pids(services, procs)
    # core ports are the ones her stack cannot start without; the others belong to services that can be pointed
    # elsewhere (or be another program's on purpose, which is how her voice server is used when it already answers)
    for label, port, core in (('brain port', cfg.get('brain_port'), True),
                              ('web/speech port', cfg.get('chat_port'), True),
                              ('embedder port', (emb or {}).get('port'), False), ('tts port', tts_port(cfg), False),
                              ('text her port', messenger_port(), False)):
        if port is None:
            continue
        report.add(*port_row(label, int(port), taken, names, unreadable, ours, core=core))


def port_row(label, port, taken, names, unreadable, ours, core=True):
    """(level, label, detail) for one port: held by this Hearthside, by another program, or free. A foreign process
    on a core port stops her stack (an error); on a service port it is a warning naming it (the service can be moved,
    or is another program's on purpose)."""
    pid = taken.get(port)
    if pid and pid in ours:
        return 'ok', label, f'{port} held by this Hearthside (running)'
    if pid and names.get(pid, '').lower().startswith('python') and pid in unreadable:
        return ('err' if core else 'warn'), label, (
            f'{port} is held by pid {pid} ({names.get(pid, "?")}), whose command line cannot be read (another '
            f'user) — stop it from that account, then start again')
    if pid:
        return ('err' if core else 'warn'), label, (
            f'{port} is in use by pid {pid} ({names.get(pid, "?")}), which is not one of her services — change '
            f'settings.json or stop it')
    # a bind, not a connect: it tells a free port from one another program holds
    bind = probes.bind_state(port)
    if not bind:
        return 'ok', label, f'{port} free'
    if bind == 'in use':
        return ('err' if core else 'warn'), label, (f'{port} is in use by another program — that component cannot '
                                                    f'start; change settings.json or stop it')
    return 'warn', label, f'{port}: {bind}'


def media_checks(report, cfg, services):
    """Her voice server, her voice and her Live2D model."""
    for level, name, detail in voice_checks(cfg, services):
        report.add(level, name, detail)


def knowledge_rows(report):
    """Her documents: off cleanly, or how many are indexed and where (settings.json → knowledge)."""
    try:
        from rag.config import checks as knowledge_checks
        rows = knowledge_checks(state.ROOT)
    except Exception as error:
        rows = [('warn', 'documents', f'could not read the knowledge base ({type(error).__name__})')]
    for row in rows:
        report.add(*row)


def messenger_rows(report, services):
    """The Text her channel: skipped cleanly when off, and one actionable sentence when it is misconfigured."""
    for level, name, detail in messenger_checks(services, messenger_credentials_set()):
        report.add(level, name, detail)


def scheduler_rows(report):
    """Reminders: the scheduler is its own package, so it is imported here (an older copy without it still checks)."""
    try:
        from scheduler.health import scheduler_checks
    except Exception as error:
        report.add('warn', 'reminders', f'could not be checked ({type(error).__name__}: {error}) — the scheduler package is missing')
        return
    for level, name, detail in scheduler_checks():
        report.add(level, name, detail)


def service_checks(report, services):
    """One row per service settings.json lists (the voice server has its own)."""
    for svc in services:
        if svc.name in ('tts', 'messengers'):      # each has its own row (voice_checks, messenger_rows)
            continue
        exe_ok = Path(svc.exe).is_file() or bool(shutil.which(svc.cmd[0]))
        if svc.is_up():
            report.add('ok', f'service {svc.name}', 'already running')
        elif not exe_ok:
            report.add('err', f'service {svc.name}', f'command missing: {svc.cmd[0]}')
        elif not Path(svc.cwd).is_dir():
            report.add('err', f'service {svc.name}', f'folder missing: {svc.cwd}')
        else:
            report.add('warn', f'service {svc.name}', 'not running — will be started')


# ── The pre-flight checks of the tool layer and of Hermes.


def hermes_key_usable(key):
    """Hermes's own rule (hermes_cli.auth.has_usable_secret, min_length=16), in short: 16 characters or more and not a
    placeholder such as `your_api_key_here` or `xxxx`."""
    key = (key or '').strip()
    low = key.lower()
    return (len(key) >= state.HERMES_KEY_MIN and low not in ('changeme', 'placeholder', 'example', 'dummy')
            and not (low.startswith('your_') and low.endswith('_here'))
            and not re.fullmatch(r'(?:sk-|ghp_|hf_)?[x\s_-]+', low))


def hermes_home(scfg, agent):
    """The Hermes home whose .env holds API_SERVER_KEY: autostart env/cwd, its bin's parent, then HERMES_HOME (an
    override: nothing else is looked at) or the platform's own homes; the first that has a .env, else None."""
    auto = autostart_spec((scfg or {}).get('autostart')) or {}
    candidates = []
    if (auto.get('env') or {}).get('HERMES_HOME'):
        candidates.append(launch_path(auto['env']['HERMES_HOME']))
    if agent is not None and auto.get('cwd'):
        candidates.append(agent.cwd)
    if agent is not None and Path(agent.cmd[0]).parent.name.lower() == 'bin':
        candidates.append(str(Path(agent.cmd[0]).parent.parent))
    if os.environ.get('HERMES_HOME'):
        candidates.append(os.environ['HERMES_HOME'])
    else:
        if os.environ.get('LOCALAPPDATA'):
            candidates.append(str(Path(os.environ['LOCALAPPDATA']) / 'hermes'))     # Windows
        candidates.append(str(Path.home() / '.hermes'))                              # Linux and macOS
        candidates.append(str(compat.config_home('hermes')))
    return next((Path(c) for c in candidates if (Path(c) / '.env').is_file()), None)


def hermes_checks(scfg, agent):
    """[(level, name, detail)]: does Hermes's API server get a key it accepts, and is it the one she sends? Read from the
    Hermes home's .env (hermes_home); the key itself is never shown."""
    home = hermes_home(scfg, agent)
    if home is None:
        return []
    # Hermes reads its .env over the environment it was started with (which the launcher passes on)
    key = (read_env(home / '.env').get('API_SERVER_KEY') or os.environ.get('API_SERVER_KEY') or '').strip()
    ours = str((scfg.get('env') or {}).get('HERMES_API_KEY') or '').strip()
    where = shown(home / '.env')
    if not key:
        try:
            yaml_text = (home / 'config.yaml').read_text('utf-8', errors='replace')
        except OSError:
            yaml_text = ''
        if re.search(r'(?m)^\s*api_server\s*:', yaml_text):
            return []                     # set in config.yaml (gateway.api_server) instead: not checked here
    if not hermes_key_usable(key):
        return [('warn', 'hermes key', f'API_SERVER_KEY in {where} is missing, shorter than {state.HERMES_KEY_MIN} characters or '
                                       f'a placeholder, so Hermes never opens its API server and she cannot reach it — '
                                       f'set a long random key there and the same one as HERMES_API_KEY in '
                                       f'config/mcp_servers.json (config/mcp_servers.example.json, "Set up Hermes Agent")')]
    if not ours or ours.upper().startswith('PASTE') or (ours.startswith('<') and ours.endswith('>')):   # a placeholder
        return [('warn', 'hermes key', f'HERMES_API_KEY in config/mcp_servers.json is not set yet: put the '
                                       f'API_SERVER_KEY from {where} there — Hermes rejects her without it')]
    if key != ours:
        return [('warn', 'hermes key', f'HERMES_API_KEY in config/mcp_servers.json differs from API_SERVER_KEY in '
                                       f'{where} — Hermes will reject her')]
    return [('ok', 'hermes key', f'HERMES_API_KEY is the API_SERVER_KEY in {where}')]


def tool_checks(report, tools, tools_error, hermes_services):
    """The tool layer: each server switched on, Hermes, and Hermes's key."""
    if tools_error:
        report.add('err', 'tools', tools_error)
    elif not (tools and tools.get('enabled')):
        report.add('ok', 'tools', 'tool layer disabled' if tools is not None
                   else 'tool layer off (no settings.json → tools section yet; add it to switch her helper on)')
        return
    for name, scfg in (tools.get('mcpServers') or {}).items():
        if not isinstance(scfg, dict) or not scfg.get('enabled'):
            continue
        if name != state.HERMES:
            report.add('ok', f'tool {name}', 'configured (' + ('http' if scfg.get('url') else 'stdio') + ')')
            continue
        agent = next((a for a in hermes_services if a.name == name), None)
        env_key, path = state.HERMES_HEALTH
        base = ((scfg.get('env') or {}).get(env_key) or '').rstrip('/')
        if base and probes.http_json(base + path) is not None:
            report.add('ok', f'agent {name}', f'online at {base}')
        elif agent and not (Path(agent.exe).is_file() or shutil.which(agent.cmd[0])):
            report.add('err', f'agent {name}', f'not running, and its start command does not exist: '
                                               f'{agent.cmd[0]} — install it, or fix "autostart" in '
                                               'config/mcp_servers.json')
        elif agent:
            report.add('warn', f'agent {name}', f'not running — will be started ({agent.cmd[0]})')
        else:
            report.add('err', f'agent {name}', f'not running at {base or "?"} and no autostart configured '
                                               f'(config/mcp_servers.json)')
        for level, check, detail in hermes_checks(scfg, agent):
            report.add(level, check, detail)
    builder_rows(report, tools)


def builder_rows(report, tools, root=None):
    """The servers My tools wrote (entry "scrub"): how many are on, whether each script is still there, and why
    one last failed to start (recorded by the brain in data/builder_errors.json)."""
    root = Path(root or state.ROOT)
    entries = {name: scfg for name, scfg in (tools.get('mcpServers') or {}).items()
               if isinstance(scfg, dict) and scfg.get('scrub')}
    if not entries:
        return
    enabled = sorted(name for name, scfg in entries.items() if scfg.get('enabled'))
    missing = [name for name in enabled if not (root / 'servers' / name / 'server.py').is_file()]
    if missing:
        report.add('err', 'builder servers', f"{len(enabled)} enabled, but servers/<name>/server.py is missing for "
                                               f"{', '.join(missing)} — write it again or delete the entry")
    elif enabled:
        report.add('ok', 'builder servers', f"{len(enabled)} enabled ({', '.join(enabled)})")
    else:
        report.add('ok', 'builder servers', f'{len(entries)} written, none enabled')
    try:
        from tools.builder import store as builder_store
        errors = builder_store.last_connect_errors(root)
    except Exception:
        errors = {}
    for name in enabled:
        record = errors.get(name) or {}
        if record.get("error"):
            when = f" ({record['at']})" if record.get('at') else ""
            report.add('warn', f'builder {name}', f"last start failed{when}: {record['error']}")


def deep_checks(report, python, emb):
    """--deep: her environment's imports, and the embedder's own check (the slow ones)."""
    if python and Path(python).is_file():
        code = ('import importlib.util; names=' + repr(state.APP_MODULES) +
                '; missing=[n for n in names if importlib.util.find_spec(n) is None]; print(",".join(missing))')
        try:
            out = subprocess.run([python, '-c', code], capture_output=True, text=True, timeout=300).stdout.strip()
            report.add('ok' if not out else 'err', 'app python imports',
                       'all importable' if not out else f'missing modules: {out}')
        except Exception as error:
            report.add('err', 'app python imports', f'could not run: {error}')
    if emb and python and Path(python).is_file():
        embedder_check(python, emb.get('model', ''), report)
