"""The deep half: tagged / bare / untagged speech, streamed from the raw deep output."""


from __future__ import annotations

import logging
import sys
from typing import List, Optional

from contract.emotions import DEFAULT_EMOTION, HELP_RE, _ANY_SFX_LIKE_RE, resolve_emotion
from contract.markers import THINK_MORE_TAG, THINK_RE
from contract.parsing import OPEN_QUOTES, TAGGED_BARE_RE, TAGGED_QUOTE_RE, _PUNCT_ONLY_RE, _QUOTE_CLOSE_FOR, _line_prefix_is_clear, sanitize_speech
from voice.parser import SurfaceSpeechExtractor
from voice.parser import Parts
from voice.parser import _AHEAD_PARTIAL_RE, _PENDING_OPEN_RE, _TAG_PARTIAL_RE
from voice.parser import _BlurtGate, _StreamSanitizer
from voice.sfx import SfxScanner, make_sfx_delta


_log = logging.getLogger("hearthside")      # the gateway's logger
# The longest marker: a boundary split across chunks may start this far back.
_MARKER_LOOKBACK = len(THINK_MORE_TAG) - 1


def _tail_decision(tail: str, complete: bool) -> Optional[bool]:
    """What is left on the line after an untagged quote closes: True = speech, False = not, None = still
    undecided."""
    t = _ANY_SFX_LIKE_RE.sub("", tail).lstrip()
    if complete:
        return bool(_PUNCT_ONLY_RE.match(t) or t[:1] in OPEN_QUOTES or t.startswith("["))
    if not t:
        return None
    if t[0] in OPEN_QUOTES:
        return True
    if t[0] == "[":
        return None
    if not _PUNCT_ONLY_RE.match(t.split("[[", 1)[0]):
        return False
    return None


class _Segment:
    """One entry of extract_deep's `found` list (sorted by raw offset, they are the segments)."""

    __slots__ = ("start", "kind", "tone", "closed", "body_start", "body_end", "fed", "text",
                 "done", "started", "san", "gate", "sfx", "emitted_text", "spoken")

    def __init__(self, start: int, kind: str, tone: str):
        self.start = start
        self.kind = kind                  # tagged / bare / untagged
        self.tone = tone
        self.closed = False
        self.body_start = 0
        self.body_end = 0
        self.fed = 0                      # tagged: how far into raw the sanitizer has been fed
        self.text = ""                    # bare / untagged: the whole sanitized text
        self.done = False
        self.started = False
        self.san = _StreamSanitizer()
        self.gate: Optional[_BlurtGate] = None
        self.sfx = SfxScanner()
        self.emitted_text = False
        self.spoken: List[str] = []       # the text after blurt dedupe, before the effect scanner


