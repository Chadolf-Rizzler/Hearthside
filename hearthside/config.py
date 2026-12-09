"""The environment variables Hearthside reads: every name is HEARTHSIDE_<name>; no other prefix is read."""


from __future__ import annotations

import json
import logging
import os
import re
import threading
import sys
from pathlib import Path

from hearthside import platform_compat as compat
from hearthside import paths
from hearthside.paths import ROOT


PREFIX = "HEARTHSIDE_"


def get(name: str, default: str = "") -> str:
    """HEARTHSIDE_<name>, else `default`."""
    value = os.getenv(PREFIX + name)
    return value if value else default


# ── config/settings.json: the one configuration file (mode 0600, never committed; .example.json is its template).
# Ports and interpreter at its top level; the sections hold her identity, models, tools, voice map, ears and voice server.
_write_lock = threading.Lock()


def settings_file(root=None) -> Path:
    return Path(ROOT if root is None else root) / "config" / "settings.json"


def load_settings(root=None) -> dict:
    """The whole file ({} when it does not exist yet). A torn or non-object file raises ValueError."""
    try:
        text = settings_file(root).read_text("utf-8-sig")
    except FileNotFoundError:
        return {}
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("config/settings.json must hold one JSON object")
    return doc


def read_section(name: str, root=None):
    """One section as a dict, or None when the file or the section is not there."""
    value = load_settings(root).get(name)
    return value if isinstance(value, dict) else None


# The character's default display name, used wherever no "persona_name" is configured.
# One source for the whole stack: brain, contract and memory read it from here.
DEFAULT_PERSONA_NAME = "Companion"


def persona_name(root=None) -> str:
    """The configured character name ("app" persona_name), else DEFAULT_PERSONA_NAME."""
    try:
        app = read_section("app", root) or {}
    except (OSError, ValueError):
        return DEFAULT_PERSONA_NAME
    return str(app.get("persona_name") or DEFAULT_PERSONA_NAME).strip() or DEFAULT_PERSONA_NAME


# Languages: the "_meta" block of each web/static/i18n/<code>.json is the registry (name, native, speech),
# so adding or removing a language is adding or deleting a file — nothing is listed here.
I18N_DIR = paths.WEB_DIR / "i18n"
META_KEY = "_meta"
_FALLBACK_LANGUAGES = {"en": {"name": "English", "native": "English", "speech": True}}
_LANGUAGE_CODE = re.compile(r"[A-Za-z0-9_-]+")


def dictionary_meta(path):
    """One dictionary's "_meta" block, validated: None when the file is unreadable or the block is unusable,
    so one broken dictionary never breaks the import. "native" falls back to "name"."""
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    meta = table.get(META_KEY) if isinstance(table, dict) else None
    if not isinstance(meta, dict):
        return None
    name = str(meta.get("name") or "").strip()
    native = str(meta.get("native") or "").strip() or name
    if not name:
        return None
    return {"name": name, "native": native, "speech": bool(meta.get("speech", True))}


def _load_languages():
    """Every language the interface has a dictionary for, en first (the fallback) then alphabetical."""
    try:
        files = [path for path in I18N_DIR.glob("*.json")
                 if path.is_file() and _LANGUAGE_CODE.fullmatch(path.stem)]
    except OSError:
        files = []
    found = {}
    for path in sorted(files, key=lambda item: (item.stem != "en", item.stem)):
        meta = dictionary_meta(path)
        if meta is not None:
            found[path.stem] = meta
    return found or dict(_FALLBACK_LANGUAGES)


# Read from the dictionaries at import, so adding or removing a language needs a restart.
LANGUAGES = _load_languages()
# Derived from LANGUAGES; edit the dictionaries, never these.
LANGUAGE_NAMES = {code: entry["name"] for code, entry in LANGUAGES.items()}
# config/settings.json → app "Language you speak": the codes are the ones voice/asr.py hands faster-whisper, so one
# value reaches both her prompts and the recogniser.
USER_LANGUAGES = tuple(code for code, entry in LANGUAGES.items() if entry["speech"])


def ui_languages():
    """The interface languages, in LANGUAGES order: served at /api/languages and read by web/static/js/i18n.js."""
    return tuple(LANGUAGES)


def language_label(code: str) -> str:
    """A language's native name (the code itself when it is unknown), for the language menu."""
    return str((LANGUAGES.get(code) or {}).get("native") or code)


