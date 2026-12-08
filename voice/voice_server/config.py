"""The voice server command line, its defaults and its sampling options."""


from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


ROOT = Path(__file__).resolve().parent.parent.parent

ENGINE_DIR = ROOT / "vendor" / "tts-engine"   # the fish-speech checkout and its environment

FISH_DIR = ENGINE_DIR / "fish-speech"

VOICES_DIR = ROOT / "data" / "voice"          # her voice pack: character.json and references/ in the folder itself

DEFAULT_CHECKPOINT = FISH_DIR / "checkpoints" / "fish-speech-1.5"

DECODER_FILE = "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"

FISH_TAG = "v1.5.0"

SERVER_NAME = "Hearthside voice server (Fish Speech v1.5.0)"

SERVER_VERSION = "2.0.0"

LOG = logging.getLogger("voice")

# language names the client sends -> whether Fish Speech normalizes as Chinese. Its only normalizer is Chinese
# (numbers and dates into characters), so an English or Japanese line would say its digits in Chinese.
CHINESE_NAMES = ("chinese", "mandarin", "zh", "zh_cn", "zh_hans", "zh_hant", "cmn", "yue", "cantonese", "中文", "汉语", "漢語")

SPEAKABLE_RE = re.compile(r"[^\W_]")   # a letter or digit in any script; a text that has none is skipped

SILENT_REPLY_S = 0.3                   # audio sent for a text with nothing to speak (only tags, punctuation, emoji)

DEFAULT_TAG = "neutral1"

TAG_RE = re.compile(r"【\s*([^】]*?)\s*】")

SENTENCE_END = set("。！？!?…")

CLOSERS = set("\"'”’）)」』】")

# emoji and pictographs: the text front-end turns them into noise
EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0000200D]")

CHUNK_BYTES = 3 * 1024 * 1024        # the python-socketio client accepts 4 MiB websocket frames

SPEED_RANGE = (0.5, 2.0)             # speed_factor accepted from the command line and from requests

# sampling options a request may send: (whole number?, lowest, highest, lowest allowed?). Fish Speech's own
# ServeTTSRequest checks these ranges (it has no top_k, and temperature is at most 1.0 there).
OPTIONS = {
    "top_p": (False, 0.1, 1.0, True),
    "temperature": (False, 0.1, 1.0, True),
    "repetition_penalty": (False, 0.9, 1.99, True),   # Fish Speech's generation loop needs it under 2.0
    "speed": (False, SPEED_RANGE[0], SPEED_RANGE[1], True),
    "seed": (True, -1, 2**32 - 1, True),            # -1: a new random seed per request
}

# Silence trimming, on 10 ms frames: a frame is silence when it is more than TRIM_REL_DB below the loudest frame of
# the clip or quieter than SILENCE_FLOOR_DB. KEEP_SILENCE_S is left on each side.
TRIM_REL_DB, SILENCE_FLOOR_DB, KEEP_SILENCE_S = 45.0, -80.0, 0.12


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=SERVER_NAME)
    ap.add_argument("--port", type=int, default=8002)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--device", default="auto", help="auto (cuda > mps > cpu), cuda, cuda:N, cpu or mps")
    ap.add_argument("--half", action=argparse.BooleanOptionalAction, default=None,
                    help="fp16 inference (default: on for CUDA, off elsewhere)")
    ap.add_argument("--character", default=None, help="speaker to load at start (default: first in data/voice/)")
    ap.add_argument("--fish-dir", type=Path, default=FISH_DIR)
    ap.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT,
                    help=f"Fish Speech 1.5 weights folder (default: {DEFAULT_CHECKPOINT})")
    ap.add_argument("--speakers-dir", type=Path, default=VOICES_DIR)
    ap.add_argument("--ffmpeg", default=None, help="ffmpeg binary for Opus output (default: ffmpeg/ next to voice/voice_server/__main__.py, "
                                                     "then PATH); WAV output does not need it")
    ap.add_argument("--top-p", type=float, default=0.7, help="Fish Speech's own default")
    ap.add_argument("--temperature", type=float, default=0.7, help="Fish Speech's own default")
    ap.add_argument("--repetition-penalty", type=float, default=1.2, help="Fish Speech's own default; under 2.0")
    ap.add_argument("--chunk-length", type=int, default=200,
                    help="text tokens Fish Speech reads at once on a long run (100-300, its own default: 200)")
    ap.add_argument("--max-new-tokens", type=int, default=1024,
                    help="semantic tokens one run may generate (default: 1024, about 48 s of speech)")
    ap.add_argument("--speed", type=float, default=1.0,
                    help=f"speaking rate, {SPEED_RANGE[0]}-{SPEED_RANGE[1]} (the samples are stretched)")
    ap.add_argument("--fragment-interval", type=float, default=0.25,
                    help="pause after every run (fragment), seconds")
    ap.add_argument("--seed", type=int, default=-1)
    ap.add_argument("--opus-bitrate", default="64k")
    ap.add_argument("--trim-silence", action=argparse.BooleanOptionalAction, default=True,
                    help=f"cut silence before and after the speech to {KEEP_SILENCE_S:.2f} s (default: on)")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--cors", action="store_true", help="allow browser pages from any origin (local testing)")
    ap.add_argument("--verbose", action="store_true", help="show Fish Speech console output")
    args = ap.parse_args(argv)
    for name in OPTIONS:
        try:
            setattr(args, name, check_option(name, getattr(args, name)))
        except ValueError as e:
            ap.error(f"--{name.replace('_', '-')}: {e}")
    if not 100 <= args.chunk_length <= 300:
        ap.error("--chunk-length must be from 100 to 300")
    if args.max_new_tokens < 1:
        ap.error("--max-new-tokens must be 1 or more")
    if not (0 <= args.fragment_interval <= 5):
        ap.error("--fragment-interval must be between 0 and 5 seconds")
    return args


