"""The streaming regexes and their partial-tail helpers: is this tail still undecided (a match could still
start or complete), so the stages have to hold it?"""


from __future__ import annotations

import logging
import re
from typing import Optional, List, Tuple, Dict

from contract.emotions import CONTROL_RE, resolve_emotion
from contract.markers import ANY_MARKER_RE, CONTROL_PARTIAL_RE, LANG_LABEL_WORDS, LANG_TAG_RE
from contract.parsing import MD_SPAN_RE, LITERAL_NL_RE, TAG_RE, _md_span, dedupe_blurt, match_blurt_prefix, strip_echo_tail, _FIELD_LINE_RE, sanitize_speech
from voice.sfx import SfxScanner, make_sfx_delta


# sanitize_speech's quote-removal step (the same characters)
_QUOTE_MARK_RE = re.compile(r"[“”\"「」『』]")
_LANG_OPEN = "（("
_LANG_CLOSE = "）)"
_STARS = "*＊"
# a tail that could yet become TAG_RE (`[ tag 0.5]`)
_TAG_PARTIAL_RE = re.compile(r"\[\s*(?:[A-Za-z][A-Za-z_\- ,]*\s*(?:\d+(?:\.\d*)?\s*)?)?")
# an unfinished look-ahead for the next tag inside a quote (no space after `[`)
_AHEAD_PARTIAL_RE = re.compile(r"\[(?:[A-Za-z][A-Za-z_\- ,]*\s*(?:\d+(?:\.\d*)?\s*)?)?")
# an unfinished TAGGED_QUOTE_RE start (`[tag]` plus a space or colon, the quote not yet there)
_PENDING_OPEN_RE = re.compile(
    r"\[\s*(?:[A-Za-z][A-Za-z_\- ,]*\s*(?:\d+(?:\.\d*)?\s*)?(?:\]\s*(?:[:：]\s*)?)?)?")
# the start of a surface field line (the first half of contract.parsing._FIELD_LINE_RE)
_REPLY_HEAD_RE = re.compile(r"^\s*reply\s*[:：]", re.I)
# every line break str.splitlines knows
_LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
_LINE_BREAK_RE = re.compile("[" + re.escape(_LINE_BREAKS) + "]")


def _lang_label_undecided(buf: str) -> bool:
    """buf starts with `（` or `(` (spaces allowed before): it may still be a language label like
    `（English）`."""
    s = buf.lstrip()
    if not s or s[0] not in _LANG_OPEN:
        return False
    if LANG_TAG_RE.match(buf) or any(c in s for c in _LANG_CLOSE):
        return False
    r = s[1:].lstrip().lower()
    return any(w.lower().startswith(r) or (r.startswith(w.lower()) and not r[len(w):].strip())
               for w in LANG_LABEL_WORDS)


def _md_undecided(line: str) -> Optional[int]:
    """The first still-undecided asterisk on the last line (MD_SPAN_RE needs the characters after it);
    None when all are decided."""
    pos = 0
    n = len(line)
    while True:
        q = min((i for i in (line.find(s, pos) for s in _STARS) if i != -1), default=-1)
        if q == -1:
            return None
        m = MD_SPAN_RE.match(line, q)
        if m:
            if m.end() == n and m.end() - m.end(1) == 1:
                return q                      # one closing asterisk: a second may still come
            pos = m.end()
            continue
        if MD_SPAN_RE.match(line + "*", q) or MD_SPAN_RE.match(line + "x*", q):
            return q                          # a few more characters and it pairs up
        pos = q + 1


# What the extractors emit: (emotion_key, delta_text) pairs.
Parts = List[Tuple[Optional[str], str]]


# The streaming sanitiser: sanitize_speech's steps, one buffer at a time, plus the blurt gate.
class _Stage:
    """One step of sanitize_speech, streaming: buffer, find the safe cut, run the step before it. A safe
    cut is a point no match can cross, so later characters cannot change what precedes it."""

    def __init__(self):
        self.buf = ""

    def feed(self, s: str) -> str:
        if s:
            self.buf += s
        if not self.buf:
            return ""
        c = self.cut(self.buf)
        if c <= 0:
            return ""
        piece, self.buf = self.buf[:c], self.buf[c:]
        return self.apply(piece)

    def flush(self) -> str:
        piece, self.buf = self.buf, ""
        return self.apply(piece) if piece else ""

    def cut(self, b: str) -> int:
        return len(b)

    def apply(self, piece: str) -> str:
        return piece