def user_language(cfg) -> str:
    """A settings.json "app" section's user_language, validated: an unknown value reads as "en"."""
    value = str((cfg or {}).get("user_language") or "en").strip().lower()
    return value if value in USER_LANGUAGES else "en"


# settings.json → app "reply_language": "follow" answers in the language of his message (the default);
# "fixed" keeps the old behaviour and always answers in user_language. An explicit request always wins.
REPLY_LANGUAGE_MODES = ("follow", "fixed")


def reply_language(cfg) -> str:
    """A settings.json "app" section's reply_language; an unknown or missing value reads as "follow"."""
    value = str((cfg or {}).get("reply_language") or "follow").strip().lower()
    return value if value in REPLY_LANGUAGE_MODES else "follow"


def write_settings(doc: dict, root=None) -> None:
    path = settings_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:                       # a file system without permissions
        pass
    os.replace(tmp, path)


def write_section(name: str, doc: dict, root=None) -> None:
    """Replace one section and keep everything else in the file as it is."""
    with _write_lock:
        whole = load_settings(root)
        whole[name] = doc
        write_settings(whole, root)


def settings_mtime(root=None) -> int:
    """The file's modification time in ns (0 when it is missing): what a hot reload compares."""
    try:
        return settings_file(root).stat().st_mtime_ns
    except OSError:
        return 0


# ── config/mcp_servers.json: the MCP servers of her tool layer ({"mcpServers": {name: entry}}), kept apart so
# settings.json stays short; written 0600, never committed (config/mcp_servers.example.json is its template).
def mcp_servers_file(root=None) -> Path:
    return Path(ROOT if root is None else root) / "config" / "mcp_servers.json"


def load_mcp_servers(root=None):
    """The servers as a dict, or None when config/mcp_servers.json does not exist. A torn file raises ValueError."""
    try:
        text = mcp_servers_file(root).read_text("utf-8-sig")
    except FileNotFoundError:
        return None
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("config/mcp_servers.json must hold one JSON object")
    servers = doc.get("mcpServers")
    return servers if isinstance(servers, dict) else {}


def write_mcp_servers(servers: dict, root=None) -> None:
    with _write_lock:
        path = mcp_servers_file(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)


def mcp_servers_mtime(root=None) -> int:
    try:
        return mcp_servers_file(root).stat().st_mtime_ns
    except OSError:
        return 0


# ── config/messengers.json: the chat services beside her stage (Telegram). Kept apart from settings.json, which
# holds only the bot token (a secret: settings.json → messengers "telegram_token"). Written 0600, never committed;
# config/messengers.example.json is its template.
MESSENGERS_PORT = 5211


def messengers_file(root=None) -> Path:
    return Path(ROOT if root is None else root) / "config" / "messengers.json"


def load_messengers(root=None):
    """The document as a dict, or None when config/messengers.json does not exist. A torn file raises ValueError."""
    try:
        text = messengers_file(root).read_text("utf-8-sig")
    except FileNotFoundError:
        return None
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("config/messengers.json must hold one JSON object")
    return doc


def write_messengers(doc: dict, root=None) -> None:
    with _write_lock:
        path = messengers_file(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)


def messengers_mtime(root=None) -> int:
    try:
        return messengers_file(root).stat().st_mtime_ns
    except OSError:
        return 0


# ── Where Hearthside keeps machine-local data.
MEMORY_DIR = Path("data") / "memory"


def memory_root(root) -> Path:
    """The folder holding her memory profiles under `root` (made when it is missing)."""
    current = Path(root) / MEMORY_DIR
    current.mkdir(parents=True, exist_ok=True)
    return current


# ── What the launcher knows before it starts: her folder, her ports, her logs.

APP = 'Hearthside'

LOGS = paths.LOGS_DIR

INSTANCE = LOGS / 'instance.json'

PREFLIGHT = LOGS / 'preflight.json'


APP_NAME = "Hearthside"
LAUNCHER_MARK = '-m hearthside'     # how this folder's launcher shows on a command line
CORE_MODULES = ('-m brain', '-m web', '-m memory.embed_server')

HERMES = 'hermes'                 # the one personal task agent: the tool layer knows no other
HERMES_HEALTH = ('HERMES_URL', '/health')

