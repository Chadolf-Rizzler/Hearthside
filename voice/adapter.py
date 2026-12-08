"""V2 (69 `<register>_<emotion>` keys) → V1 (67 flat ids) emotion remap at the TTS seam, used by voice/tts.py;
the vocabularies and the default map live here only (the UI reads them over /api/voice_map)."""


from __future__ import annotations

import re
from typing import Dict, Optional, Tuple, Iterable

from contract import emotions
from hearthside import config as app_config
from hearthside import paths


# V2: the 69 register_emotion keys (single source of truth: contract)
V2_GROUPED = {reg: list(emotions.EMOTION_SETS[reg]) for reg in emotions.REGISTERS}
V2_KEYS = [f"{reg}_{emo}" for reg in emotions.REGISTERS for emo in emotions.EMOTION_SETS[reg]]
V2_KEY_SET = set(V2_KEYS)

# V1: the 67 flat emotion-reference ids of the old voices
V1_IDS = [
    "neutral1",
    "happy1", "happy2", "happy3",
    "sad1", "sad2", "sad3",
    "angry1", "angry2", "angry3", "angry4",
    "fear1", "fear2", "fear3", "fear4",
    "surprise1", "surprise2",
    "awe1",
    "shy1", "shy2", "shy3",
    "embarrassed1",
    "lonely1",
    "jealous1", "jealous2", "jealous3",
    "tsun1", "tsun2", "tsun3",
    "awkwardness1",
    "caring1", "caring2", "caring3",
    "protective1",
    "relieved1", "relieved2",
    "worried1", "worried2",
    "anxiety1",
    "annoyed1", "annoyed2", "annoyed3", "annoyed4",
    "frustrated1",
    "disappointed1",
    "sarcastic1",
    "playful1", "playful2", "playful3",
    "proud1",
    "pout1",
    "cold1", "cold2", "cold3",
    "sexual_desire1", "sexual_desire2", "sexual_desire3",
    "whisper1", "whisper2", "whisper3",
    "tired1", "tired2",
    "sleepy1",
    "breathy1",
    "monotone1",
    "firm1",
    "mumbling1",
]
V1_ID_SET = set(V1_IDS)

# A V1 speaker id kept by name; any non-empty character_id is accepted (the gateway is the final validator).
V1_VOICES = ["MekaHime_Amika"]
DEFAULT_VOICE = ""      # resolved to the first voice pack in data/voice/ by pick_voice
# Shipping policy: only V1 voices are distributed, so the adapter defaults to ON.
DEFAULT_ENABLED = True

