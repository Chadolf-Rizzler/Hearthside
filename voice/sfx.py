"""Sound-effect (SFX) tags: parsing them and picking a clip by tone. The model's [[SFX:Sigh]] names
a sound with no register, so the register is borrowed from the previous sentence's emotion."""


import random
import re
from typing import Dict, List, Optional, Tuple

from contract.emotions import _ANY_SFX_LIKE_RE, canonical_sfx
from contract.markers import SFX_CLOSE, SFX_OPEN
from hearthside import paths


# The five registers (contract.emotions.REGISTERS)
REGISTERS = ("polite", "casual", "serious", "intimate", "whisper")
_DEFAULT_REGISTER = "casual"

# The nearest-register order borrowed when a sound is missing (the first is itself); a laugh never
# becomes a sigh.
REGISTER_PRIORITY = {
    "serious":  ["serious", "polite", "casual", "intimate", "whisper"],
    "polite":   ["polite", "serious", "casual", "intimate", "whisper"],
    "casual":   ["casual", "intimate", "polite", "whisper", "serious"],
    "intimate": ["intimate", "casual", "whisper", "polite", "serious"],
    "whisper":  ["whisper", "intimate", "casual", "polite", "serious"],
}

SFX_DIR = paths.SFX_DIR

# File name: <Register>_<SfxName>_SFX[_variant].wav (the register prefix is case-insensitive). A greedy
# name backtracks to the last _SFX, so names with underscores (Can_t_help_laughing) split right.
_FNAME_RE = re.compile(
    r'^(?P<reg>[A-Za-z]+)_(?P<name>.+)_SFX(?:_[A-Za-z0-9]+)?\.wav$',
    re.IGNORECASE,
)

# The register-less naming <name>_SFX_<variant>.wav sits under the wildcard register "*", last resort
# after the register chain; the old naming still works.
_FNAME_FREE_RE = re.compile(
    r'^(?P<name>.+)_SFX(?:_[A-Za-z0-9]+)?\.wav$',
    re.IGNORECASE,
)

# The model's tag vocabulary stays English (contract.emotions.SFX_NAMES), so an English tag maps to a
# Japanese file here; a mapping only applies when the file really exists.
SFX_ALIASES = {
    "laugh": "笑う",
    "can_t_help_laughing": "思わず笑う",
    "soft_hmph": "小さくふん",
    "sigh": "ため息",
    "deep_breath": "深呼吸",
    "yawn": "あくび",
    "sniff": "鼻をすする",
    "light_cough": "軽く咳払い",
    "throat_clear": "咳払い",
}


def _scan() -> Tuple[dict, dict, list]:
    """Scan SFX_DIR: AVAILABLE_FILES {(register, sfx): [file, ...]} with every variant, CANON {sfx_lower:
    the SfxName as written}, and FILES (every variant, sorted, for the page's preload list)."""
    available: Dict[Tuple[str, str], List[str]] = {}
    canon: dict = {}
    files: list = []
    if not SFX_DIR.is_dir():
        return available, canon, files
    for p in sorted(SFX_DIR.iterdir()):
        if not p.is_file() or p.suffix.lower() != ".wav":
            continue
        m = _FNAME_RE.match(p.name)
        if m and m.group("reg").lower() in REGISTERS:
            reg = m.group("reg").lower()
            name = m.group("name")
        else:
            m = _FNAME_FREE_RE.match(p.name)   # the new naming, no register: the wildcard "*"
            if not m:
                continue
            reg = "*"
            name = m.group("name")
        name_l = name.lower()
        available.setdefault((reg, name_l), []).append(p.name)
        canon.setdefault(name_l, name)
        files.append(p.name)
    return available, canon, files


AVAILABLE_FILES, _CANON, FILES = _scan()

# The aliases in effect (lower-case English tag -> a name the directory has); a missing target does not map.
_ALIAS_L = {en: ja.lower() for en, ja in SFX_ALIASES.items() if ja.lower() in _CANON}

