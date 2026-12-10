"""Shared helpers for the contract tests: corpus paths, normalisation, random chunking, pending marks and
the AST extraction of the brain's prompt modules. Not a test module."""
from __future__ import annotations

import ast
import json
import random
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT
REPLAY = ROOT / "replay"
CORPUS = REPLAY / "corpus"
PROMPTS = ROOT / "brain" / "persona_default"

# ------------------------------------------------------------------ pending marks
# Agent names as used in .
AGENTS = ("templates", "brain", "speech", "integrator")


def pending_on(*agents):
    """Decorator for a TestCase class or method: the assertion depends on work owned by
    `agents` . Purely informational; it never skips or weakens a test."""
    for a in agents:
        if a not in AGENTS:
            raise ValueError(f"unknown agent {a!r}")

    def mark(obj):
        obj.pending_on = tuple(agents)
        return obj
    return mark


# ------------------------------------------------------------------------ corpus
def load_corpus(phase: str) -> list:
    path = CORPUS / f"{phase}.jsonl"
    if not path.exists():
        import unittest
        raise unittest.SkipTest(f"replay corpus not shipped in this repo ({path})")
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


# ---------------------------------------------------------------- normalisation
# Any 【...】 tag (the nine sound effects, copied placeholders, and the control markers).
SFX_ANY_RE = re.compile(r"【\s*[^】\n]{1,24}\s*】")
_LATIN = r"A-Za-z0-9À-ɏ"
_INSIGNIFICANT_SPACE_RE = re.compile(rf"(?<=[^{_LATIN}]) | (?=[^{_LATIN}])")


def norm_speech(text: str) -> str:
    """Comparison form of spoken text: 【...】 tags removed, whitespace collapsed, and a space kept only
    between two Latin letters/digits (spaces next to CJK or punctuation carry no meaning for TTS)."""
    t = SFX_ANY_RE.sub("", text or "")
    t = " ".join(t.split())
    return _INSIGNIFICANT_SPACE_RE.sub("", t)


def display_speech(text: str) -> str:
    """Readable form for assertion messages: tags removed, whitespace collapsed."""
    return " ".join(SFX_ANY_RE.sub(" ", text or "").split())


def collapse_runs(seq):
    out = []
    for x in seq:
        if not out or out[-1] != x:
            out.append(x)
    return out


def random_chunks(raw: str, seed: int, lo: int = 1, hi: int = 40) -> list:
    rng = random.Random(seed)
    out, i = [], 0
    while i < len(raw):
        n = rng.randint(lo, hi)
        out.append(raw[i:i + n])
        i += n
    return out


def short(raw: str, limit: int = 600) -> str:
    raw = raw or ""
    return raw if len(raw) <= limit else raw[:limit] + f"…(+{len(raw) - limit} chars)"


# --------------------------------------------------------- brain extraction
_ALLOWED_CALL_NAMES = {"ZoneInfo", "Path", "frozenset", "set", "dict", "list", "tuple", "str", "int",
                       "float", "bool", "len", "sorted", "timedelta", "deque", "defaultdict", "OrderedDict"}
# Methods with no side effects, allowed on a value an assignment builds (e.g. a dict
# comprehension over app_config.LANGUAGE_NAMES.items()).
_SAFE_METHODS = {"items", "keys", "values", "get", "upper", "lower", "strip", "split",
                 "replace", "join", "format", "copy"}
_ALLOWED_CALL_ATTRS = {("re", "compile"), ("threading", "Lock"), ("threading", "RLock"),
                       ("threading", "Event"), ("threading", "Condition"), ("threading", "local"), ("os", "getenv"),
                       ("_time", "monotonic"), ("time", "monotonic"), ("time", "time"),
                       ("str", "maketrans"), ("dict", "fromkeys"), ("re", "escape")}


