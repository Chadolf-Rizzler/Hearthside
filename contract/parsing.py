"""The shared tag/quote regexes and the sanitiser both parsers run."""


from __future__ import annotations

import re
import unicodedata
from typing import Dict, Optional, List

from contract.emotions import resolve_emotion, DEFAULT_EMOTION
from contract.emotions import lang_counts
from contract.emotions import strip_controls, CONTINUE_RE, HELP_RE, strip_sfx
from contract import markers as _markers
from contract.markers import ANY_SFX_LIKE_RE


OPEN_QUOTES = "“\"「『"
CLOSE_QUOTES = "”\"」』"
_QUOTE_CLOSE_FOR = {"“": "”\"", "\"": "”\"", "「": "」", "『": "』"}
# `(?<!\[)` keeps the tag pattern off the inside of a `[[THINK]]` / `[[SFX:Laugh]]` marker: without
# it, the `[THINK]` part of the marker would parse as an emotion tag with `] …` as bare speech.
_TAG_TOKEN = r"(?<!\[)\[\s*([A-Za-z][A-Za-z_\- ,]*?)\s*(?:\d+(?:\.\d+)?\s*)?\]"
TAG_RE = re.compile(_TAG_TOKEN)
# A tagged quote closes at its matching close quote, at the next tag (the model forgot to
# close), or at the end; corner brackets pair strictly, so 『...』 inside "..." stays inside.
_NESTED_TAG_AHEAD = r"(?=\s*\[[A-Za-z][A-Za-z_\- ,]*?\s*(?:\d+(?:\.\d+)?\s*)?\])"
TAGGED_QUOTE_RE = re.compile(
    _TAG_TOKEN + r"\s*[:：]?\s*(?:"
    r"[“\"](?P<b1>.*?)(?:[”\"]|" + _NESTED_TAG_AHEAD + r"|\Z)|"
    r"「(?P<b2>.*?)(?:」|" + _NESTED_TAG_AHEAD + r"|\Z)|"
    r"『(?P<b3>.*?)(?:』|" + _NESTED_TAG_AHEAD + r"|\Z))", re.S)
# `[tag]` followed by unquoted text on the same line: speech with missing quotes (but not a
# (parenthesis), which is a thought written after a tag).
TAGGED_BARE_RE = re.compile(_TAG_TOKEN + r"[ \t]*[:：]?[ \t]*([^\n“\"「『\[（(][^\n]*)")
# The protocol markers (speech / thought labels, language label) live in contract.markers.
THINK_RE = _markers.THINK_RE
SAY_RE = _markers.SAY_RE
LANG_TAG_RE = _markers.LANG_TAG_RE
MD_SPAN_RE = re.compile(r"[*＊]{1,2}([^*＊\n]{1,120})[*＊]{1,2}")
LITERAL_NL_RE = re.compile(r"\\n")
_SEPARATOR_RE = re.compile(r"^[\s\-—–_=~·]*$")
_PUNCT_ONLY_RE = re.compile(r"^[\s,，.。、!！?？…—\-~～:：;；]*$")


def _md_span(m: "re.Match") -> str:
    inner = m.group(1).strip()
    han, kana, latin = lang_counts(inner)
    if han and not latin and len(inner) <= 12:      # *笑了一下* : a narrated action
        return " "
    return inner                                     # *The Glass Orchard* : emphasis


def sanitize_speech(text: str) -> str:
    """Text that will be spoken: `[[SFX:Laugh]]` tags stay (the speech layer plays them); leaked
    markers, control markers, markdown asterisks, literal backslash-n and stray quotes go."""
    t = LANG_TAG_RE.sub("", text or "")
    t = strip_controls(t)
    t = _markers.ANY_MARKER_RE.sub(" ", t)
    t = MD_SPAN_RE.sub(_md_span, t)
    t = LITERAL_NL_RE.sub(" ", t)
    t = TAG_RE.sub(" ", t)
    t = re.sub(r"[“”\"「」『』]", "", t)
    t = " ".join(t.split())
    return t.strip()


def _norm_for_match(s: str) -> str:
    return "".join(ch for ch in (s or "").lower()
                   if not unicodedata.category(ch).startswith(("P", "S", "Z")))


