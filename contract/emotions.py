"""The emotion-tag vocabulary: 69 real voice keys, aliases, register resolution."""


from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from contract import markers as _markers
from hearthside.config import LANGUAGE_NAMES


REGISTERS = ("polite", "casual", "serious", "intimate", "whisper")

# The real keys of the shipped V2 voice, and the one table the rest reads: the templates' vocab
# lines and voice/sfx.py's registers are checked against it (tests/test_po_contract.py).
EMOTION_SETS: Dict[str, Tuple[str, ...]] = {
    "polite": ("neutral", "smile", "happy", "caring", "sad", "worried",
               "cold", "angry", "embarrassed", "surprise", "fear"),
    "casual": ("neutral", "smile", "happy", "very_happy", "playful", "laughing",
               "relieved", "shy", "embarrassed", "mumbling", "jealous", "caring",
               "surprise", "angry", "frustrated", "sad", "tired", "fear", "worried"),
    "serious": ("neutral", "cold", "disappointed", "surprise", "angry", "very_angry",
                "protective", "worried", "anxious", "sad", "fear"),
    "intimate": ("neutral", "happy", "very_happy", "smile", "playful", "shy",
                 "very_shy", "caring", "very_caring", "jealous", "mumbling",
                 "relieved", "tearful", "sad", "very_sad", "sleepy", "tired", "worried"),
    "whisper": ("neutral", "happy", "smile", "caring", "relieved", "shy",
                "sad", "worried", "tearful", "sleepy"),
}
VALID_EMOTIONS = frozenset(f"{r}_{e}" for r, es in EMOTION_SETS.items() for e in es)
DEFAULT_EMOTION = "casual_neutral"       # missing or unusable tag
_DEFAULT_REGISTER = "casual"

EMOTION_ALIASES = {
    "curious": "smile", "friendly": "smile", "warm": "caring", "gentle": "caring",
    "soft": "caring", "tender": "caring", "excited": "very_happy", "amused": "laughing",
    "teasing": "playful", "mischievous": "playful", "proud": "smile", "grateful": "smile",
    "thankful": "smile", "calm": "relieved", "annoyed": "frustrated", "irritated": "frustrated",
    "pout": "frustrated", "sulky": "frustrated", "grumpy": "frustrated", "nervous": "anxious",
    "scared": "fear", "afraid": "fear", "confused": "surprise", "shocked": "surprise",
    "surprised": "surprise", "delighted": "very_happy", "furious": "angry", "mad": "angry",
    "flustered": "embarrassed", "thoughtful": "neutral", "serious": "neutral", "lonely": "sad",
    "hurt": "sad", "upset": "sad", "bored": "tired", "sleepy": "sleepy", "sigh": "tired",
    "giggle": "laughing", "giggling": "laughing", "laugh": "laughing", "smiling": "smile",
    "crying": "tearful", "cry": "tearful", "anger": "angry", "fearful": "fear",
    "embarrased": "embarrassed", "embarassed": "embarrassed", "suprise": "surprise",
    "surprize": "surprise", "worry": "worried", "happiness": "happy", "joy": "happy",
    "joyful": "happy", "sadness": "sad", "relief": "relieved", "tease": "playful",
    "shyness": "shy", "jealousy": "jealous", "mumble": "mumbling", "protect": "protective",
    "disappoint": "disappointed", "disapointed": "disappointed", "anxiety": "anxious",
}
REGISTER_ALIASES = {
    "formal": "polite", "public": "polite", "friendly": "casual", "normal": "casual",
    "relaxed": "casual", "stern": "serious", "firm": "serious", "close": "intimate",
    "soft": "intimate", "private": "intimate", "quiet": "whisper", "whispering": "whisper",
    "whispered": "whisper", "hushed": "whisper",
}
REGISTER_FALLBACK = {
    "polite": {"anxious": "worried", "disappointed": "sad", "protective": "caring",
               "laughing": "happy", "frustrated": "cold", "shy": "embarrassed",
               "relieved": "smile", "playful": "smile", "mumbling": "embarrassed",
               "jealous": "cold", "tearful": "sad", "tired": "neutral", "sleepy": "neutral"},
    "casual": {"anxious": "worried", "disappointed": "sad", "cold": "frustrated",
               "protective": "caring", "tearful": "sad", "sleepy": "tired"},
    "serious": {"caring": "protective", "frustrated": "cold", "jealous": "cold",
                "tearful": "sad", "embarrassed": "neutral", "tired": "neutral"},
    "intimate": {"anxious": "worried", "fear": "worried", "angry": "mumbling",
                 "disappointed": "sad", "cold": "sad", "protective": "caring",
                 "embarrassed": "shy", "laughing": "happy", "frustrated": "mumbling"},
    "whisper": {"anxious": "worried", "fear": "worried", "angry": "worried",
                "disappointed": "sad", "cold": "sad", "protective": "caring",
                "embarrassed": "shy", "laughing": "smile", "frustrated": "worried",
                "playful": "smile", "mumbling": "shy", "jealous": "worried",
                "tired": "sleepy", "very_happy": "happy"},
}


