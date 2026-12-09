"""The prompt-template placeholder contract and its self-check (CLI: --check-templates DIR)."""


from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple, Optional

from contract.emotions import EMOTION_SETS, REGISTERS
from contract.emotions import SFX_NAMES
from hearthside.config import DEFAULT_PERSONA_NAME


DEEP_REQUIRED = ("current_time", "memories_block", "conversation_history",
                 "pending_mind", "blurt_block", "say_marker", "deep_instruction", "language_line")
# Identity tokens any template may use in its prose: who she is, who she lives with and where
# (settings.json → app persona_name / user_name / city).
IDENTITY_PLACEHOLDERS = ("user_name", "city", "persona_name")
DEEP_OPTIONAL = ("danmaku_picks",) + IDENTITY_PLACEHOLDERS
SURFACE_REQUIRED = ("current_time", "memories_block", "conversation_history", "detected_lang")
SURFACE_OPTIONAL = IDENTITY_PLACEHOLDERS
THINKING_REQUIRED = ("current_time", "memories_block", "thinking_history", "deep_request")
THINKING_OPTIONAL = IDENTITY_PLACEHOLDERS
# The cache-static region ends at this placeholder in all three templates.
DYNAMIC_START = "current_time"
# Order constraints: the time line, memory block, the recent history (15 turns, ending with the user
# line), and the short per-turn closing lines.
_ORDER = {
    "deep": [
        ("current_time", "conversation_history"), ("conversation_history", "memories_block"),
        ("memories_block", "pending_mind"), ("pending_mind", "blurt_block"),
        ("blurt_block", "say_marker"), ("say_marker", "deep_instruction"),
        ("deep_instruction", "language_line")],
    "surface": [
        ("current_time", "conversation_history"), ("conversation_history", "memories_block"),
        ("memories_block", "detected_lang")],
    "thinking": [
        ("current_time", "thinking_history"), ("thinking_history", "memories_block"),
        ("memories_block", "deep_request")],
}
TSUNDERE_EXAMPLE = '[casual_shy]"It\'s, it\'s not like I care what you said."'
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
_VOCAB_LINE_RE = re.compile(r"^\s*(polite|casual|serious|intimate|whisper)\s*[:：]\s*([a-z_ ]+?)\s*$", re.M)
KNOWN_PLACEHOLDERS = frozenset(DEEP_REQUIRED + DEEP_OPTIONAL + SURFACE_REQUIRED + SURFACE_OPTIONAL
                               + THINKING_REQUIRED + ("weekday", "weekday_yesterday", "local_time"))


def check_template(kind: str, text: str) -> List[str]:
    """Problems with a template file (empty list = OK)."""
    req, opt = {"deep": (DEEP_REQUIRED, DEEP_OPTIONAL), "surface": (SURFACE_REQUIRED, SURFACE_OPTIONAL),
                "thinking": (THINKING_REQUIRED, THINKING_OPTIONAL)}[kind]
    problems: List[str] = []
    if text.startswith("﻿"):
        problems.append("file starts with a UTF-8 BOM")
    names = _PLACEHOLDER_RE.findall(text)
    counts: Dict[str, int] = {}
    for n in names:
        counts[n] = counts.get(n, 0) + 1
    for n in req:
        if counts.get(n, 0) == 0:
            problems.append(f"missing placeholder {{{n}}}")
        elif counts[n] > 1:
            problems.append(f"placeholder {{{n}}} appears {counts[n]} times")
    for n in counts:
        if n not in req and n not in opt:
            problems.append(f"unknown placeholder {{{n}}}")
    pos = {n: text.find("{" + n + "}") for n in counts}
    for a, b in _ORDER[kind]:
        if a in pos and b in pos and pos[a] > pos[b]:
            problems.append(f"{{{a}}} must come before {{{b}}}")
    if kind in ("deep", "surface"):
        vocab = {m.group(1): set(m.group(2).split()) for m in _VOCAB_LINE_RE.finditer(text)}
        for r in REGISTERS:
            if r not in vocab:
                problems.append(f"no emotion vocabulary line for register {r} (expected `{r}: ...`)")
            elif vocab[r] != set(EMOTION_SETS[r]):
                extra = sorted(vocab[r] - set(EMOTION_SETS[r]))
                missing = sorted(set(EMOTION_SETS[r]) - vocab[r])
                problems.append(f"emotion vocabulary for {r} differs: extra={extra} missing={missing}")
        for n in SFX_NAMES:
            if n not in text:
                problems.append(f"sound effect {n} not listed")
    if kind == "deep" and TSUNDERE_EXAMPLE not in text:
        problems.append("tsundere format example missing (must stay as in the original)")
    if kind == "deep" and "[TEMPLATE]" in text:
        problems.append("deep template still contains a literal [TEMPLATE] line (use {deep_instruction})")
    return problems