def _call_allowed(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id in _ALLOWED_CALL_NAMES
    if isinstance(f, ast.Attribute):
        if f.attr in _SAFE_METHODS:                    # .items() / .upper() on a plain value
            return True
        if isinstance(f.value, ast.Constant):          # "".join(...) / "x".format(...)
            return True
        if isinstance(f.value, ast.Name) and (f.value.id, f.attr) in _ALLOWED_CALL_ATTRS:
            return True
        if (isinstance(f.value, ast.Attribute) and isinstance(f.value.value, ast.Name)
                and f.value.value.id == "os" and f.value.attr in ("environ", "path")
                and f.attr in ("get", "join", "dirname", "abspath", "basename")):
            return True
    return False


def _safe_value(node) -> bool:
    if node is None:
        return True
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and not _call_allowed(sub):
            return False
        if isinstance(sub, (ast.Lambda, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)):
            return False
    return True


def _try_block_is_harmless(node: ast.Try) -> bool:
    for sub in node.body + node.orelse + node.finalbody + [s for h in node.handlers for s in h.body]:
        if isinstance(sub, (ast.Import, ast.ImportFrom, ast.Pass)):
            continue
        if isinstance(sub, (ast.Assign, ast.AnnAssign)) and _safe_value(sub.value):
            continue
        return False
    return True


def safe_zoneinfo(key):
    """ZoneInfo, or a fixed UTC offset when the tz database is missing (Windows without
    the tzdata package). Only Asia/Tokyo (the brain's LOCAL_TZ, no DST) is needed."""
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError):
        if key == "Asia/Tokyo":
            return timezone(timedelta(hours=9), "JST")
        return timezone.utc


class FrozenDatetime(datetime):
    """datetime with a fixed now: Friday  21:30 Asia/Tokyo (a weekday evening)."""
    FIXED = datetime(2026, 9, 25, 21, 30, tzinfo=safe_zoneinfo("Asia/Tokyo"))

    @classmethod
    def now(cls, tz=None):
        return cls.FIXED.astimezone(tz) if tz else cls.FIXED.replace(tzinfo=None)


# The brain's prompt modules, in the order they must be read: brain/state.py first (the live state the
# others read through `live`), then the plain modules, then the ones that assemble the others.
PROMPT_MODULES = ("brain/state.py", "brain/prompt_history.py", "brain/session.py", "brain/prompt_context.py",
                  "brain/prompts.py", "brain/reflection.py", "brain/turn.py")


def extract_webui(path: Path = None) -> dict:
    """Namespace with the brain's prompt-building code, no Flask/network/filesystem side effects;
    `path` reads one module, by default every prompt module joins into one namespace (+ `__skipped__`)."""
    files = [Path(path)] if path is not None else [PAYLOAD / name for name in PROMPT_MODULES]
    ns: dict = {"__name__": "webui_extract", "__file__": str(files[0]), "__builtins__": __builtins__}
    skipped = []
    for file in files:
        _exec_module(Path(file), ns, skipped)
    ns["__skipped__"] = skipped
    return ns


def _exec_module(path: Path, ns: dict, skipped: list) -> None:
    """Every side-effect-free node of one module into the shared namespace."""
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        seg = ast.get_source_segment(src, node)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("brain"):
            continue                   # intra-brain imports: the joined namespace already has the names
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            try:
                exec(compile(seg, "webui_extract", "exec"), ns)
            except Exception:
                skipped.append(seg.split("\n")[0])
            if "ZoneInfo" in ns:
                ns["ZoneInfo"] = safe_zoneinfo
        elif isinstance(node, ast.Try):
            if _try_block_is_harmless(node):
                try:
                    exec(compile(seg, "webui_extract", "exec"), ns)
                except Exception:
                    skipped.append("try-block@%d" % node.lineno)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.decorator_list:
                skipped.append(node.name)
                continue
            try:
                exec(compile(seg, "webui_extract", "exec"), ns)
            except Exception:            # e.g. an annotation naming an absent SDK type
                skipped.append(node.name)
        elif isinstance(node, ast.ClassDef):
            try:
                exec(compile(seg, "webui_extract", "exec"), ns)
            except Exception:            # a base class or a decorator the offline namespace lacks
                skipped.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            if _safe_value(node.value):
                try:
                    exec(compile(seg, "webui_extract", "exec"), ns)
                except Exception:
                    skipped.append("assign@%d" % node.lineno)
            else:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                skipped.extend(getattr(t, "id", "?") for t in targets)