def normalize_tag(raw: Optional[str]) -> str:
    """Loose spelling -> canonical `register_emotion` shape (not yet validated)."""
    t = (raw or "").strip().lower().strip("[] \t")
    t = t.replace("-", "_").replace(" ", "_").replace("/", "_").replace(".", "_")
    t = t.split(",")[0].split("，")[0]
    t = re.sub(r"_?\d+(?:_\d+)?$", "", t)       # intensity numbers: shy 0.4 -> shy
    t = re.sub(r"_+", "_", t).strip("_")
    return t


def _canon_emotion(emotion: str) -> str:
    if emotion in EMOTION_ALIASES:
        return EMOTION_ALIASES[emotion]
    if emotion.startswith("very_"):
        base = emotion[len("very_"):]
        if base in EMOTION_ALIASES:
            return "very_" + EMOTION_ALIASES[base]
    return emotion


def _split_register(tag: str) -> Tuple[Optional[str], str]:
    for register in REGISTERS:
        if tag.startswith(register + "_"):
            return register, tag[len(register) + 1:]
        if tag == register:
            return register, "neutral"
    head, _, rest = tag.partition("_")
    if head in REGISTER_ALIASES and rest:
        return REGISTER_ALIASES[head], rest
    return None, tag


def resolve_emotion(tag: Optional[str], default: str = DEFAULT_EMOTION) -> str:
    """Any tag text -> a real key. Empty/unusable -> `default` (casual_neutral)."""
    t = normalize_tag(tag)
    if not t:
        return default
    register, emotion = _split_register(t)
    if register is None:
        register, emotion = _DEFAULT_REGISTER, t
    avail = EMOTION_SETS[register]
    emotion = _canon_emotion(emotion)
    if emotion in avail:
        return f"{register}_{emotion}"
    if emotion.startswith("very_"):
        base = emotion[len("very_"):]
        if base in avail:
            return f"{register}_{base}"
        emotion = base
    sub = REGISTER_FALLBACK.get(register, {}).get(emotion)
    if sub and sub in avail:
        return f"{register}_{sub}"
    return f"{register}_neutral"


def emotion_vocab_lines() -> List[str]:
    """Canonical machine-readable vocabulary lines for the templates
    (`register: e1 e2 ...`). check_template() parses these back."""
    return [f"{r}: {' '.join(EMOTION_SETS[r])}" for r in REGISTERS]


# ── The sound-effect vocabulary (9 names) and sound-effect tag handling.
# The tag markers live in contract.markers; they are re-exported here for existing importers.
SFX_NAMES = ("Laugh", "Can_t_help_laughing", "Soft_hmph", "Sigh", "Deep_breath",
             "Yawn", "Sniff", "Light_cough", "Throat_clear")
_SFX_LOWER = {n.lower(): n for n in SFX_NAMES}
SFX_ALIAS = {"laughs": "Laugh", "laughing": "Laugh", "chuckle": "Laugh", "giggle": "Laugh",
             "cant_help_laughing": "Can_t_help_laughing", "can_t_help_laugh": "Can_t_help_laughing",
             "hmph": "Soft_hmph", "soft_humph": "Soft_hmph", "sighs": "Sigh", "sigh_": "Sigh",
             "breath": "Deep_breath", "deep_breathe": "Deep_breath", "yawns": "Yawn",
             "sniffle": "Sniff", "sniffs": "Sniff", "cough": "Light_cough", "coughs": "Light_cough",
             "clear_throat": "Throat_clear", "throat_clearing": "Throat_clear", "ahem": "Throat_clear"}