def leftover_placeholders(filled: str) -> List[str]:
    """Known placeholder names still present after filling."""
    return sorted({n for n in _PLACEHOLDER_RE.findall(filled) if n in KNOWN_PLACEHOLDERS})


def split_static(template: str) -> Tuple[str, str]:
    """(cache-static prefix, dynamic remainder) at {current_time}."""
    idx = template.find("{" + DYNAMIC_START + "}")
    if idx == -1:
        return template, ""
    return template[:idx], template[idx:]


# ── Shared prompt fragments: one text block injected into more than one persona file.
# `shared/<name>.txt` replaces `{shared_<name>}` at load time; the indentation of the placeholder
# line is applied to every fragment line, so each template keeps its own layout.
FRAGMENT_SUBDIR = "shared"
_FRAGMENT_PREFIX = "shared_"


def fragment_path(folder, name: str) -> Path:
    return Path(folder) / FRAGMENT_SUBDIR / (name + ".txt")


def _inject_fragment(text: str, placeholder: str, block: str) -> str:
    """A placeholder at the start of a line takes that line's indentation on every fragment line;
    anywhere else it is replaced in place."""
    pattern = re.compile(r"(?m)^([ \t]*)" + re.escape(placeholder))
    text, _ = pattern.subn(lambda m: m.group(1) + block.replace("\n", "\n" + m.group(1)), text)
    return text.replace(placeholder, block)


def expand_fragments(text: str, folder) -> str:
    """Every `{shared_<name>}` becomes `shared/<name>.txt`, laid out under the placeholder's
    indentation. A missing fragment is an error: the raw placeholder must never reach the model."""
    names = sorted({n for n in _PLACEHOLDER_RE.findall(text) if n.startswith(_FRAGMENT_PREFIX)})
    for name in names:
        path = fragment_path(folder, name[len(_FRAGMENT_PREFIX):])
        try:
            block = path.read_bytes().decode("utf-8-sig").rstrip("\n")
        except OSError as error:
            raise FileNotFoundError(f"prompt fragment not found: {path}") from error
        text = _inject_fragment(text, "{" + name + "}", block)
    return text


def check_template_dir(folder: Path) -> Dict[str, List[str]]:
    files = {"deep": "deep.txt", "surface": "surface.txt", "thinking": "thinking.txt"}
    out = {}
    for kind, name in files.items():
        p = Path(folder) / name
        if not p.is_file():
            out[name] = [f"missing file {p}"]
            continue
        try:
            text = expand_fragments(p.read_bytes().decode("utf-8"), folder)
        except FileNotFoundError as error:
            out[name] = [str(error)]
            continue
        out[name] = check_template(kind, text)
    return out


def read_text_bom(path) -> str:
    """UTF-8 text with an optional BOM stripped (templates, config)."""
    return Path(path).read_bytes().decode("utf-8-sig")