# Default 69 → 67 map: keep the feeling; delivery-flavored V1 ids only on a register's own neutral
# cells. Operator-editable starting point.
DEFAULT_MAP: Dict[str, str] = {
    # polite — measured, mid-low intensity
    "polite_neutral": "neutral1", "polite_smile": "happy1", "polite_happy": "happy1",
    "polite_caring": "caring1", "polite_sad": "sad1", "polite_worried": "worried1",
    "polite_cold": "cold1", "polite_angry": "annoyed1", "polite_embarrassed": "embarrassed1",
    "polite_surprise": "surprise1", "polite_fear": "fear1",
    # casual — default mid variants
    "casual_neutral": "neutral1", "casual_smile": "happy1", "casual_happy": "happy2",
    "casual_very_happy": "happy3", "casual_laughing": "playful3", "casual_playful": "playful2",
    "casual_caring": "caring2", "casual_relieved": "relieved1", "casual_shy": "shy2",
    "casual_sad": "sad2", "casual_worried": "worried1", "casual_frustrated": "frustrated1",
    "casual_angry": "angry2", "casual_jealous": "jealous2", "casual_embarrassed": "embarrassed1",
    "casual_surprise": "surprise1", "casual_fear": "fear2", "casual_tired": "tired1",
    "casual_mumbling": "mumbling1",
    # serious — firmer/intenser
    "serious_neutral": "firm1", "serious_protective": "protective1", "serious_cold": "cold3",
    "serious_worried": "worried2", "serious_anxious": "anxiety1", "serious_disappointed": "disappointed1",
    "serious_sad": "sad2", "serious_angry": "angry3", "serious_very_angry": "angry4",
    "serious_fear": "fear3", "serious_surprise": "surprise2",
    # intimate — warm/soft mid
    "intimate_neutral": "neutral1", "intimate_smile": "happy1", "intimate_happy": "happy2",
    "intimate_very_happy": "happy3", "intimate_caring": "caring3", "intimate_very_caring": "caring3",
    "intimate_playful": "playful1", "intimate_shy": "shy2", "intimate_very_shy": "shy3",
    "intimate_relieved": "relieved2", "intimate_sad": "sad2", "intimate_very_sad": "sad3",
    "intimate_tearful": "sad3", "intimate_worried": "worried1", "intimate_jealous": "jealous1",
    "intimate_tired": "tired2", "intimate_sleepy": "sleepy1", "intimate_mumbling": "mumbling1",
    # whisper — keep the feeling; breathy whisper ids only on neutral/smile
    "whisper_neutral": "whisper1", "whisper_smile": "whisper2", "whisper_happy": "happy1",
    "whisper_caring": "caring1", "whisper_relieved": "relieved2", "whisper_shy": "shy1",
    "whisper_sad": "sad1", "whisper_tearful": "sad1", "whisper_worried": "worried1",
    "whisper_sleepy": "sleepy1",
}

SECTION = "voice_map"       # in config/settings.json, {"enabled", "voice", "map"}

# pure helpers (shared by the TTS client and the /api/voice_map endpoints)


def pick_voice(voice: Optional[str]) -> str:
    """Coerce the configured speaker to a usable V1 character_id: the configured one, else the first voice
    pack in data/voice/ ("" when there is none, and the voice server then speaks with the first it has)."""
    voice = (voice or "").strip()
    return voice or DEFAULT_VOICE or app_config.first_voice_id()


def merge_map(partial: Optional[Dict[str, str]]) -> Dict[str, str]:
    """Full 69-key map = defaults overlaid with the operator's picks, each cell
    validated against BOTH vocabularies — a stale or hand-edited file stays safe."""
    full = dict(DEFAULT_MAP)
    for k, v in (partial or {}).items():
        if k in V2_KEY_SET and v in V1_ID_SET:
            full[k] = v
    return full


_LEAD_TAG = re.compile(r"^\s*【([^】]+)】(.*)$", re.S)


def remap_leading_tag(text: str, full_map: Dict[str, str]) -> str:
    """Rewrite the leading 【V2key】 into 【V1id】; no tag prepends 【neutral1】 and an already-V1 id passes
    through. Only the first tag is touched: SFX cues never reach the TTS text."""
    if not text:
        return text
    m = _LEAD_TAG.match(text)
    if not m:
        return "【neutral1】" + text
    key = (m.group(1) or "").strip()
    if key in V1_ID_SET:
        v1 = key
    else:
        v1 = full_map.get(key) or DEFAULT_MAP.get(key) or "neutral1"
    return f"【{v1}】{m.group(2)}"


# config IO: mtime-gated hot reload with last-good retention

_cache = {"sig": None, "state": (DEFAULT_ENABLED, pick_voice(None), dict(DEFAULT_MAP))}


def live_state() -> Tuple[bool, str, Dict[str, str]]:
    """(enabled, voice, full_map) from settings.json's "voice_map" section. Reloads only when the file changes;
    any read/parse failure keeps the last good value."""
    sig = app_config.settings_mtime(paths.ROOT)
    if sig == _cache["sig"]:
        return _cache["state"]
    try:
        raw = app_config.read_section(SECTION, paths.ROOT)
        if raw is None:                        # no section: the defaults
            _cache["sig"] = sig
            _cache["state"] = (DEFAULT_ENABLED, pick_voice(None), dict(DEFAULT_MAP))
            return _cache["state"]
        enabled = bool(raw.get("enabled"))
        voice = pick_voice(raw.get("voice"))
        full = merge_map(raw.get("map"))
        _cache["sig"] = sig
        _cache["state"] = (enabled, voice, full)
    except Exception:
        pass  # keep last good state; a broken file must never break speech
    return _cache["state"]