# ── Surface-output parsing (status / tone / mode / reply).
SURFACE_FIELDS = ("status", "tone", "mode", "reply")
_FIELD_LINE_RE = re.compile(r"^\s*(status|tone|mode|reply)\s*[:：][ \t]*(.*?)\s*$", re.I)


def norm_status(s: str) -> str:
    t = (s or "").strip().lower()
    if not t:
        return "ok"
    if "unfin" in t or "没说完" in t or "half" in t:
        return "unfinished"
    if ("not" in t and "me" in t) or "不是" in t or "别人" in t or "杂音" in t:
        return "not-for-me"
    return "ok"


def norm_mode(s: str, reply: str, status: str = "ok") -> str:
    """say / say+think / think. An empty reply in say mode becomes think only when the turn is
    addressed to her (status ok); for unfinished / not-for-me turns it stays silent."""
    t = re.sub(r"[\s_]+", "", (s or "").lower())
    if "think" in t and "say" in t:
        mode = "say+think"
    elif "think" in t:
        mode = "think"
    elif "say" in t:
        mode = "say"
    else:
        mode = "say" if reply else ("think" if status == "ok" else "say")
    if mode == "say" and not reply and status == "ok":
        mode = "think"
    return mode


def parse_surface(raw: str) -> dict:
    """status / tone / mode / reply. `reply` is one line; `speak_filler` is True whenever there is a
    reply line to speak (also in think mode: it is spoken and passed to the deep as the blurt)."""
    fields: Dict[str, str] = {}
    first_free_line = ""
    for line in (raw or "").splitlines():
        m = _FIELD_LINE_RE.match(line)
        if m:
            key = m.group(1).lower()
            if key not in fields:
                fields[key] = m.group(2).strip()
        elif not first_free_line and line.strip() and not TAG_RE.fullmatch(line.strip()):
            first_free_line = line.strip()
    reply = fields.get("reply", "")
    if "reply" not in fields and first_free_line:
        reply = first_free_line
    reply = sanitize_speech(reply)
    tone_raw = fields.get("tone", "")
    status = norm_status(fields.get("status", ""))
    return {"status": status, "tone_raw": tone_raw,
            "tone": resolve_emotion(tone_raw), "mode": norm_mode(fields.get("mode", ""), reply, status),
            "reply": reply, "speak_filler": bool(reply)}


# ── Blurt-prefix detection: the deep repeating the surface's opener.
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f]")
_LEAD_PUNCT = " \t,，.。…、;；:：!！?？-—–"
# Blurt strip (owner request): the deep repeats the first sentence or first words of the surface's
# blurt, so a repeated prefix is stripped (never cutting a sentence into a fragment).
BLURT_MIN_LATIN = 6
BLURT_MIN_CJK = 3
BLURT_MIN_SHARE = 0.7
_CLAUSE_PUNCT_RE = re.compile(r"[.!?。！？…]")   # sentence-final only: "Okay, so—" is a shared opener, not a repeated clause


def _match_units(s: str) -> list:
    """Letters/digits/CJK of `s` as (lower char, raw index, boundary after it); punctuation and spaces are
    skipped, and every CJK character is a word of its own."""
    units = []
    n = len(s or "")
    for i, ch in enumerate(s or ""):
        if ch.isspace() or unicodedata.category(ch).startswith(("P", "S", "Z", "C")):
            continue
        nxt = s[i + 1] if i + 1 < n else ""
        boundary = (not nxt or nxt.isspace() or unicodedata.category(nxt).startswith(("P", "S", "Z", "C"))
                    or bool(_CJK_RE.match(ch)) or bool(_CJK_RE.match(nxt)))
        folded = unicodedata.normalize("NFKC", ch)      # full-width letters/digits (ＯＫ) compare as plain ones
        units.append(((folded if len(folded) == 1 else ch).lower(), i, boundary))
    return units


def blurt_threshold(blurt: Optional[str]) -> int:
    """Minimum normalised characters a repeated prefix must have (6 for spaced scripts, 3 for CJK)."""
    units = _match_units(blurt or "")
    if not units:
        return 0
    cjk = sum(1 for u in units if _CJK_RE.match(u[0])) * 2 > len(units)
    return BLURT_MIN_CJK if cjk else BLURT_MIN_LATIN