class _LiveNamespace:
    """`live` in the split brain modules: the brain server's module globals, which this fixture substitutes."""

    def __init__(self, ns):
        self.__dict__["_ns"] = ns

    def __getattr__(self, name):
        try:
            return self.__dict__["_ns"][name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        self.__dict__["_ns"][name] = value


class _ExtractedContext:
    """The AppContext the extracted brain functions read, resolved against their namespace: the hooks are
    the module's own functions, and a test may replace one, so each lookup goes back to the namespace."""

    def __init__(self, ns):
        self.ns = ns

    @property
    def unconsolidated_turns(self):
        return self.ns["_unconsolidated_turns"]

    @property
    def memory_block(self):
        return self.ns["build_memories_block"]

    @property
    def fill_deep_defaults(self):
        return self.ns["_fill_deep_defaults"]

    @property
    def default_surface_model(self):
        return self.ns.get("DEFAULT_SURFACE_MODEL", "")

    @property
    def default_deep_model(self):
        return self.ns.get("DEFAULT_DEEP_MODEL", "")

    # context field -> the brain server name it stands for, for the hooks the wiring normally installs
    HOOKS = {"mark_complete": "f_mark_complete", "voice_stopped": "_voice_stopped",
             "start_open": "_start_open_gen", "start_message": "_start_message_gen",
             "start_inject": "_start_inject_gen", "protect_latest": "_protect_latest",
             "run_generation": "_ws_run_generation", "run_reflection": "run_thinking_once",
             "cancel_turn": "_cancel_turn_gen", "idle_watch_loop": "_idle_watch_loop",
             "maybe_fire_open": "_maybe_fire_open", "trigger_thinking": "trigger_thinking_async"}

    def __getattr__(self, name):
        if name == "ns":
            raise AttributeError(name)
        if name in self.ns:
            return self.ns[name]
        if name in self.HOOKS:
            return self.ns[self.HOOKS[name]]
        # a service the wiring attaches (telemetry, the tool hooks): absent here, like AppContext's None
        return self.ns.get(name.upper())


def prepare_prompt_namespace(ns: dict) -> dict:
    """Common offline overrides: absolute template/scene paths, empty caches, frozen clock,
    fresh locks and state, silent print."""
    ns["print"] = lambda *a, **k: None
    ns["datetime"] = FrozenDatetime
    # the brain's clock zone, pinned to the frozen clock's: the brain server loads LOCAL_TZ from settings.json → app
    # (a call, which the extractor skips), and the tests must not follow the owner's configured zone
    ns["LOCAL_TZ"] = FrozenDatetime.FIXED.tzinfo
    for key, name in (("TEMPLATE_FILE", "deep.txt"), ("SURFACE_TEMPLATE_FILE", "surface.txt"),
                      ("THINKING_TEMPLATE_FILE", "thinking.txt")):
        ns[key] = str(PROMPTS / name)
    for cache in ("_template_cache", "_surface_template_cache", "_thinking_template_cache",
                  "_scenes_cache", "_memory_template_cache"):
        ns[cache] = None
    ns["_think_state_lock"] = threading.Lock()
    ns["_think_lock"] = threading.RLock()
    ns["_hist_lock"] = threading.RLock()
    ns["_pending_think"] = None
    ns["THINKING_LOG"] = []
    ns["CONVERSATION_HISTORY"] = []
    ns.setdefault("CONSOLIDATED_MEMORIES", [])
    ns.setdefault("_COMPLETED_CPS", set())
    ns["ctx"] = _ExtractedContext(ns)
    ns["live"] = _LiveNamespace(ns)
    return ns