class _LabelControlStage(_Stage):
    """(1) the language label at the very start `(English)`, (2) the control markers
    [[THINK_MORE]] / [[CONTINUE]], (3) any marker left inside the speech."""

    def __init__(self):
        super().__init__()
        self.first = True

    def cut(self, b: str) -> int:
        if self.first and (not b.strip() or _lang_label_undecided(b)):
            return 0
        c = len(b)
        for opener in ("[[",):
            i = b.rfind(opener)
            if i != -1 and CONTROL_PARTIAL_RE.fullmatch(b, i):
                c = min(c, i)
        if self.first:
            m = LANG_TAG_RE.match(b)
            if m and c < m.end():
                return 0
        return c

    def apply(self, piece: str) -> str:
        if self.first:
            piece = LANG_TAG_RE.sub("", piece)
            self.first = False
        return ANY_MARKER_RE.sub(" ", CONTROL_RE.sub("", piece))


class _MarkdownStage(_Stage):
    """(3) markdown asterisks (*action* is dropped whole, *emphasis* keeps its text). A match never
    crosses a line, so only the last line's undecided asterisks are held."""

    def cut(self, b: str) -> int:
        ls = b.rfind("\n") + 1
        q = _md_undecided(b[ls:])
        return len(b) if q is None else ls + q

    def apply(self, piece: str) -> str:
        return MD_SPAN_RE.sub(_md_span, piece)


class _LiteralNewlineStage(_Stage):
    """(4) a literal `\n` becomes a space; a trailing backslash is held."""

    def cut(self, b: str) -> int:
        return len(b) - 1 if b.endswith("\\") else len(b)

    def apply(self, piece: str) -> str:
        return LITERAL_NL_RE.sub(" ", piece)


class _TagStage(_Stage):
    """(5) a leftover `[tag]` becomes a space; an unfinished `[tag…` is held."""

    def cut(self, b: str) -> int:
        i = b.rfind("[")
        return i if (i != -1 and _TAG_PARTIAL_RE.fullmatch(b, i)) else len(b)

    def apply(self, piece: str) -> str:
        return TAG_RE.sub(" ", piece)


class _StreamSanitizer:
    """The streaming form of sanitize_speech: feed raw pieces, get the decided sanitized deltas. Removing
    text in one step can create a match in the next (`[*x*]` becomes `[x]`), hence the staged safe cuts."""

    def __init__(self):
        self._stages = (_LabelControlStage(), _MarkdownStage(), _LiteralNewlineStage(), _TagStage())
        self._ws = False        # whether whitespace followed the last non-space output
        self._any = False       # whether any non-space output happened yet

    def feed(self, text: str) -> str:
        t = text
        for st in self._stages:
            t = st.feed(t)
        return self._collapse(t)

    def flush(self) -> str:
        t = ""
        for st in self._stages:
            t = st.feed(t) + st.flush()
        return self._collapse(t)

    def _collapse(self, t: str) -> str:
        if not t:
            return ""
        t = _QUOTE_MARK_RE.sub("", t)
        words = t.split()
        if not words:
            if t:
                self._ws = True
            return ""
        out = []
        if self._any and (self._ws or t[0].isspace()):
            out.append(" ")
        out.append(" ".join(words))
        self._any = True
        self._ws = t[-1].isspace()
        return "".join(out)


class _BlurtGate:
    """Blurt-prefix dedupe for the first segment, the streaming form of contract.parsing.dedupe_blurt: hold
    until the segment diverges from the blurt (a long repeat is cut), flush decides at the end."""

    def __init__(self, blurt: str):
        self._blurt = blurt
        self._acc = ""
        self._open = not (blurt or "").strip()

    def feed(self, s: str) -> str:
        if self._open or not s:
            return s
        self._acc += s
        state, cut, matched, full, threshold = match_blurt_prefix(self._acc, self._blurt)
        if state == "pending":
            return ""                         # still matching the blurt character by character: hold
        if state == "strip":
            rest = strip_echo_tail(self._acc[cut:])   # the echo's closing quote and punctuation go with it
            if not rest:
                return ""                     # so far all repetition (with the punctuation after it): hold
            self._open, self._acc = True, ""
            return rest
        out, self._acc, self._open = self._acc, "", True
        return out

    def flush(self) -> str:
        if self._open:
            return ""
        out = dedupe_blurt(self._acc, self._blurt)
        self._acc, self._open = "", True
        return out