# The last fixes to a sentence before it goes to her voice server: what she *says*, not what she
# writes — acronyms her voice should spell (the word map can still rewrite any of them).
ACRONYMS = frozenset({"TTS", "GPU", "AI", "OK", "PC", "USB", "API", "LLM", "VRAM", "NVIDIA", "RTX", "HDMI", "URL", "ID"})

_APOS = "'’"
# a run of capitals, possibly with an apostrophe inside ("DON'T"), not touching another letter or digit
_CAPS = re.compile(rf"(?<![A-Za-z0-9{_APOS}])[A-Z]+(?:[{_APOS}][A-Z]+)*(?![A-Za-z0-9{_APOS}])")
_RANGE_DASH = re.compile(r"(?<=\d)\s*–\s*(?=\d)")             # 5–10: a range, not a pause
_DASH = re.compile(r"[ \t]*[—–]+[ \t]*")                # — and – (also —— in Chinese text)
_ELLIPSIS = re.compile(r"[ \t]*(?:…+|\.{3,})")                # … …… ... ....
_CJK = re.compile(r"[぀-ヿ㐀-鿿豈-﫿ｦ-ﾟ]")
_RANGE_MARK = "\u0000"


def _cjk_before(text: str, index: int) -> bool:
    """Is the last visible character before index Chinese or Japanese?"""
    before = text[:index].rstrip()
    return bool(before) and bool(_CJK.match(before[-1]))


def lower_shouting(text: str, keep: Iterable[str] = ()) -> str:
    """Lower-case every word of three or more capital letters that is not an acronym to keep."""
    keep_set = ACRONYMS | {str(k).strip().upper() for k in keep if str(k).strip()}

    def fix(match: re.Match) -> str:
        word = match.group(0)
        letters = re.sub(f"[{_APOS}]", "", word)
        if len(letters) < 3 or letters in keep_set:
            return word
        return word.lower()

    return _CAPS.sub(fix, text)


def calm_punctuation(text: str) -> str:
    """Dashes become commas and ellipses full stops (full-width after Chinese or Japanese text)."""
    if not text:
        return text
    text = _RANGE_DASH.sub(_RANGE_MARK, text)

    def comma(match: re.Match) -> str:
        if _cjk_before(match.string, match.start()):
            return "，"
        rest = match.string[match.end():]
        return "," if not rest or rest[0] in ",.!?;:，。！？" else ", "

    def stop(match: re.Match) -> str:
        if _cjk_before(match.string, match.start()):
            return "。"
        rest = match.string[match.end():]
        return "." if not rest or not rest[0].isalnum() else ". "

    text = _DASH.sub(comma, text)
    text = _ELLIPSIS.sub(stop, text)
    text = text.replace(_RANGE_MARK, "–")
    # nothing to say before a leading comma or full stop, nor after a trailing comma; no doubled marks
    # ("well..., " -> "well.", "really?..." -> "really?")
    text = re.sub(r"^[\s,.，。]+", "", text)
    text = re.sub(r"[\s,，]+$", "", text)
    text = re.sub(r"([,.，。])\s*[,，]+", r"\1", text)
    text = re.sub(r"[,，]\s*([.!?。！？])", r"\1", text)
    text = re.sub(r"([!?！？])[.。]+", r"\1", text)
    return text


def voice_text(text: str, keep: Iterable[str] = ()) -> str:
    """The sentence as her voice should read it: calm punctuation, then no shouting."""
    if not text:
        return text
    return lower_shouting(calm_punctuation(text), keep)









