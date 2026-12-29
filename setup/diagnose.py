"""`./hearthside.sh diagnose`: a zip to attach to a bug report, and the list of what is in it.

Nothing is copied and then cleaned: each file is built from what is known to be harmless. The settings are a fixed list
of fields. A log line is kept only if its shape is known, and only its fixed parts are: the texts of our own log calls
(read from the source), exception types, places in the code, known routes. The speech server's log repeats the sentences
it says, so whatever is not recognized is left out and counted. scrub() is a second net, for the few free texts left
(a model's name)."""

import ast
import builtins
import getpass
import importlib.metadata
import io
import json
import platform
import re
import shutil
import socket
import sys
import time
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from content.loader import Content
from core.atomic import atomic_write
from core.ports import find_port
from core.settings import Role, Settings
from setup.install import WHISPERS, capture, free_space, gpu
from setup.launch import Check, ConfigError, app_service, launcher_running, load_config, preflight, read_settings
from setup.messages import Messages

HIDDEN = "…"
TAIL, LINES = 2_000_000, 500  # bytes read at the end of a log, then lines kept
CODE = ("actions", "channels", "content", "conversation", "core", "knowledge", "routes", "setup")
LOGS = ("hearthside", "tts")  # the services Hearthside sets up; another one's log could hold anything


# --- logs ------------------------------------------------------------------------------------

UVICORN = ("Started server process", "Waiting for application startup.", "Application startup complete.",
           "Application startup failed.", "Uvicorn running", "Shutting down", "Waiting for connections to close.",
           "Waiting for application shutdown.", "Application shutdown complete.", "Finished server process",
           "Exception in ASGI application")
SPEC = re.compile(r"%[-+ 0#]*\d*(?:\.\d+)?[a-z]")
ACCESS = re.compile(r'INFO: +\S+ - "([A-Z]+) (\S+) HTTP/[\d.]+" (\d{3})\b.*')
SERVER = re.compile(r"(INFO|WARNING|ERROR|CRITICAL): {2,}(.*)")
OURS = re.compile(r"(DEBUG|INFO|WARNING|ERROR|CRITICAL) ([\w.]+): (.*)")
LOGURU = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\S*(?: [+-]\d\d:?\d\d)? \| ([A-Z]+) +\| (\w+)((?:\.\w+)*:[\w<>]+:\d+) - .*")
PLACE = re.compile(r'\s*(?:\| +)?File "([^"]+)", line (\d+), in ([\w<>]+)')
RAISED = re.compile(r"\s*(?:\| +)?((?:\w+\.)*\w+)(?::.*)?")
FIXED = ("Traceback (most recent call last):", "During handling of the above exception, another exception occurred:",
         "The above exception was the direct cause of the following exception:")