def _repeat_counts(blurt: str, bu: list, matched: int) -> bool:
    """A prefix of `matched` units counts as a repeat when the blurt has clause punctuation right after it
    (the deep repeated a whole sentence/clause) or when it covers BLURT_MIN_SHARE of the blurt."""
    if matched <= 0:
        return False
    if matched >= len(bu):
        return True
    if matched / len(bu) >= BLURT_MIN_SHARE:
        return True
    span = blurt[bu[matched - 1][1] + 1:bu[matched][1]]
    return bool(_CLAUSE_PUNCT_RE.search(span))


# Widened from 147 real turns: the deep may put a short lead-in before the echo, or repeat a later
# clause instead of the blurt's start. A lead-in of at most BLURT_MAX_LEAD letters is dropped with it.
BLURT_MAX_LEAD = 12
# A repeated later clause must begin right after punctuation in the blurt, end at its end or before a
# sentence-final mark, and cover this share ("Let's go" of "Okay. Let's go." covers 0.60 and stays).
BLURT_MIN_CLAUSE_SHARE = 0.65
_LEAD_BOUNDARY_RE = re.compile(r"[,，、;；:：.!?。！？…—–\-]")   # where a later clause may begin inside the blurt
_ECHO_TAIL = _LEAD_PUNCT + "'\"’”」』)）"                       # what an echo drags along after its last word
# A lead-in is only ever an interjection ("Wait, hold on—", "...Yeah.", "哈哈，"): a lead-in made of anything
# else ("Hermes, what's 17 times 23?" before the surface's "17 times 23? Hold on—") is her own sentence, kept.
BLURT_LEAD_WORDS = frozenset((
    "wait", "hold", "on", "hang", "yeah", "yes", "yep", "yup", "no", "nope", "nah", "hmm", "hm", "mm", "mmm",
    "huh", "hah", "ha", "haha", "hahaha", "heh", "oh", "ah", "aw", "ooh", "okay", "ok", "well", "right", "so",
    "um", "uh", "hey", "wow", "whoa", "ugh", "oops", "see", "look", "geez", "god", "man", "dude", "honestly",
    "嗯", "哦", "啊", "呃", "诶", "欸", "呀", "哈", "哈哈", "等", "等等", "等一下", "等下", "好", "好吧", "好的",
    "是", "是的", "对", "对了", "行", "哇", "啧", "噢", "唔", "嘛", "那", "那个", "不", "不是",
    "え", "えっ", "ええ", "うん", "ううん", "ああ", "あ", "まあ", "はい", "いや", "ちょっと", "待って", "えー", "へえ", "ふーん",
))


def _is_lead_in(letters: str) -> bool:
    """True when `letters` (a lead-in with spaces and punctuation removed) is made only of interjections."""
    n = len(letters)
    if not n:
        return True
    ok = [True] + [False] * n
    for i in range(1, n + 1):
        ok[i] = any(ok[j] and letters[j:i] in BLURT_LEAD_WORDS for j in range(max(0, i - 8), i))
    return ok[n]


def strip_echo_tail(rest: str) -> str:
    """What follows a stripped echo: its closing quote/bracket and punctuation go with it."""
    return (rest or "").lstrip(_ECHO_TAIL)


def _run_counts(blurt: str, bu: list, start: int, run: int) -> bool:
    """A run of `run` units matching the blurt from unit `start` counts as a repeat: the prefix rule from the
    blurt's start, otherwise the later-clause rules (boundary, end, BLURT_MIN_CLAUSE_SHARE)."""
    if run <= 0:
        return False
    if start == 0:
        return _repeat_counts(blurt, bu, run)
    if run / len(bu) < BLURT_MIN_CLAUSE_SHARE:
        return False
    if not _LEAD_BOUNDARY_RE.search(blurt[bu[start - 1][1] + 1:bu[start][1]]):
        return False
    end = start + run
    if end >= len(bu):
        return True
    return bool(_CLAUSE_PUNCT_RE.search(blurt[bu[end - 1][1] + 1:bu[end][1]]))


def _align(tu: list, bu: list, ts: int, bs: int) -> tuple:
    """Match tu[ts:] against bu[bs:] unit by unit: (units compared, units matched at the last common word
    boundary, raw cut index in the text right after that boundary)."""
    i = last_boundary = cut = 0
    n = min(len(tu) - ts, len(bu) - bs)
    while i < n and tu[ts + i][0] == bu[bs + i][0]:
        if tu[ts + i][2] and bu[bs + i][2]:
            last_boundary, cut = i + 1, tu[ts + i][1] + 1
        i += 1
    return i, last_boundary, cut