def check_option(name: str, value: Any) -> Any:
    """``value`` for the sampling option ``name`` (see OPTIONS), or ValueError naming the accepted range."""
    whole, lo, hi, lo_ok = OPTIONS[name]
    if name == "speed":
        what = f"{name} must be between {lo} and {hi}"
    elif whole:
        what = f"{name} must be a whole number from {lo} to {hi}" + (" (-1: random)" if name == "seed" else "")
    else:
        what = f"{name} must be above {lo:g} and at most {hi:g}" if not lo_ok else \
            f"{name} must be from {lo:g} to {hi:g}"
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what} (got {value!r})")
    if whole:
        if value != int(value):
            raise ValueError(f"{what} (got {value!r})")
        value = int(value)
    if not ((lo <= value) if lo_ok else (lo < value)) or value > hi:
        raise ValueError(f"{what} (got {value!r})")
    return value


def setup_logging(verbose: bool) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:  # never die on a cp1252 console or log file
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s", datefmt="%H:%M:%S",
                        stream=sys.stderr)
    for noisy in ("aiohttp.access", "engineio", "socketio", "urllib3", "httpx", "numba", "matplotlib",
                  "jieba", "fsspec", "filelock", "h5py", "transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if not verbose:
        warnings.filterwarnings("ignore", category=FutureWarning)
        warnings.filterwarnings("ignore", category=DeprecationWarning)


@dataclass
class Emotion:
    tag: str
    audio: Path
    text: str


@dataclass
class Speaker:
    id: str
    dir: Path
    name: str
    language: str
    emotions: dict[str, Emotion] = field(default_factory=dict)
    no_clip: list[str] = field(default_factory=list)   # tags with no usable reference (clip or transcript missing)

    @classmethod
    def load(cls, d: Path) -> "Speaker":
        # character.json also carries free-text fields, but only the fields below are read and ever served over HTTP.
        meta = json.loads((d / "character.json").read_text(encoding="utf-8-sig"))
        cid = str(meta.get("character_id") or d.name)
        sp = cls(id=cid, dir=d, name=str(meta.get("name") or cid), language=str(meta.get("language") or "Chinese"))
        ref_dir = d / "references"
        emo_file = ref_dir / "emotions.json"
        if emo_file.is_file():
            table = json.loads(emo_file.read_text(encoding="utf-8-sig"))
            for tag, entry in table.items():
                if tag.startswith("_") or not isinstance(entry, dict) or not entry.get("audio"):
                    continue
                key = tag.strip().lower()
                audio = ref_dir / str(entry["audio"])
                text = str(entry.get("text") or "").strip()
                if not audio.is_file():
                    LOG.warning("speaker %s: %s has no recording (%s is missing); the tag falls back to %s", cid, tag,
                                audio.name, DEFAULT_TAG)
                    sp.no_clip.append(key)
                    continue
                if not text:
                    # Fish Speech clones from the clip AND its transcript; a clip without one would be spoken with
                    # the transcript of nothing, so the tag is left to neutral1 instead
                    LOG.warning("speaker %s: %s has no transcript in references/emotions.json; the tag falls back "
                                "to %s", cid, tag, DEFAULT_TAG)
                    sp.no_clip.append(key)
                    continue
                sp.emotions[key] = Emotion(key, audio, text)
        if not sp.emotions:
            raise FileNotFoundError(f"speaker {cid}: no usable reference clips in {emo_file}")
        return sp

    def resolve(self, tag: Optional[str]) -> tuple[Emotion, bool]:
        """The emotion for ``tag`` and whether it fell back (no recording for that tag)."""
        key = (tag or "").strip().lower()
        if key in self.emotions:
            return self.emotions[key], False
        fallback = self.emotions.get(DEFAULT_TAG) or next(iter(self.emotions.values()))
        return fallback, bool(key) and key != fallback.tag


def discover_speakers(root: Path) -> dict[str, Speaker]:
    out: dict[str, Speaker] = {}
    if not root.is_dir():
        return out
    # the folder may hold the pack itself (data/voice/character.json), or one folder per voice under it
    folders = ([root] if (root / "character.json").is_file() else []) + \
              [p for p in sorted(root.iterdir()) if p.is_dir() and (p / "character.json").is_file()]
    for d in folders:
        try:
            meta = json.loads((d / "character.json").read_text(encoding="utf-8-sig"))
            if meta.get("enabled", True) is False:
                continue
            sp = Speaker.load(d)
            out[sp.id] = sp
        except Exception as e:  # noqa: BLE001
            LOG.warning("skipping speaker folder %s: %s", d.name, e)
    return out


# ── Emotion tags, sentences, and what Fish Speech should normalize.
@dataclass
class Segment:
    tag: Optional[str]
    text: str


def clean_text(text: str) -> str:
    text = EMOJI_RE.sub("", text)
    text = text.replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s{2,}", " ", text).strip()


def speakable(text: str) -> bool:
    """False for a run of only punctuation or symbols ("……", "~")."""
    return SPEAKABLE_RE.search(text) is not None


def split_tagged(text: str) -> list[Segment]:
    """``【a】x 【b】y`` -> [Segment(a, x), Segment(b, y)]; text before the first tag has tag None."""
    segs: list[Segment] = []
    tag: Optional[str] = None
    pos = 0
    for m in TAG_RE.finditer(text):
        chunk = clean_text(text[pos:m.start()])
        if chunk:
            segs.append(Segment(tag, chunk))
        tag, pos = m.group(1), m.end()
    chunk = clean_text(text[pos:])
    if chunk:
        segs.append(Segment(tag, chunk))
    merged: list[Segment] = []
    for s in segs:  # same tag twice in a row -> one segment (one reference switch fewer)
        if merged and (merged[-1].tag or "") == (s.tag or ""):
            merged[-1].text = f"{merged[-1].text} {s.text}"
        else:
            merged.append(s)
    return merged


def split_sentences(text: str) -> list[str]:
    """Split at 。！？!?… and at '.' (not inside numbers like 3.5); keep the punctuation."""
    out: list[str] = []
    buf: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        buf.append(ch)
        end = ch in SENTENCE_END or (ch == "." and not (0 < i < n - 1 and text[i - 1].isdigit() and text[i + 1].isdigit()))
        if end:
            while i + 1 < n and (text[i + 1] in SENTENCE_END or text[i + 1] == "." or text[i + 1] in CLOSERS):
                i += 1
                buf.append(text[i])
            out.append("".join(buf).strip())
            buf = []
        i += 1
    out.append("".join(buf).strip())
    merged: list[str] = []
    for part in out:
        if not part:
            continue
        if merged and not re.search(r"\w", part):   # a lone "…" or quote joins the sentence before it
            merged[-1] += part
        else:
            merged.append(part)
    return merged or [text]


def chinese_text(language: Optional[str], text: str) -> bool:
    """Whether Fish Speech should normalize ``text`` as Chinese: the run is Chinese (its only normalizer)."""
    key = (language or "").strip().lower().replace("-", "_")
    if key in CHINESE_NAMES or key.startswith("zh"):
        return True
    # the client may send no language (or "MIXED"): a run written in Chinese characters is Chinese
    return bool(re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", text)) and not re.search(r"[\u3041-\u3096\u30a1-\u30fa]",
                                                                                 text)