# The sound names the directory really holds (for the page and the self-test).
VALID_SFX = sorted(_CANON.values())


def list_files() -> List[str]:
    """The file list the page preloads."""
    return list(FILES)


def register_of(emotion_key: Optional[str]) -> str:
    """The register of an emotion key (casual_happy -> casual); empty or unknown -> casual."""
    if not emotion_key:
        return _DEFAULT_REGISTER
    head = emotion_key.split("_", 1)[0].lower()
    return head if head in REGISTERS else _DEFAULT_REGISTER


def _file_key(name: Optional[str]) -> Optional[str]:
    """An LLM tag -> its contract name -> the lower-case name the directory holds; unknown, a placeholder
    or a missing file -> None."""
    canon = canonical_sfx(name)
    if not canon:
        return None
    key = canon.lower()
    key = _ALIAS_L.get(key, key)
    return key if key in _CANON else None


def canon_sfx(name: Optional[str]) -> Optional[str]:
    """Normalise a tag to the contract's spelling (`Laugh` …); None when unknown. Only the contract list is
    consulted, not the directory (resolve_sfx picks the file)."""
    return canonical_sfx(name)


def resolve_sfx(name: Optional[str], emotion_key: Optional[str]) -> Optional[str]:
    """The clip to play, chosen by the previous sentence's register while keeping the sound's meaning (a
    variant at random); a file name under static/sfx/, or None when the name is unknown or no register has it."""
    key = _file_key(name)
    if key is None:
        return None
    register = register_of(emotion_key)
    for reg in REGISTER_PRIORITY.get(register, REGISTER_PRIORITY[_DEFAULT_REGISTER]):
        variants = AVAILABLE_FILES.get((reg, key))
        if variants:
            return random.choice(variants)
    # a sound with no register: the wildcard register, last in the chain
    variants = AVAILABLE_FILES.get(("*", key))
    return random.choice(variants) if variants else None


# The "effect delta" sentinel between the extractor and the gateway: plain speech is a bare string, an
# effect wraps its name in this prefix and the gateway turns it into a queue item.
SFX_DELTA_PREFIX = "\x00SFX:"


def make_sfx_delta(name: str) -> str:
    return SFX_DELTA_PREFIX + name


def parse_sfx_delta(delta: str) -> Optional[str]:
    """The sound name when the delta is an effect sentinel, else None."""
    if delta and delta.startswith(SFX_DELTA_PREFIX):
        return delta[len(SFX_DELTA_PREFIX):]
    return None


# Find [[SFX:SfxName]] in the speech stream and cut it out as its own effect: only the contract's names
# pass; any other tag is dropped and leaves a space (as strip_sfx does, so English words do not glue).


def _next_open(buf: str, pos: int) -> int:
    """The next index of the tag opener (`[[`), or -1."""
    return buf.find(SFX_OPEN[:2], pos)


class SfxScanner:
    """A streaming scan of the speech text, separating the effect tags out: feed/flush return ("text",
    piece) for the splitter and ("sfx", name) per effect; an unfinished tag is held for the next chunk."""

    def __init__(self):
        self._buf = ""

    def reset(self) -> None:
        self._buf = ""

    def feed(self, text: str) -> List[Tuple[str, str]]:
        if not text:
            return []
        self._buf += text
        return self._drain(final=False)

    def flush(self) -> List[Tuple[str, str]]:
        return self._drain(final=True)

    def _drain(self, final: bool) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        buf = self._buf
        pos = 0
        text_start = 0
        while True:
            i = _next_open(buf, pos)
            if i == -1:
                break
            m = _ANY_SFX_LIKE_RE.match(buf, i)
            if m:
                if i > text_start:
                    out.append(("text", buf[text_start:i]))
                canon = canonical_sfx(m.group(1))
                if canon:
                    out.append(("sfx", canon))
                else:
                    out.append(("text", " "))   # placeholder / unknown: dropped, never read
                pos = text_start = m.end()
                continue
            # not shaped yet: the closer (or one more character, then it) could still match, so hold it
            close = SFX_CLOSE
            if (not final and close not in buf[i:]
                    and (_ANY_SFX_LIKE_RE.match(buf[i:] + close) or _ANY_SFX_LIKE_RE.match(buf[i:] + "x" + close))):
                if i > text_start:
                    out.append(("text", buf[text_start:i]))
                self._buf = buf[i:]
                return out
            pos = i + 1
        if text_start < len(buf):
            out.append(("text", buf[text_start:]))
        self._buf = ""
        return out