class DeepSpeechExtractor:
    """The deep's raw stream -> speech deltas: the streaming mirror of extract_deep's three layers (tagged
    quotes, [tag] plus unquoted text on the line, untagged quotes before the boundary), in raw order."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self._raw = ""
        self._m: List[str] = []            # the masked text (kept in step with extract_deep's mask)
        self._p1 = 0                       # layer 1's search start
        self._open: Optional[_Segment] = None
        self._open_masked = 0
        self._p2 = 0                       # layer 2: the start of the next line
        self._p3 = 0                       # layer 3's scan position
        self._p3_ls = 0                    # layer 3's current line start
        self._boundary: Optional[int] = None
        self._bscan = 0
        self._segments: List[_Segment] = []
        self._blurt: Optional[str] = None
        self._first_claimed = False
        self._last_emotion_key: Optional[str] = None
        self._finished = False

    @property
    def current_emotion_key(self) -> Optional[str]:
        return self._last_emotion_key

    @property
    def segments(self) -> List[dict]:
        """The segments emitted so far (sanitized, blurt-deduplicated, effect tags kept); at the stream's
        end this equals contract.parsing.extract_deep(raw, blurt)["segments"]."""
        out = []
        for s in sorted(self._segments, key=lambda x: x.start):
            text = "".join(s.spoken)
            if text:
                out.append({"text": text, "tone": s.tone})
        return out

    def set_blurt(self, blurt: Optional[str]) -> bool:
        """The line the surface already spoke (surface_done.reply); only effective before the first
        segment starts, and returns whether it took."""
        if self._first_claimed:
            return False
        self._blurt = (blurt or "").strip() or None
        return True

    def feed(self, chunk: str) -> Parts:
        if not chunk or self._finished:
            return []
        self._raw += chunk
        self._m.extend(chunk)
        try:
            self._advance(final=False)
            return self._emit(final=False)
        except Exception:
            return self._fail()

    def flush(self) -> Parts:
        """End of stream: an unclosed quote closes as it stands; undecided candidates are decided on the
        whole text."""
        if self._finished:
            return []
        try:
            self._advance(final=True)
            out = self._emit(final=True)
        except Exception:
            return self._fail()
        self._finished = True
        return out

    def _fail(self) -> Parts:
        """Fuse: an internal error is logged once and the rest of the deep stays silent."""
        _log.exception(f"[deep extractor] failed at {len(self._raw)} chars; rest of this turn's deep speech dropped")
        self._finished = True
        return []

    def _mask(self, a: int, b: int) -> None:
        m = self._m
        for i in range(a, b):
            if m[i] != "\n":
                m[i] = " "

    def _advance(self, final: bool) -> None:
        raw = self._raw
        n = len(raw)
        boundary = self._boundary_for(raw, n, final)
        f1 = self._tagged(raw, n, final)
        f2 = self._bare(raw, n, f1, final)
        limit = f2 if boundary is None else min(f2, boundary)
        self._untagged(f2, limit, boundary, final)
        phase3_active = self._p3 < limit
        self._frontier = n if final else (self._p3 if phase3_active else f2)

    def _boundary_for(self, raw: str, n: int, final: bool) -> Optional[int]:
        """--- thought boundary (first [[THINK]], or a [[THINK_MORE]] before it)"""
        if final:
            think_m = THINK_RE.search(raw)
            b = think_m.start() if think_m else n
            help_m = HELP_RE.search(raw)
            if help_m and help_m.start() < b and raw[help_m.end():].strip():
                b = help_m.start()
            return b
        if self._boundary is None:
            cands = [x.start() for x in (THINK_RE.search(raw, self._bscan), HELP_RE.search(raw, self._bscan)) if x]
            if cands:
                self._boundary = min(cands)
            else:
                scan = max(0, n - _MARKER_LOOKBACK)
                k = raw.rfind("[[", 0, n)
                if k != -1 and raw.rfind("]]", 0, n) < k:
                    scan = min(scan, k)
                self._bscan = scan
        return self._boundary

    def _tagged(self, raw: str, n: int, final: bool) -> int:
        """--- layer 1: tagged quotes on the raw text"""
        while True:
            m = TAGGED_QUOTE_RE.search(raw, self._p1)
            if not m:
                k = raw.rfind("[", self._p1)
                self._p1 = k if (k != -1 and not final and _PENDING_OPEN_RE.fullmatch(raw, k)) else n
                break
            g = "b1" if m.group("b1") is not None else ("b2" if m.group("b2") is not None else "b3")
            bs, be = m.span(g)
            seg = self._open if (self._open is not None and self._open.start == m.start()) else None
            if seg is None:
                seg = _Segment(m.start(), "tagged", resolve_emotion(m.group(1)))
                seg.body_start = seg.fed = bs
                self._segments.append(seg)
                self._open_masked = m.start()
            if be == n and not final:
                self._open = seg
                self._p1 = m.start()
                break
            seg.closed = True
            seg.body_end = be
            self._mask(max(self._open_masked, m.start()) if seg is self._open else m.start(), m.end())
            self._open = None
            self._p1 = m.end()

        if self._open is not None:
            seg = self._open
            k = raw.rfind("[", seg.body_start)
            j = k if (k != -1 and _AHEAD_PARTIAL_RE.fullmatch(raw, k)) else n
            while j > seg.body_start and raw[j - 1].isspace():
                j -= 1
            seg.body_end = j                               # safe end of the open body
            self._mask(max(self._open_masked, seg.start), j)
            self._open_masked = max(self._open_masked, j)
            return j
        return self._p1 if self._p1 < n else n

    def _bare(self, raw: str, n: int, f1: int, final: bool) -> int:
        """--- layer 2: `[tag]` + same-line unquoted text, complete lines only"""
        mm = self._m
        ls = n if final else raw.rfind("\n", 0, f1) + 1
        if not final and ls > self._p2:
            # TAG_RE's \s* can cross a newline (`[ tag\n]`), so a line with an unclosed `[tag…` is not finished
            k = raw.rfind("[", self._p2, ls)
            while k != -1 and mm[k] != "[":
                k = raw.rfind("[", self._p2, k)
            if k != -1 and _TAG_PARTIAL_RE.fullmatch("".join(mm[k:ls])):
                ls = raw.rfind("\n", 0, k) + 1
        if ls > self._p2:
            off = self._p2
            win = "".join(mm[off:ls])
            for bm in TAGGED_BARE_RE.finditer(win):
                body = bm.group(2)
                if THINK_RE.search(body) or not body.strip():
                    continue
                seg = _Segment(off + bm.start(), "bare", resolve_emotion(bm.group(1)))
                seg.text = sanitize_speech(body)
                seg.closed = True
                self._segments.append(seg)
                self._mask(off + bm.start(), off + bm.end())
            self._p2 = ls
        if final:
            return n
        f2 = f1
        k = raw.find("[", ls, f1)
        while k != -1:
            if mm[k] == "[":
                f2 = k
                break
            k = raw.find("[", k + 1, f1)
        return f2

    def _untagged(self, f2: int, limit: int, boundary: Optional[int], final: bool) -> None:
        """--- layer 3: untagged quotes before the boundary"""
        mm = self._m
        if self._p3 >= limit:
            return
        base = self._p3_ls
        win = "".join(mm[base:f2])
        i = self._p3 - base
        ls_rel = 0
        lim = limit - base
        while i < lim:
            ch = win[i]
            if ch == "\n":
                ls_rel = i + 1
                i += 1
                continue
            if ch in OPEN_QUOTES and _line_prefix_is_clear(win, ls_rel, i):
                closers = _QUOTE_CLOSE_FOR[ch]
                close = next((j for j in range(i + 1, len(win)) if win[j] in closers), None)
                if close is None:
                    if final:
                        i += 1
                        continue
                    break                                   # pending: close not here yet
                if boundary is not None and base + close > boundary:
                    i += 1
                    continue
                nl = win.find("\n", close + 1)
                if nl == -1:
                    decision = _tail_decision(win[close + 1:], final)
                else:
                    decision = _tail_decision(win[close + 1:nl], True)
                if decision is None:
                    break                                   # pending: tail of the line unknown
                if decision:
                    start = base + i
                    prev = max((s for s in self._segments if s.start < start),
                               key=lambda s: s.start, default=None)
                    seg = _Segment(start, "untagged", prev.tone if prev else DEFAULT_EMOTION)
                    seg.text = sanitize_speech(win[i + 1:close])
                    seg.closed = True
                    self._segments.append(seg)
                    self._mask(start, base + close + 1)
                    win = win[:i] + "".join(mm[start:base + close + 1]) + win[close + 1:]
                    i = close + 1
                    continue
            i += 1
        self._p3 = base + i
        self._p3_ls = base + ls_rel

    # emission
    def _emit(self, final: bool) -> Parts:
        out: Parts = []
        for seg in sorted((s for s in self._segments if not s.done), key=lambda s: s.start):
            if not final and seg.start >= self._frontier:
                break
            if not seg.started:
                seg.started = True
                if not self._first_claimed:
                    self._first_claimed = True
                    if self._blurt:
                        seg.gate = _BlurtGate(self._blurt)
                self._last_emotion_key = seg.tone
            if seg.kind == "tagged":
                end = seg.body_end
                if end > seg.fed:
                    self._say(seg, seg.san.feed(self._raw[seg.fed:end]), out)
                    seg.fed = end
                if not seg.closed:
                    break                                       # still streaming
                self._say(seg, seg.san.flush(), out)
            else:
                self._say(seg, seg.text, out)
            self._close_segment(seg, out)
        return out

    def _say(self, seg: _Segment, text: str, out: Parts) -> None:
        if seg.gate is not None:
            text = seg.gate.feed(text)
        if text:
            seg.spoken.append(text)
            self._emit_sfx(seg, seg.sfx.feed(text), out)

    def _close_segment(self, seg: _Segment, out: Parts) -> None:
        if seg.gate is not None:
            rest = seg.gate.flush()
            if rest:
                seg.spoken.append(rest)
                self._emit_sfx(seg, seg.sfx.feed(rest), out)
        self._emit_sfx(seg, seg.sfx.flush(), out)
        if seg.emitted_text:
            out.append((seg.tone, "\n"))          # segment-closed sentinel: the splitter keeps this segment's tone
        seg.done = True

    @staticmethod
    def _emit_sfx(seg: _Segment, events, out: Parts) -> None:
        for kind, val in events:
            if kind == "text":
                out.append((seg.tone, val))
                seg.emitted_text = True
            else:  # sfx: the tag is cut from the speech and becomes an isolated effect sentinel
                out.append((seg.tone, make_sfx_delta(val)))


# `python -m voice.parser_deep`: a few worked examples of both extractors.
def demo_surface(label: str, chunks: List[str]):
    print(f"\n=== surface: {label} ===")
    sf = SurfaceSpeechExtractor()
    for i, c in enumerate(chunks):
        parts = sf.feed(c)
        print(f"  feed[{i}]({c!r}) -> {parts}")
    print(f"  flush()          -> {sf.flush()}")
    print(f"  current_emotion_key = {sf.current_emotion_key!r}  reply_text = {sf.reply_text!r}")


def demo_deep(label: str, chunks: List[str], blurt: Optional[str] = None):
    print(f"\n=== deep: {label} ===")
    de = DeepSpeechExtractor()
    if blurt:
        de.set_blurt(blurt)
    for i, c in enumerate(chunks):
        print(f"  feed[{i}]({c!r}) -> {de.feed(c)}")
    print(f"  flush()          -> {de.flush()}")
    print(f"  segments = {de.segments}")


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):   # a stdout that cannot be reconfigured
        pass
    demo_surface("standard casual_happy", ["status: ok\ntone: casual_happy\n", "mode: say\n", "reply: Hi there, ",
                                           "nice weather today.", "\n"])
    demo_surface("think-mode filler is spoken", ["status: ok\ntone: casual_neutral\nmode: think\nreply: Let me think…"])
    demo_surface("not-for-me, empty reply", ["status: not-for-me\ntone: casual_neutral\nmode: say\nreply:", "\n"])
    demo_surface("no fields: first free line", ["Yeah, I can ", "hear you."])
    demo_surface("effects and placeholder in the reply", ["tone: casual_happy\nmode: say\n",
                                                         "reply: Haha, too funny.[[SFX:La",
                                                         "ugh]]No[[SFX:Name]]give me a sec."])
    demo_deep("several tones + effects", ['[casual_happy]"Haha, too funny.[[SFX:Laugh]]No', 'give me a sec."'
                                          '[casual_shy]"I-I was not paying attention."\n',
                                          "[[THINK]] He is teasing me again. [[THINK_MORE]]"])
    demo_deep("untagged quote: held until it closes", ['[[SAY]] "Sure, I can', ' hear you."\n',
                                                       '[[THINK]] "Unlike some loner." Right.'])
    demo_deep("blurt dedupe", ['[casual_neutral]"Booking every', ' minute, huh… That sounds exhausting."\n[[THINK]] Mm.'],
              blurt="Booking every minute, huh…")


if __name__ == "__main__":
    main()