# ── Natural-language rendering of remembered time and speaker names.
# Every timestamp becomes a perceived relative phrase plus the time of day, never a raw date.
# The memory block is rendered in English for every language: one language path, no per-language
# tables. The helpers below still accept `lang` so callers keep their call sites, and ignore it
# (Chinese was the only other rendering and is no longer supported).
_REL_BUCKETS = [  # (upper bound in minutes, English phrase)
    (20, "a few minutes ago"),
    (45, "half an hour ago"),
    (90, "an hour ago"),
    (150, "two hours ago"),
    (210, "three hours ago"),
    (510, "a few hours ago"),
    (990, "half a day ago"),
    (36 * 60, "a day ago"),
    (60 * 60, "two days ago"),
    (84 * 60, "three days ago"),
    (6.5 * 24 * 60, "a few days ago"),
    (10.5 * 24 * 60, "a week ago"),
    (17.5 * 24 * 60, "two weeks ago"),
    (22 * 24 * 60, "three weeks ago"),
    (27 * 24 * 60, "a few weeks ago"),
    (45 * 24 * 60, "a month ago"),
    (75 * 24 * 60, "two months ago"),
    (105 * 24 * 60, "three months ago"),
    (150 * 24 * 60, "a few months ago"),
    (270 * 24 * 60, "half a year ago"),
    (450 * 24 * 60, "a year ago"),
]
_REL_BEYOND = "more than a year ago"
_REL_UNKNOWN = "a while back"
_REL_FUTURE = "just now"
# Time of day uses the persona's own period names (same boundaries as brain/prompt_context.py's _period).
_PERIODS = [  # (start hour inclusive, end hour exclusive, English period name)
    (5, 8, "early morning"), (8, 12, "morning"), (12, 14, "noon"),
    (14, 17, "afternoon"), (17, 19, "evening"), (19, 22, "night"),
]
_LATE_NIGHT = "late night"
_PERIOD_FROM_MINUTES = 90         # attach the time of day from "two hours ago" onwards


def parse_when(value) -> Optional[datetime]:
    """'2026-07-01 20:37:40' | '2026-07-01' | ISO 8601 | datetime -> naive local datetime (None if unusable)."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    s = str(value or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def time_of_day(dt: Optional[datetime], lang: str = "en") -> str:
    if dt is None:
        return ""
    for start, end, name in _PERIODS:
        if start <= dt.hour < end:
            return name
    return _LATE_NIGHT


def perceived_ago(when, now, lang: str = "en") -> str:
    """Perceived distance between `when` and `now` (both naive local datetimes)."""
    dt = parse_when(when)
    if dt is None or now is None:
        return _REL_UNKNOWN
    minutes = (parse_when(now) - dt).total_seconds() / 60.0
    if minutes < -5:
        return _REL_FUTURE
    for bound, en in _REL_BUCKETS:
        if minutes < bound:
            return en
    return _REL_BEYOND


_SPAN_NEUTRAL = "a while"


def perceived_span(minutes, lang: str = "en") -> str:
    """The perceived length of a gap of `minutes`: the perceived_ago buckets without their trailing "ago";
    None, a non-number or a negative value gives the neutral span (nothing is invented)."""
    try:
        value = float(minutes)
    except (TypeError, ValueError):
        value = None
    if value is None or value != value or value < 0:
        return _SPAN_NEUTRAL
    for bound, text in _REL_BUCKETS:
        if value < bound:
            return text[:-len(" ago")]
    return _REL_BEYOND[:-len(" ago")]


def when_phrase(when, now, lang: str = "en", date_only: bool = False) -> str:
    """The perceived gap plus the time of day (e.g. 'three months ago in the morning'). Below ~3.5 hours
    of day is omitted (it is implied); `date_only` records (no clock) never get one."""
    dt = parse_when(when)
    ago = perceived_ago(dt, now, lang)
    if dt is None or date_only:
        return ago
    minutes = (parse_when(now) - dt).total_seconds() / 60.0 if now is not None else 0
    if minutes < _PERIOD_FROM_MINUTES:
        return ago
    return f"{ago} in the {time_of_day(dt, lang)}"


# The character this brain plays (runtime.install sets it from config/settings.json "app" persona_name).
PERSONA_NAME = DEFAULT_PERSONA_NAME

def speaker_name(speaker: str, user_name: str, lang: str = "en") -> str:
    """speaker=user -> the configured user name; speaker=assistant -> the first person ("I")."""
    s = (speaker or "").strip().lower()
    if s in ("user", "human"):
        return user_name
    if s in ("assistant", "ai", "me") or s == PERSONA_NAME.lower():
        return "I"
    return speaker or user_name
