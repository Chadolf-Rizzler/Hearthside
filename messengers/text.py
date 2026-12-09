"""Her reply, as chat text: the contract's speech only, and never a message over the service's limit.

The parser is the one the brain uses (contract.parsing), never a second one: `[casual_happy]"…"` loses its
emotion tag, `[[SFX:Laugh]]` is dropped (nothing plays here), and the deep's repeat of the surface's blurt is
deduped exactly as the memory writer does it.
"""


from __future__ import annotations

import re

from contract.emotions import strip_sfx
from contract.parsing import dedupe_blurt, extract_deep, sanitize_speech

MAX_MESSAGE = 4096          # Telegram's hard limit per message
_SENTENCE_END = re.compile(r"[.!?。！？…][\"'”’）)]?\s+")


def clean(value) -> str:
    """One piece of contract text as a person reads it."""
    return " ".join(sanitize_speech(strip_sfx(str(value or ""))).split())


def reply_text(surface_reply="", deep_speech="", deep_raw="") -> str:
    """The whole reply: her surface line, then the deep's speech without the opener it repeated."""
    surface = clean(surface_reply)
    if deep_speech:
        deep = clean(deep_speech)
    elif str(deep_raw or "").strip():
        deep = clean(extract_deep(str(deep_raw))["speech"])
    else:
        deep = ""
    if deep and surface:
        deep = clean(dedupe_blurt(deep, surface))
    return " ".join(part for part in (surface, deep) if part).strip()


def split_message(text, limit=MAX_MESSAGE):
    """`text` as messages of at most `limit`: paragraphs, then lines, then sentences, then words."""
    text = str(text or "").strip()
    if not text:
        return []
    limit = max(1, int(limit))
    chunks = []
    while len(text) > limit:
        window = text[:limit]
        cut = window.rfind("\n\n")
        if cut < limit // 2:
            cut = max(cut, window.rfind("\n"))
        if cut < limit // 2:
            ends = [match.end() for match in _SENTENCE_END.finditer(window)]
            cut = max(cut, ends[-1] if ends else -1)
        if cut <= 0 or cut < limit // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit                     # one very long word: a hard cut is the only honest one
        chunk, text = text[:cut].strip(), text[cut:].strip()
        if chunk:
            chunks.append(chunk)
    if text:
        chunks.append(text)
    return chunks
