"""Voices made on the page: a clip checked, then user-content/voices/<id>.json and its folder written, renamed, removed.

The server picks the id and the file name: neither ever comes from the page. An id given back by the page must be
one of the loaded items."""

import contextlib
import io
import json
import re
import secrets
import shutil
import unicodedata
import wave
from pathlib import Path

from core.atomic import atomic_write
from content.loader import Content
from content.schemas import Clip, Voice

MAX_CLIP = 20 * 1024 * 1024  # bytes: 30 s of the heaviest usual WAV (96 kHz, stereo, 24 bits) is 17 MB
MIN_RATE = 16000


class ClipError(Exception):
    """`code` is a stable id the page translates."""

    def __init__(self, code: str, status: int = 422):
        super().__init__(code)
        self.code, self.status = code, status


def check_clip(data: bytes, seconds: tuple[float, float]) -> bytes:
    """The recording written anew: a true header and the sound, nothing else the file carried. Raises ClipError."""
    if len(data) > MAX_CLIP:
        raise ClipError("clip_size", 413)
    try:
        with wave.open(io.BytesIO(data)) as w:
            shape, frames = w.getparams(), w.readframes(w.getnframes())
    except (wave.Error, EOFError, RuntimeError):
        raise ClipError("clip_format") from None
    if shape.framerate < MIN_RATE:
        raise ClipError("clip_format")
    # Counted on the sound read, not on what the header says.
    if not seconds[0] <= len(frames) / (shape.framerate * shape.nchannels * shape.sampwidth) <= seconds[1]:
        raise ClipError("clip_length")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(shape)
        w.writeframes(frames)
    return out.getvalue()


def _named(content: Content, name: str) -> str | None:
    """The voice already called `name`, case ignored. The built-in one is never matched: it is not to be replaced."""
    return next((i for i, v in content.items["voices"].items() if i != "default" and v.name.casefold() == name.casefold()), None)


def _own(content: Content, voice_id: str) -> Path:
    if voice_id == "default" or voice_id not in content.items["voices"]:
        raise ClipError("unknown_voice", 404)
    return content.content_dir / "voices" / f"{voice_id}.json"


def save_voice(content: Content, name: str, text: str, wav: bytes, replace: bool) -> str:
    """Writes the voice and returns its id. `wav` comes from check_clip. A name already used needs `replace`,
    which drops the old voice's clips, per emotion ones included."""
    root = content.content_dir / "voices"
    voice_id = _named(content, name)
    if voice_id and not replace:
        raise ClipError("name_taken", 409)
    if not voice_id:
        plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
        base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:30].strip("-") or "voice"
        # Looked for on the disk: a file too broken to load is not in the items.
        voice_id = next(i for i in (base, *(f"{base}-{n}" for n in range(2, 1000)))
                        if not (root / f"{i}.json").exists() and not (root / i).exists())
    folder = root / voice_id
    # A new name each time: GPT-SoVITS keeps what it read under a path it already knows.
    clip = folder / f"reference-{secrets.token_hex(4)}.wav"
    voice = Voice(name=name, reference=Clip(audio=clip.name, text=text))
    atomic_write(clip, wav)
    try:
        atomic_write(root / f"{voice_id}.json", voice.model_dump_json(indent=2, exclude_defaults=True))
    except OSError:
        clip.unlink(missing_ok=True)
        with contextlib.suppress(OSError):  # not empty: the replaced voice's, still in use
            folder.rmdir()
        raise
    for old in folder.iterdir():
        if old == clip:
            continue
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old, ignore_errors=True)
        else:
            old.unlink(missing_ok=True)
    content.reload()
    return voice_id


def rename_voice(content: Content, voice_id: str, name: str) -> None:
    """The name shown; the id, its files and the settings stay."""
    item = _own(content, voice_id)
    if _named(content, name) not in (None, voice_id):
        raise ClipError("name_taken", 409)
    atomic_write(item, json.dumps({**json.loads(item.read_text(encoding="utf-8")), "name": name}, ensure_ascii=False, indent=2))
    content.reload()


def remove_voice(content: Content, voice_id: str) -> None:
    item = _own(content, voice_id)
    item.unlink()
    shutil.rmtree(item.with_suffix(""), ignore_errors=True)
    content.reload()