# A placeholder copied from the rule text must never be spoken: the tag is `[[SFX:Name]]`.
SFX_PLACEHOLDERS = frozenset({"name", "sound_name", "sound_effect", "sfx", "sfx_name", "sfxname",
                              "register_emotion", "tag", "emotion"})
SFX_TAG_RE = _markers.SFX_TAG_RE
CONTROL_RE = _markers.CONTROL_RE
HELP_RE = _markers.HELP_RE


def canonical_sfx(name: Optional[str]) -> Optional[str]:
    """Closed vocabulary: the 9 names (case-insensitive, a few aliases). Placeholders
    the model copied from the rule text (`[[SFX:Name]]`) -> None."""
    n = (name or "").strip().lower().replace(" ", "_").replace("-", "_")
    if not n or n in SFX_PLACEHOLDERS:
        return None
    if n in _SFX_LOWER:
        return _SFX_LOWER[n]
    return SFX_ALIAS.get(n)


def strip_sfx(text: str) -> str:
    """Remove every sound-effect or placeholder tag (not the control markers, which are stripped
    by strip_controls)."""
    out = _markers.ANY_SFX_LIKE_RE.sub(
        lambda m: m.group(0) if _markers._CONTROL_INNER_RE.fullmatch(m.group(1).strip()) else " ", text)
    return re.sub(r"[ \t]{2,}", " ", out)


def strip_controls(text: str) -> str:
    return CONTROL_RE.sub("", text)


# ── Per-turn reply language: the language of his message, or the configured one.
_HAN = re.compile(r"[一-鿿㐀-䶿]")
_KANA = re.compile(r"[぀-ヿㇰ-ㇿ]")
_HANGUL = re.compile(r"[가-힣ᄀ-ᇿ㄰-㆏]")
_LATIN = re.compile(r"[A-Za-z]")
_LATIN_WORD = re.compile(r"[a-zà-ÿ’']+")
# The one registry is the dictionaries' "_meta" blocks (web/static/i18n/<code>.json, read by config.py).
LANG_NAMES = dict(LANGUAGE_NAMES)
LANG_TO_TTS = dict(LANGUAGE_NAMES)

# Two function words in one language name it (the same idea as knowledge/retrieve.py's gate). A short message
# with no such word is "unknown" and keeps the configured language: never guess from one word.
_FR_WORDS = frozenset("le la les un une des du de et mais est sont ete etre je tu il elle nous vous ils elles ce "
                      "cet cette ces que qui quoi comment pourquoi quand ou pas ne plus sur dans pour avec mon ma "
                      "mes ton ta tes son sa ses au aux se leur leurs y en ca va bonjour salut merci oui non "
                      "tres bien suis es".split())
_EN_WORDS = frozenset("the a an and or but is are was were be been you your i he she it we they this that what "
                      "which how why when where do does did not for with from my me of to in on at have has had".split())
_FR_CHARS = re.compile(r"[àâçéèêëîïôûùüÿœæ]")


def _plain_word(word: str) -> str:
    """A word without its accents, so "ça" is compared as "ca"."""
    return "".join(char for char in unicodedata.normalize("NFD", word) if not unicodedata.combining(char))


# "réponds en japonais" / "answer in Korean" / "日本語で答えて": a request to switch, not a mention.
_LANG_MENTIONS = (("ja", r"japanese|japonais|日本語|일본어"),
                  ("ko", r"korean|cor[ée]en|한국어|한국말"),
                  ("fr", r"french|fran[cç]ais|francais"),
                  ("en", r"english|anglais|英語|영어"))
_REQUEST_WORDS = (r"(?:r[ée]ponds|r[ée]pondez|r[ée]pondre|parle[- ]moi|parle|parlez|dis[- ]moi|dites[- ]moi|"
                  r"answer|reply|respond|speak|write|talk|say it|switch|reviens|revenir|passe|passer|"
                  r"答えて|話して|返事して|답해|대답해|말해)")
_REQUEST_PREFIX = r"(?:(?:can you|could you|would you|please|peux[- ]tu|pourrais[- ]tu|s'?il te pla[iî]t)\s*)?"
_NEGATED = re.compile(r"\bne\b.{0,24}\b(?:pas|plus|jamais)\b|don'?t\s+(?:speak|answer|reply)|do not\s+(?:speak|answer)")


