"""The model-facing protocol markers (English): one place for every marker the model writes and the
code reads. Double brackets because `[tag]` is already the emotion tag; `[[...]]` never appears in speech."""


from __future__ import annotations

import re


# ── Spoken / thought labels.
SAY_TAG = "[[SAY]]"
SAY_CONTINUE_TAG = "[[SAY_CONTINUE]]"
THINK_TAG = "[[THINK]]"

SAY_MARKER = SAY_TAG                 # {say_marker}: the deep runs alone
SAY_MARKER_BLURT = SAY_CONTINUE_TAG  # {say_marker}: the surface already spoke

SAY_RE = re.compile(r"\[\[\s*(?:SAY_CONTINUE|SAY)\s*\]\]\s*[:：]?", re.IGNORECASE)
THINK_RE = re.compile(r"\[\[\s*THINK\s*\]\]\s*[:：]?", re.IGNORECASE)

# A non-effect marker (`[[THINK]]`, `[[SAY]]`, …), for stripping one that leaked into the speech text
# instead of letting TAG_RE split it into stray brackets. Sound-effect tags are left to the SFX scanner.
ANY_MARKER_RE = re.compile(
    r"\[\[\s*(?:SAY_CONTINUE|SAY|THINK_MORE|THINK|CONTINUE)\s*\]\]", re.IGNORECASE)

# ── Control markers (she asks for help). [[CONTINUE]] has no feature behind it any more: the patterns below
# still strip it when the model writes it, but nothing acts on it.
THINK_MORE_TAG = "[[THINK_MORE]]"

CONTROL_RE = re.compile(r"\[\[\s*(?:THINK_MORE|CONTINUE)\s*\]\]", re.IGNORECASE)
HELP_RE = re.compile(r"\[\[\s*THINK_MORE\s*\]\]", re.IGNORECASE)
CONTINUE_RE = re.compile(r"\[\[\s*CONTINUE\s*\]\]", re.IGNORECASE)
# The names inside a control marker, for strip_sfx (which keeps control markers while dropping tags).
_CONTROL_INNER_RE = re.compile(r"(?:THINK_MORE|CONTINUE)", re.IGNORECASE)

# A tail that could still become a control marker: [[ + an unfinished token.
# A complete marker does not fullmatch it (no `]` is consumed), so it is released at once.
CONTROL_PARTIAL_RE = re.compile(r"\[\[[A-Z_]*:?[^\]\n]{0,24}", re.IGNORECASE)

# ── Sound effects.
SFX_OPEN = "[[SFX:"
SFX_CLOSE = "]]"
SFX_TAG_RE = re.compile(r"\[\[\s*SFX\s*:\s*([A-Za-z][A-Za-z_ \-]*)\s*\]\]")
ANY_SFX_LIKE_RE = re.compile(r"\[\[\s*SFX\s*:\s*([^\]\n]{1,24}?)\s*\]\]")
_ANY_SFX_LIKE_RE = ANY_SFX_LIKE_RE      # alias still imported by the parser and sfx


# ── The language label at the very start of a stream: `(English)`.
LANG_LABEL_WORDS = ("Chinese", "Japanese", "English")
LANG_TAG_RE = re.compile(
    r"^\s*[（(]\s*(?:" + "|".join(LANG_LABEL_WORDS) + r")\s*[）)]\s*", re.IGNORECASE)


# ── The reflection tier's output format.
ANALYSIS = "ANALYSIS"
GUIDANCE_MODE = "GUIDANCE_MODE"
GUIDANCE = "GUIDANCE"
ANALYSIS_TAG = "[" + ANALYSIS + "]"
GUIDANCE_MODE_TAG = "[" + GUIDANCE_MODE + "]"
GUIDANCE_TAG = "[" + GUIDANCE + "]"
_SECTION_NAMES = {ANALYSIS: ANALYSIS, GUIDANCE_MODE: GUIDANCE_MODE, GUIDANCE: GUIDANCE}

CHANNEL_HINT = "hint"
CHANNEL_PLAN = "plan"
CHANNEL_SPEAK = "speak"
CHANNELS = (CHANNEL_HINT, CHANNEL_PLAN, CHANNEL_SPEAK)
_CHANNEL_TAGS = {CHANNEL_HINT: "HINT", CHANNEL_PLAN: "PLAN", CHANNEL_SPEAK: "SPEAK"}
_CHANNEL_WORDS = {"HINT": CHANNEL_HINT, "PLAN": CHANNEL_PLAN, "SPEAK": CHANNEL_SPEAK}

_SECTION_RE = re.compile(r"\[\s*(ANALYSIS|GUIDANCE_MODE|GUIDANCE)\s*\]", re.IGNORECASE)
_CHANNEL_SQUARE_RE = re.compile(r"\[\s*(HINT|PLAN|SPEAK)\s*\]", re.IGNORECASE)
CHANNEL_DECL_RE = re.compile(r"Channel\s*:\s*(.+)", re.IGNORECASE)
# A boundary after a channel tag or a section header (a tag left open runs to the next one).
SECTION_OR_CHANNEL_RE = re.compile(r"\[(?:ANALYSIS|GUIDANCE_MODE|GUIDANCE)\]|</?(?:HINT|PLAN|SPEAK)>",
                                   re.IGNORECASE)
# Post-normalisation tests: every tag is canonical English by then.
SECTION_ANALYSIS_RE = re.compile(r"\[ANALYSIS\]")
CHANNELS_DECLARED_RE = re.compile(r"<HINT>|<PLAN>|<SPEAK>")
CLOSING_CHANNEL_RE = re.compile(r"</(?:HINT|PLAN|SPEAK)>")


def section_name(word: str) -> str:
    """A section word -> its canonical English name."""
    return _SECTION_NAMES.get(word.upper(), word.upper())


def channel_key(word: str) -> str:
    """A channel word -> its internal key (hint / plan / speak); "" when unknown."""
    return _CHANNEL_WORDS.get(word.upper(), "")


def channel_tag(key: str) -> str:
    """An internal channel key -> the tag the model writes (HINT / PLAN / SPEAK)."""
    return _CHANNEL_TAGS.get(key, key.upper())


def channel_keys(text: str) -> list:
    """The channels named in `text`, in order, as internal keys (deduplicated)."""
    out = []
    for m in re.finditer(r"HINT|PLAN|SPEAK", text or "", re.IGNORECASE):
        key = channel_key(m.group(0))
        if key and key not in out:
            out.append(key)
    return out


def normalize_sections(text: str) -> str:
    """Square-bracket section names become the canonical `[NAME]`."""
    return _SECTION_RE.sub(lambda m: "[" + section_name(m.group(1)) + "]", text or "")


def normalize_channel_tags(text: str) -> str:
    """Square-bracket channel tags become `<HINT>` / `<PLAN>` / `<SPEAK>`."""
    return _CHANNEL_SQUARE_RE.sub(
        lambda m: "<" + channel_tag(channel_key(m.group(1))) + ">", text or "")


def normalize_thinking(text: str) -> str:
    """The reflection tier's whole output in canonical spelling, before it is parsed."""
    return normalize_channel_tags(normalize_sections(text))