BUSY_WINDOW_S = 2.5          # a log line newer than this = "working"

# log lines that are not activity (health polls and the like); the log files keep everything
NOISE = {
    'brain': re.compile(r'HTTP/1\.1" 200|Processing request of type|HTTP Request: GET .*(health|threads)|cleared \d+ unprotected turn'),
    'speech': re.compile(r'GET /api|GET /health|GET /api/tts_probe|GET /api/preflight|/api/health|HTTP/1\.1" 200|\[lang\] expected|connection (open|closed)|WebSocket'),
    'hermes': re.compile(r'aiohttp\.access|auxiliary_client|auxiliary_unavailable'),
    'tts': re.compile(r'GET /ping|GET /api/voice|HTTP/1\.1" 200'),
}

# ── her voice server, her voice and her Live2D model: file checks only (nothing heavy is imported) ───────────
SETUP = compat.setup_command()          # python -m scripts.install: environments, speech model, then her voice

TTS_ENGINE = ROOT / 'vendor' / 'tts-engine'

TTS_PYTHON = paths.TTS_VENV_DIR / 'bin' / 'python'      # her voice server's interpreter (scripts/install_voice.py)

TTS_FISH = TTS_ENGINE / 'fish-speech'                     # upstream fishaudio/fish-speech, tag v1.5.0

TTS_VOICES = paths.VOICES_DIR                             # her one voice pack, directly in it

TTS_FISH_MODULE = TTS_FISH / 'tools' / 'inference_engine' / '__init__.py'   # what voice/voice_server/__main__.py imports

TTS_WEIGHTS = ('model.pth', 'firefly-gan-vq-fsq-8x1024-21hz-generator.pth', 'tokenizer.tiktoken', 'config.json')

AVATAR_MODELS = paths.AVATAR_MODELS_DIR

HERMES_KEY_MIN = 16      # Hermes refuses to open its API server with a shorter API_SERVER_KEY, or a placeholder

# the modules her one environment must import (pre-flight --deep, and the diagnose zip): every part of her stack,
# torch included
APP_MODULES = ('flask', 'flask_cors', 'flask_socketio', 'socketio', 'requests', 'dotenv', 'numpy', 'mcp', 'tzdata',
               'torch', 'torchaudio', 'soundfile', 'fastapi', 'uvicorn', 'faster_whisper', 'ctranslate2', 'silero_vad',
               'aiohttp', 'multipart', 'sentence_transformers', 'transformers', 'huggingface_hub')

# ── why a component did not start: read from the component's own log since its last start.
# The pre-flight no longer runs at start, so the reason is a missing module, a port taken, a model too big or a key.

START_FAILURES = (
    (re.compile(r"ModuleNotFoundError: No module named '([\w.]+)'"),
     'the environment is broken: the Python module {0} is missing — run the setup again ({setup})'),
    (re.compile(r'ZoneInfoNotFoundError|No time zone found'),
     'the environment is broken: no time-zone database (tzdata) — run the setup again ({setup})'),
    (re.compile(r'Errno 98\b|address already in use|error while attempting to bind', re.I),
     'the port is taken: another program (or an earlier Hearthside) holds it — run  hearthside stop, or change '
     'the port in settings.json'),
    (re.compile(r'requires more system memory|CUDA out of memory|OutOfMemoryError|out of memory|cudaMalloc'
                r'|not enough memory', re.I),
     'the model does not fit in memory: {match} — close other programs that use the graphics card'),
)

COMMANDS = ('start', 'stop', 'check')


# ── settings.json and config/mcp_servers.json, read into what the launcher needs.
# ── settings ─────────────────────────────────────────────────────────────────────────────
def app_python(cfg):
    """The interpreter of her one environment (envs/app, made by the setup): settings.json "app_python"."""
    value = cfg.get('app_python')
    return value if isinstance(value, str) and value.strip() else None


EMBED_DIMS = 768               # what her embedder cuts its vectors to (memory/store.py's DIMENSIONS)

EMBED_LOAD_TIMEOUT_S = 600     # the first start downloads ~2.3 GB of weights before it answers