def lang_counts(text: str) -> Tuple[int, int, int]:
    t = text or ""
    return len(_HAN.findall(t)), len(_KANA.findall(t)), len(_LATIN.findall(t))


def detect_lang(text: str) -> str:
    """'ja', 'ko', 'fr', 'en', or '' when the message does not say (then the setting decides)."""
    t = str(text or "")
    if _HANGUL.search(t):
        return "ko"
    if _KANA.search(t):
        return "ja"
    if _HAN.search(t):
        return "ja"          # the one Han-using language Hearthside speaks
    words = [_plain_word(word.strip("'’")) for word in _LATIN_WORD.findall(t.casefold())]
    french = sum(1 for word in words if word in _FR_WORDS)
    english = sum(1 for word in words if word in _EN_WORDS)
    if _FR_CHARS.search(t) and french:
        return "fr"
    if french >= 2 and french > english:
        return "fr"
    if english >= 2 and english > french:
        return "en"
    return ""


def explicit_lang_request(text: str) -> str:
    """The language he explicitly asks her to answer in this turn ('', 'fr', 'ja', ...)."""
    t = str(text or "").strip().casefold()
    if not t or _NEGATED.search(t):
        return ""
    for code, mention in _LANG_MENTIONS:
        if re.search(rf"(?:^|[.!?;,])\s*{_REQUEST_PREFIX}{_REQUEST_WORDS}.{{0,40}}?(?:{mention})", t):
            return code
        if re.search(rf"(?:{mention}).{{0,16}}?{_REQUEST_WORDS}", t):
            return code
    return ""


def resolve_reply_lang(message: Optional[str], forced: Optional[str] = None, mode: str = "follow",
                       override: Optional[str] = None) -> Tuple[str, str]:
    """(lang, reason). An explicit request wins and is remembered (`override`); otherwise, in "follow" mode, the
    language of his message decides; with nothing to judge, or in "fixed" mode, the configured language does.
    Reasons: "explicit" (his request, or one still standing), "detected", "setting"."""
    explicit = explicit_lang_request(message or "")
    if explicit:
        return explicit, "explicit"
    if str(mode or "follow").strip().lower() != "fixed":
        if override in LANG_NAMES:
            return override, "explicit"
        detected = detect_lang(message or "")
        if detected in LANG_NAMES:
            return detected, "detected"
    return (forced if forced in LANG_NAMES else "en"), "setting"


def reply_lang(forced: Optional[str] = None, message: Optional[str] = None, mode: str = "follow",
               override: Optional[str] = None) -> Tuple[str, str]:
    """The language her speech follows; without `message` this is the configured language, as before."""
    return resolve_reply_lang(message, forced, mode=mode, override=override)


EXCEPTION_CLAUSE = ("The only exception is when he has just made a specific request (asking me to answer in "
                    "Japanese, asking how a sentence goes in Japanese, asking me to translate something or read "
                    "it aloud): then I do as he asks.")
# Owner's rule: her spoken language follows the person, whole turn, every turn. Two allowances: an explicit
# request (switch / translate / repeat), and a one-or-two-phrase touch after which she returns at once.
STYLE_CLAUSE = ("A short touch of another language is fine, as long as it stays a phrase or two — telling him "
                "how a sentence goes in Japanese or Korean, slipping in a quick translation, or one coy Japanese "
                "line like \"Goshujin-sama?\" — and once it is said I go straight back to {name}.")
# The coach's cue, bracketed reactions and reflection words are written in English for her eyes, never a
# reason to answer in English: her thought stays in English while her speech follows the other person.
GUARD_CLAUSE = ("The system's cues to me, the reactions in parentheses and the thought layer are all written in "
                "English: they are for my eyes only, and they are never a reason to start speaking English. "
                "My thoughts stay in English; what I say out loud follows the language the other person is using.")


def language_line(lang: Optional[str], reason: str = "setting") -> str:
    """The per-turn language instruction placed last in the deep prompt."""
    name = LANG_NAMES.get(lang or "en", lang or "en")
    return (f"[Language] He speaks {name}, so every line I say out loud is in {name}, the whole stretch, without "
            f"switching halfway. {EXCEPTION_CLAUSE} {STYLE_CLAUSE.format(name=name)} {GUARD_CLAUSE}")