def _blurt_alignment(text: str, blurt: Optional[str]) -> tuple:
    """How the start of `text` repeats `blurt`: each lead-in boundary (within BLURT_MAX_LEAD letters) against
    each word boundary of the blurt -> (state, cut, matched, full, threshold, start), see match_blurt_prefix."""
    bu = _match_units(blurt or "")
    tu = _match_units(text or "")
    threshold = blurt_threshold(blurt)
    if not bu:
        return ("no", 0, 0, False, 0, 0)
    if not tu:
        return ("pending", 0, 0, False, threshold, 0)
    blurt_starts = [0] + [k + 1 for k in range(len(bu) - 1) if bu[k][2]]
    text_starts = [0]
    for k in range(min(len(tu) - 1, BLURT_MAX_LEAD)):      # lead-in boundaries, as long as it stays an interjection
        if tu[k][2]:
            if not _is_lead_in("".join(u[0] for u in tu[:k + 1])):
                break
            text_starts.append(k + 1)
    best = pending = None
    for ts in text_starts:
        for bs in blurt_starts:
            i, last_boundary, cut = _align(tu, bu, ts, bs)
            if i == 0:
                continue
            whole = bs == 0 and i == len(bu) and last_boundary == i
            # the whole blurt repeated counts however short it is ("Tacos?", "I know."); anything shorter
            # than the whole must reach the threshold and pass the clause/share rules
            if whole or (last_boundary >= threshold and _run_counts(blurt or "", bu, bs, last_boundary)):
                if best is None or cut > best[0]:
                    best = (cut, last_boundary, whole, bs)
            elif ts + i == len(tu) and bs + i < len(bu):           # text ran out while still matching
                if pending is None or last_boundary > pending[0]:
                    pending = (last_boundary, bs)
    if best is not None:
        return ("strip", best[0], best[1], best[2], threshold, best[3])
    if pending is not None:
        return ("pending", 0, pending[0], False, threshold, pending[1])
    return ("no", 0, 0, False, threshold, 0)


def match_blurt_prefix(text: str, blurt: Optional[str]) -> tuple:
    """Compare the start of `text` with `blurt`, ignoring case, punctuation, symbols and spaces. Returns
    (state, cut, matched, full, threshold): "no", "strip" (drop text[:cut]) or "pending" (still matching)."""
    return _blurt_alignment(text, blurt)[:5]


def dedupe_blurt(text: str, blurt: Optional[str]) -> str:
    """Drop the surface's blurted opener repeated at the start of `text` (whole line, first sentence, first
    words, a later clause, or any of those behind a short lead-in); a pure repeat becomes empty."""
    state, cut, matched, full, threshold, start = _blurt_alignment(text, blurt)
    if state == "strip":
        return strip_echo_tail(text[cut:])
    if state == "pending" and matched >= threshold and _run_counts(blurt or "", _match_units(blurt or ""), start, matched):
        return ""
    return text


# ── Non-streaming extraction of the deep output (the brain side).
def _line_prefix_is_clear(masked: str, line_start: int, i: int) -> bool:
    """True when only whitespace, punctuation, masked spans, an SFX tag or a [[SAY]] label precedes i."""
    prefix = masked[line_start:i]
    prefix = SAY_RE.sub("", prefix)
    prefix = ANY_SFX_LIKE_RE.sub("", prefix)
    return bool(_PUNCT_ONLY_RE.match(prefix))


def _mask(mask: List[str], start: int, end: int) -> None:
    for i in range(start, end):
        if mask[i] != "\n":
            mask[i] = " "


def _tagged_quotes(mask: List[str], found: List[dict]) -> None:
    """Rule 1: `[tag]"..."` anywhere is speech (tag resolved through resolve_emotion); the segment
    ends at the matching close quote, at the next `[tag]`, or at the end of the text."""
    raw = "".join(mask)
    for m in TAGGED_QUOTE_RE.finditer(raw):
        body = m.group("b1") or m.group("b2") or m.group("b3") or ""
        found.append({"start": m.start(), "text": sanitize_speech(body),
                      "tone": resolve_emotion(m.group(1)), "tagged": True})
        _mask(mask, m.start(), m.end())