# The surface half: reply / tone, streamed from the status-tone-mode-reply format.
_log = logging.getLogger("hearthside")      # the gateway's logger


class SurfaceSpeechExtractor:
    """The surface format (status / tone / mode / reply): reply is the line after `reply:`, a think-mode
    filler is spoken too, and tone is fixed once the reply streams so a late tone cannot change audio already sent."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self._raw = ""
        self._line_start = 0
        self._fields: Dict[str, str] = {}
        self._free_line: Optional[str] = None
        self._reply_fed: Optional[int] = None     # how far into raw the reply body is fed; None = no reply line yet
        self._reply_done = False
        self._san = _StreamSanitizer()
        self._sfx = SfxScanner()
        self._reply_parts: List[str] = []
        self._reply_tone: Optional[str] = None    # the tone fixed when the reply started
        self._finished = False

    @property
    def current_emotion_key(self) -> Optional[str]:
        if self._reply_tone is not None:
            return self._reply_tone
        return resolve_emotion(self._fields.get("tone", ""))

    @property
    def reply_text(self) -> str:
        """The reply decided so far (sanitized, 【effect】 tags kept), i.e. parse_surface's reply."""
        return "".join(self._reply_parts)

    def feed(self, chunk: str) -> Parts:
        if not chunk or self._finished:
            return []
        self._raw += chunk
        out: Parts = []
        try:
            while True:
                m = _LINE_BREAK_RE.search(self._raw, self._line_start)
                if not m:
                    break
                self._complete_line(self._line_start, m.start(), out)
                self._line_start = m.end()
            self._partial_line(out)
        except Exception:
            return out + self._fail()
        return out

    def flush(self) -> Parts:
        """End of stream: the last line counts even without a newline; with no reply field, fall back to
        the first free line."""
        if self._finished:
            return []
        out: Parts = []
        try:
            if self._line_start < len(self._raw):
                self._complete_line(self._line_start, len(self._raw), out)
                self._line_start = len(self._raw)
            if "reply" not in self._fields and self._free_line:
                self._reply_tone = self.current_emotion_key
                self._speak(sanitize_speech(self._free_line), out)
            self._emit_sfx(self._sfx.flush(), out)
        except Exception:
            return out + self._fail()
        self._finished = True
        return out

    def _fail(self) -> Parts:
        """Fuse: an internal error is logged once and the rest of the surface stays silent."""
        _log.exception(f"[surface extractor] failed at {len(self._raw)} chars; rest of this turn's reply dropped")
        self._finished = True
        return []

    def _complete_line(self, start: int, end: int, out: Parts) -> None:
        line = self._raw[start:end]
        m = _FIELD_LINE_RE.match(line)
        if m:
            key = m.group(1).lower()
            if key in self._fields:
                return
            self._fields[key] = m.group(2).strip()
            if key == "reply":
                if self._reply_fed is None:
                    self._reply_fed = start + _REPLY_HEAD_RE.match(line).end()
                    self._reply_tone = self.current_emotion_key
                self._speak(self._san.feed(self._raw[self._reply_fed:end]) + self._san.flush(), out)
                self._reply_fed = end
                self._reply_done = True
                self._emit_sfx(self._sfx.flush(), out)
        elif self._free_line is None and line.strip() and not TAG_RE.fullmatch(line.strip()):
            self._free_line = line.strip()

    def _partial_line(self, out: Parts) -> None:
        if self._reply_done or "reply" in self._fields:
            return
        if self._reply_fed is None:
            m = _REPLY_HEAD_RE.match(self._raw[self._line_start:])   # `^` takes no pos: slice and match
            if not m:
                return
            self._reply_fed = self._line_start + m.end()
            self._reply_tone = self.current_emotion_key
        text = self._raw[self._reply_fed:]
        self._reply_fed = len(self._raw)
        self._speak(self._san.feed(text), out)

    def _speak(self, text: str, out: Parts) -> None:
        if not text:
            return
        self._reply_parts.append(text)
        self._emit_sfx(self._sfx.feed(text), out)

    def _emit_sfx(self, events, out: Parts) -> None:
        key = self.current_emotion_key
        for kind, val in events:
            if kind == "text":
                out.append((key, val))
            else:  # sfx
                out.append((key, make_sfx_delta(val)))