class LogFilter:
    """line -> what of it is safe to send, or None."""

    def __init__(self, project: Path, speech_dir: str = ""):
        self.roots = [(project, CODE)] + ([(Path(speech_dir), ())] if speech_dir else [])
        self.words = {"fast", "considered", "muse", "memory", "embeddings", "vision", "reminder", "tool"}  # values shown as they are
        self.errors = {n for n, v in vars(builtins).items() if isinstance(v, type) and issubclass(v, BaseException)}
        self.modules = {*sys.stdlib_module_names, *importlib.metadata.packages_distributions(), *CODE,
                        "hearthside", "tools", "fish_speech", "torch", "torchaudio", "transformers"}
        self.routes = {"/v1/health", "/v1/tts", "/tts", "/docs"}
        texts = set()
        for path in (p for folder in CODE for p in (project / folder).glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef):
                    self.errors.add(node.name)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if path.parent.name == "routes" and (route := re.match(r"/[a-z][a-z_./-]*", node.value)):
                        self.routes.add(route[0].rstrip("/"))
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.endswith("Error"):
                    self.words |= {c.value for c in ast.walk(node) if isinstance(c, ast.Constant)
                                   and isinstance(c.value, str) and re.fullmatch(r"[a-z_]+", c.value)}
                elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                      and node.func.value.id == "log" and node.args and isinstance(node.args[0], ast.Constant)):
                    texts.add(node.args[0].value)
        # The most fixed text first: "%s failed" would match the others too.
        self.texts = [(re.compile("(.*?)".join(map(re.escape, SPEC.split(t)))), SPEC.split(t))
                      for t in sorted(texts, key=lambda t: -len(SPEC.sub("", t)))]

    def value(self, v: str) -> str:
        safe = re.fullmatch(r"-?\d{1,6}(\.\d+)?|HTTP \d{3}", v) or v in self.words or v in self.errors
        return v if safe else HIDDEN

    def message(self, text: str) -> str:
        for pattern, fixed in self.texts:
            if m := pattern.fullmatch(text):
                return "".join(a + self.value(b) for a, b in zip(fixed, m.groups())) + fixed[-1]
        return HIDDEN

    def route(self, path: str) -> str:
        path = path.partition("?")[0]
        known = max((r for r in self.routes if path == r or path.startswith(r + "/")), key=len, default="")
        return "/" if path == "/" else known + ("" if path == known else f"/{HIDDEN}")

    def place(self, file: str) -> str:
        file = file.replace("\\", "/")
        if m := re.search(r"/(?:site-packages|lib/python3\.\d+|Lib)/([\w./+-]+)$", file):
            return m[1].removeprefix("site-packages/")
        for root, folders in self.roots:
            rest = file.removeprefix(root.as_posix() + "/")
            if rest != file and re.fullmatch(r"[\w./-]+", rest) and (not folders or rest.split("/")[0] in folders):
                return rest
        return HIDDEN

    def __call__(self, line: str) -> str | None:
        line = line.rstrip()
        if line.strip(" |+-") in FIXED:
            return line.strip(" |+-")
        if m := ACCESS.fullmatch(line):
            route = self.route(m[2])
            noise = (route.endswith("/health") or route.startswith("/static")) and m[3] in ("200", "304")
            return None if noise else f"{m[1]} {route} {m[3]}"
        if m := SERVER.fullmatch(line):
            text = next((t for t in UVICORN if m[2].startswith(t)), "")
            return f"{m[1]} {text}" if text else None
        if (m := OURS.fullmatch(line)) and m[2].split(".")[0] in self.modules:
            return f"{m[1]} {m[2]}: {self.message(m[3])}"
        if (m := LOGURU.fullmatch(line)) and m[3] in self.modules | {"__main__"}:
            return f"{m[1]} {m[2]} {m[3]}{m[4]}"
        if m := PLACE.fullmatch(line):
            return f"  {self.place(m[1])}:{m[2]} {m[3]}"
        if (m := RAISED.fullmatch(line)) and (m[1] in self.errors or (
                m[1].split(".")[0] in self.modules and re.search(r"\.\w*(Error|Exception|Timeout)$", m[1]))):
            return m[1]
        return None

    def tail(self, path: Path) -> str:
        with open(path, "rb") as f:
            f.seek(max(0, path.stat().st_size - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
        kept = [k for line in lines if (k := self(line))]
        head = f"# {len(lines)} lines read, {len(lines) - len(kept)} left out (health checks, page files, or text not known to be safe)"
        return "\n".join([head, *kept[-LINES:], ""])


# --- the rest --------------------------------------------------------------------------------

class SafeMessages(Messages):
    """The review's texts in English, without the values that could name someone: folders, addresses, services."""
    SAFE = {"role", "port", "new", "first", "last", "errors", "warnings", "n", "size", "state"}

    def __call__(self, key, **values):
        return super().__call__(key, **{k: v if k in self.SAFE or key == "line" or (k == "name" and v in LOGS) else HIDDEN
                                        for k, v in values.items()})


def review(data_dir: Path, content_dir: Path, port: int) -> str:
    say, services, checks = SafeMessages("en"), [], []
    try:
        services = load_config(data_dir).services
    except ConfigError:
        checks.append(Check("error", say("config_bad", detail="")))
    running = bool(launcher_running(data_dir))
    port = port if running else find_port(port)
    checks += preflight([*services, app_service(port)], data_dir, content_dir, port, running, say)
    out: list[str] = []
    for check in checks:
        say.show(Check(check.level, check.what), out.append)  # not the fix: it holds folders
    return "\n".join([*out, f"Hearthside is {'' if running else 'not '}running", ""])


def address(url: str) -> str:
    if not url:
        return "not set"
    return "this computer" if urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1") else "another computer"


def model(name: str) -> str:
    """Its name, not the folder it is in, nor an account's own model (ft:…:company:…) or a key pasted there."""
    name = re.split(r"[\\/]", name)[-1] if re.match(r"[/~.\\]|[A-Za-z]:\\", name) else name
    return name if re.fullmatch(r"[\w./:+-]{0,100}", name) and not re.match(r"ft:|sk-|hf_", name) else HIDDEN


def settings_report(s: Settings) -> dict:
    """Field by field: a new setting is left out until it is added here."""
    def role(r: Role) -> dict:
        return {"server": address(r.url), "ends_with_v1": r.url.endswith("/v1"), "has_key": bool(r.key), "model": model(r.model),
                "timeout": r.timeout, "retries": r.retries, "same_as_fast": r.same_as_fast,
                "has_prices": None not in (r.price_in, r.price_out)}

    default = Settings()
    whisper = next((k for k in WHISPERS if s.stt_model.endswith(k)), "")
    return {
        "roles": {name: role(getattr(s.roles, name)) for name in type(s.roles).model_fields},
        "embeddings_local": s.roles.embeddings.local,
        "vision_interval": s.roles.vision.interval,
        "tts": {"server": address(s.tts.url), "has_key": bool(s.tts.key), "engine": s.tts_engine},
        "speech_language": s.speech_language if re.fullmatch("[a-z]{2}", s.speech_language) else HIDDEN,
        "stt_model": whisper or (s.stt_model if f"whisper-{s.stt_model}" in WHISPERS else "custom"),
        **{k: getattr(s, k) for k in ("prompt_tokens", "stt_device", "rerank", "muse_frequency", "event_followup",
                                      "notify_hide_text", "port", "welcomed")},
        **{k: "default" if getattr(s, k) == getattr(default, k) else "custom" for k in ("personality", "voice", "avatar")},
        "timezone_set": bool(s.timezone),
        "phone_hosts": len(s.remote),
        "collections": len(s.collections),
        "tools": [{"enabled": t.enabled, "isolated": t.isolated, "off": len(t.off), "automatic": len(t.auto)} for t in s.tools],
        "telegram": {"enabled": s.telegram.enabled, "has_token": bool(s.telegram.token), "allowed": len(s.telegram.allowed),
                     "spontaneous": s.telegram.spontaneous},
        "hermes": {"enabled": s.hermes.enabled, "server": address(s.hermes.url), "has_key": bool(s.hermes.key)},
        "home": {"enabled": s.home.enabled, "server": address(s.home.url), "has_token": bool(s.home.token),
                 "devices": len(s.home.entities), "automatic": sum(e.mode == "auto" for e in s.home.entities)},
    }


def system_report(project: Path, data_dir: Path) -> dict:
    def git(*args: str) -> str:
        return capture(["git", "-C", str(project), *args]).stdout.strip() if shutil.which("git") else ""

    app = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras = [r for group in app["optional-dependencies"].values() for r in group]
    versions = {}
    for name in (re.match(r"[\w-]+", r)[0] for r in (*app["dependencies"], *extras)):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "not installed"
    system = platform.system()
    if system == "Linux":
        try:
            system = platform.freedesktop_os_release()["PRETTY_NAME"]
        except (OSError, KeyError):
            pass
    card, vram = gpu()
    return {
        "hearthside": app["version"], "commit": git("rev-parse", "--short", "HEAD"),
        "changed_files": len(git("status", "--porcelain", "--untracked-files=no").splitlines()),
        "python": platform.python_version(), "uv": capture(["uv", "--version"]).stdout.strip() if shutil.which("uv") else "",
        "packages": versions,
        "system": system, "release": platform.release(), "machine": platform.machine(),
        "memory_gb": round(psutil.virtual_memory().total / 1e9, 1), "disk_free_gb": round(free_space(data_dir) / 1e9, 1),
        "graphics_card": card, "graphics_memory_mib": vram,
        "programs": {t: bool(shutil.which(t)) for t in ("git", "ffmpeg", "cmake", "pdftotext", "tesseract", "bwrap", "docker", "node")},
    }


def scrub(text: str, s: Settings, content: Content) -> str:
    """Hides every private value of the settings, wherever it would have slipped in."""
    private = [r.key for r in (*(getattr(s.roles, n) for n in type(s.roles).model_fields), s.tts)]
    private += [s.user_name, s.city, s.telegram.token, s.hermes.key, s.home.token, *map(str, s.telegram.allowed), *s.remote]
    private += [v for t in s.tools for v in (t.name, t.id, *t.env.values())]
    private += [v for e in s.home.entities for v in (e.id, e.name)]
    private += [v for c in s.collections for v in (c.name, *c.folders)]
    for kind in ("personalities", "voices", "avatars"):
        private += [v for i in content.ids(kind) if i != "default" for v in (i, content.get(kind, i).name)]
    private += [getpass.getuser(), Path.home().name, socket.gethostname()]
    for value in sorted({v for v in private if len(v) > 1}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", HIDDEN, text, flags=re.IGNORECASE)
    return text


def diagnose(project: Path, data_dir: Path, content_dir: Path, say: Messages, out: Callable[[str], None] = print) -> int:
    try:
        settings, note = read_settings(data_dir), {}
    except (ValueError, OSError):
        settings, note = Settings(), {"unreadable": "data/settings.json cannot be read; these are the defaults"}
    files = {"system.json": json.dumps(system_report(project, data_dir), indent=2, ensure_ascii=False),
             "check.txt": review(data_dir, content_dir, settings.port),
             "settings.json": json.dumps(note | settings_report(settings), indent=2, ensure_ascii=False)}
    try:
        speech = next((s.cwd for s in load_config(data_dir).services if s.name == "tts"), "")
    except ConfigError:
        speech = ""
    keep = LogFilter(project, speech)
    for name in LOGS:
        if (path := data_dir / "logs" / f"{name}.log").is_file():
            files[f"logs/{name}.log"] = keep.tail(path)
    content = Content(content_dir)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in files:
            files[name] = scrub(files[name], settings, content)
            zf.writestr(name, files[name])
    target = project / f"hearthside-diagnostic-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    try:
        atomic_write(target, packed.getvalue())
    except OSError as e:
        say.show(Check("error", say("diag_failed", file=target, reason=e.strerror)), out)
        return 1
    out(say("diag_done", file=target))
    for name, text in files.items():
        out(f"  {name} ({len(text.encode())} B)")
    out(say("diag_private"))
    return 0