def _bare_tags(mask: List[str], found: List[dict]) -> None:
    """Rule 2: `[tag]` followed by unquoted text on the same line is speech (missing
    quotes tolerated), unless that text is a (parenthesis)."""
    for m in TAGGED_BARE_RE.finditer("".join(mask)):
        body = m.group(2)
        if THINK_RE.search(body) or not body.strip():
            continue
        found.append({"start": m.start(), "text": sanitize_speech(body),
                      "tone": resolve_emotion(m.group(1)), "tagged": True})
        _mask(mask, m.start(), m.end())


def _untagged_quotes(mask: List[str], found: List[dict], think_pos: int) -> None:
    """Rule 3: before the thought boundary, an untagged quote with an empty line prefix (or only [[SAY]], an
    SFX tag, punctuation) and nothing after its close is speech; tone = last tag, else casual_neutral."""
    masked = "".join(mask)
    i = line_start = 0
    while i < think_pos:
        ch = masked[i]
        if ch == "\n":
            line_start = i + 1
            i += 1
            continue
        if ch not in OPEN_QUOTES or not _line_prefix_is_clear(masked, line_start, i):
            i += 1
            continue
        closers = _QUOTE_CLOSE_FOR[ch]
        close = next((j for j in range(i + 1, len(masked)) if masked[j] in closers), None)
        if close is None or close > think_pos:
            i += 1
            continue
        nl2 = masked.find("\n", close + 1)
        tail = masked[close + 1:nl2 if nl2 != -1 else len(masked)]
        tail = ANY_SFX_LIKE_RE.sub("", tail).lstrip()
        if not (_PUNCT_ONLY_RE.match(tail) or tail[:1] in OPEN_QUOTES or tail.startswith("[")):
            i += 1
            continue
        last = max((f for f in found if f["start"] < i), key=lambda f: f["start"], default=None)
        found.append({"start": i, "text": sanitize_speech(masked[i + 1:close]),
                      "tone": last["tone"] if last else DEFAULT_EMOTION, "tagged": False})
        _mask(mask, i, close + 1)
        masked = "".join(mask)
        i = close + 1


def _segments(found: List[dict], blurt: Optional[str]) -> List[dict]:
    """Rules 1-3 in order, each quote deduped against what the surface already said."""
    found.sort(key=lambda x: x["start"])
    segments = []
    for k, f in enumerate(found):
        text = f["text"]
        if k == 0 and blurt:
            text = dedupe_blurt(text, blurt)
        if text:
            segments.append({"text": text, "tone": f["tone"]})
    return segments


def _speech(segments: List[dict]) -> str:
    speech = " ".join(strip_sfx(s["text"]).strip() for s in segments).strip()
    return " ".join(speech.split())


def _thought(masked: str, think_m) -> str:
    """Rule 5: everything after the boundary is thought; unquoted lines before it too."""
    after = masked[think_m.end():] if think_m else masked
    thought_lines = []
    for ln in after.splitlines():
        ln = SAY_RE.sub("", ln)
        ln = TAG_RE.sub("", ln)
        ln = strip_sfx(strip_controls(ln)).strip().lstrip("，。、 ")
        if ln and not _SEPARATOR_RE.match(ln):
            thought_lines.append(ln)
    return "\n".join(thought_lines).strip()


def extract_deep(raw: str, blurt: Optional[str] = None) -> dict:
    """Non-streaming extraction (brain side) -> {segments, speech, thought, needs_help, wants_continue}; the
    rules mirror the streaming extractor (tagged/quoted speech, then thought after the [[THINK]] boundary)."""
    raw = raw or ""
    think_m = THINK_RE.search(raw)
    think_pos = think_m.start() if think_m else len(raw)
    help_m = HELP_RE.search(raw)
    if help_m and help_m.start() < think_pos and raw[help_m.end():].strip():
        think_pos = help_m.start()
    found: List[dict] = []
    mask = list(raw)
    _tagged_quotes(mask, found)
    _bare_tags(mask, found)
    _untagged_quotes(mask, found, think_pos)
    segments = _segments(found, blurt)
    return {"segments": segments, "speech": _speech(segments), "thought": _thought("".join(mask), think_m),
            "needs_help": bool(HELP_RE.search(raw)), "wants_continue": bool(CONTINUE_RE.search(raw))}