if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):   # a stdout that cannot be reconfigured
        pass
    print(f"SFX_DIR = {SFX_DIR}")
    print(f"scanned {len(FILES)} file(s), {len(VALID_SFX)} sound(s): {VALID_SFX}")
    print("\navailable matrix (register x sound, a number = variants; * = no-register wildcard):")
    _cols = REGISTERS + ("*",)
    header = "                      " + "  ".join(f"{r[:4]:>4}" for r in _cols)
    print(header)
    for name_l in sorted(_CANON):
        row = [f"{_CANON[name_l]:<20}  "]
        for r in _cols:
            n = len(AVAILABLE_FILES.get((r, name_l), []))
            row.append(f" {n if n else '—'}  ".rjust(6))
        print("".join(row))

    print("\nresolve examples (previous emotion -> sound -> chosen file; three picks show the variants):")
    cases = [
        ("Can_t_help_laughing", "casual_happy"),  # casual has 4 variants
        ("Sigh", "casual_neutral"),               # casual has 2 variants
        ("Sigh", "whisper_sleepy"),               # whisper has no Sigh -> borrow intimate (one)
        ("Sigh", "serious_cold"),                 # serious has no Sigh -> borrow polite (2 variants)
        ("Deep_breath", "whisper_sad"),           # whisper has 2 variants
        ("Light_cough", "casual_happy"),          # polite only, 3 variants
        ("Throat_clear", "serious_cold"),         # serious only, one
        ("Yawn", "casual_tired"),                 # casual lacks it -> borrow intimate
        ("sigh", None),                           # case-insensitive, casual by default
        ("Nonexistent", "casual_happy"),          # unknown -> None
        ("Name", "casual_happy"),                 # placeholder -> None
    ]
    for name, emo in cases:
        picks = [resolve_sfx(name, emo) for _ in range(3)]
        print(f"  {name:>20} @ {str(emo):>16} -> {picks}")

    from contract.emotions import SFX_NAMES
    bad = 0
    if FILES:
        for r in REGISTERS:
            for sfx_name in SFX_NAMES:
                res = resolve_sfx(sfx_name, f"{r}_neutral")
                if res is None or res not in FILES:
                    bad += 1
                    print(f"  ✗ {r} × {sfx_name} -> {res}")
        print(f"\ninvariant: the 5x9 combinations {'all resolve to a real file' if bad == 0 else f'{bad} failure(s)'}")
    else:
        print("\ninvariant: no static/sfx directory here, skipping the file matrix")

    print("\nSfxScanner, streaming:")
    chunks = ["Haha, too fun", "ny.[[SFX:Can_t", "_help_laughing]]No", "give me a sec.[[SFX:Yawn]]",
              "[[SFX:Na", "me]]ok[[SFX:laugh]].[[SFX:Giggle]]Mm"]
    sc = SfxScanner()
    for c in chunks:
        print(f"  feed({c!r}) -> {sc.feed(c)}")
    print(f"  flush() -> {sc.flush()}")
    assert canon_sfx("Name") is None and canon_sfx("register_emotion") is None
    assert canon_sfx("laugh") == "Laugh" and canon_sfx("throat clear") == "Throat_clear"
    assert resolve_sfx("Name", "casual_happy") is None