def embedder_settings(cfg):
    """settings.json "embedder" {port, model, device} plus the tag (model + dims, a profile's vector marker) and a
    dtype that follows the device (fp16 on the GPU, fp32 on the CPU)."""
    emb = cfg.get('embedder')
    if not emb:
        return None
    if not isinstance(emb, dict):
        raise RuntimeError('settings.json "embedder" must be an object')
    for key in ('port', 'model'):
        if key not in emb:
            raise RuntimeError(f'settings.json embedder block is missing {key!r}')
    model = str(emb['model']).strip()
    device = str(emb.get('device') or 'cuda').strip() or 'cuda'
    return {'port': int(emb['port']), 'model': model, 'device': device,
            'tag': f"{model.rstrip('/').rsplit('/', 1)[-1].lower()}-d{EMBED_DIMS}", 'dims': EMBED_DIMS,
            'dtype': 'fp32' if device.lower().startswith('cpu') else 'fp16',
            'load_timeout_s': EMBED_LOAD_TIMEOUT_S}



def load_tools():
    """(config, error) of the tool layer: settings.json → tools (switch, clerk role, limits) merged with the servers
    of config/mcp_servers.json; (None, None) while the section is absent (the tool layer is off until the Tools page
    creates it)."""
    try:
        tools = read_section('tools')
    except ValueError as error:
        return None, f'config/settings.json is not valid JSON: {error}'
    if tools is None:
        return None, None
    try:
        servers = load_mcp_servers()
    except ValueError as error:
        return None, f'config/mcp_servers.json is not valid JSON: {error}'
    return {**tools, 'mcpServers': servers or {}}, None


def speech_asr(cfg):
    """(device, model, compute_type) from settings.json "stt"; defaults follow the device (large-v3-turbo/fp16 on GPU,
    small/int8 on CPU). Its language is the "app" user_language, one value for her prompts and her ears."""
    stt = cfg.get('stt') if isinstance(cfg.get('stt'), dict) else {}
    device = str(stt.get('device') or 'cuda:0')
    cpu = device.strip().lower().startswith('cpu')
    return (device,
            str(stt.get('model') or ('small' if cpu else 'large-v3-turbo')),
            str(stt.get('compute_type') or ('int8' if cpu else 'float16')))


def tts_port(cfg):
    """Her voice server's port: settings.json "tts" port (and the default the setup writes beside it)."""
    tts = cfg.get('tts') if isinstance(cfg.get('tts'), dict) else {}
    try:
        return int(tts.get('port') or 8002)
    except (TypeError, ValueError):
        return 8002


def voice_pack():
    """Her one voice pack in data/voice/: the folder itself when character.json sits at its top, else the pack in the
    first subfolder that holds one; None when there is no pack."""
    if (TTS_VOICES / 'character.json').is_file():
        return TTS_VOICES
    try:
        for folder in sorted(TTS_VOICES.iterdir()):
            if folder.is_dir() and (folder / 'character.json').is_file():
                return folder
    except OSError:              # no data/voice/ yet
        pass
    return None


def her_port(key, default, root=None):
    """One of her own ports from settings.json: a module started by hand (`python -m brain`) listens where the file
    says, while the launcher passes the same value as HEARTHSIDE_<NAME>."""
    try:
        return int(load_settings(root).get(key) or default)
    except (OSError, ValueError, TypeError):
        return default


def her_ports(cfg):
    """The ports her own processes listen on, from settings.json (and the defaults the setup writes beside them)."""
    ports = []
    for key, default in (('brain_port', 5202), ('chat_port', 53000)):
        try:
            ports.append(int(cfg.get(key) or default))
        except (TypeError, ValueError):
            ports.append(default)
    ports.append(tts_port(cfg))
    embedder = cfg.get('embedder') if isinstance(cfg.get('embedder'), dict) else {}
    try:
        ports.append(int(embedder['port']))
    except (KeyError, TypeError, ValueError):
        pass
    return ports


# ── The local services she talks to, and the voice she speaks them with.
BRAIN_URL = get("BRAIN_URL", "http://127.0.0.1:5202")
TTS_URL = get("TTS_URL", "http://127.0.0.1:8002")
# The browser's Web Audio decodeAudioData only decodes audio with a container (WAV/MP3/Ogg/
# WebM…), never raw Opus frames. On a local network bandwidth is free, so asking for WAV is simplest.
TTS_AUDIO_FORMAT = "wav"


# ── Her gateway's one logger: every speech module logs through this one.
logger = logging.getLogger("hearthside")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(_handler)
    logger.propagate = False
