"""The Fish Speech checkout this server runs."""


from __future__ import annotations

import argparse
import io
import math
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import wave
from pathlib import Path
from typing import Optional, Any

from voice.voice_server import config
from voice.voice_server.config import Emotion, Speaker
from voice.voice_server.config import chinese_text


def prepare_fish(fish_dir: Path) -> dict[str, str]:
    """Make the Fish Speech checkout importable and keep its audio loading working without torchcodec; returns the
    notes about the shims applied."""
    notes: dict[str, str] = {}
    if not (fish_dir / "tools" / "inference_engine" / "__init__.py").is_file():
        raise FileNotFoundError(f"Fish Speech checkout not found at {fish_dir} (run python -m scripts.install)")
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")          # every model is local; never phone home mid-request
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    for p in (fish_dir,):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    # torchaudio >= 2.9 decodes through torchcodec, which needs FFmpeg shared libraries. The reference clips are
    # plain WAV files, so read them with soundfile instead when torchcodec is not installed.
    import torchaudio
    try:
        import torchcodec
        notes["audio_loader"] = torchcodec.__name__
    except Exception:  # noqa: BLE001
        ver = tuple(int(x) for x in re.findall(r"\d+", torchaudio.__version__.split("+")[0])[:2])
        if ver >= (2, 9):
            import soundfile as sf
            import torch

            def _load(uri, frame_offset=0, num_frames=-1, normalize=True, channels_first=True,
                      format=None, buffer_size=4096, backend=None):  # noqa: A002, ARG001
                src = uri if hasattr(uri, "read") else str(uri)      # the references arrive as BytesIO
                data, sr = sf.read(src, dtype="float32", always_2d=True, start=int(frame_offset),
                                   frames=int(num_frames) if num_frames and num_frames > 0 else -1)
                data = data.T if channels_first else data
                return torch.from_numpy(data.copy()), sr

            torchaudio.load = _load
            notes["audio_loader"] = "soundfile"
        else:
            notes["audio_loader"] = "torchaudio"

    # torchaudio >= 2.9 also dropped list_audio_backends(), which Fish Speech's ReferenceLoader calls to pick its
    # decoder; load() ignores the backend argument there anyway.
    if not hasattr(torchaudio, "list_audio_backends"):
        torchaudio.list_audio_backends = lambda: ["soundfile"]
    return notes


def fish_commit(fish_dir: Path) -> str:
    """The commit of the Fish Speech checkout: read from .git directly (git itself may not be on PATH)."""
    git_dir = fish_dir / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            if (git_dir / ref).is_file():
                head = (git_dir / ref).read_text(encoding="utf-8").strip()
            elif (git_dir / "packed-refs").is_file():
                for line in (git_dir / "packed-refs").read_text(encoding="utf-8").splitlines():
                    if line.endswith(" " + ref):
                        head = line.split(" ", 1)[0]
                        break
        if re.fullmatch(r"[0-9a-f]{40}", head):
            return head
    except OSError:
        pass
    marker = fish_dir / ".hearthside-tag"
    return marker.read_text(encoding="utf-8").strip() if marker.is_file() else "unknown"


class UnknownCharacter(ValueError):
    pass


# ── WAV, silence trimming, speed, and Opus through ffmpeg.
def wav_bytes(pcm, sr: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.astype("<i2").tobytes())
    return buf.getvalue()


def speech_bounds(pcm, sr: int, rel_db: float) -> Optional[tuple[int, int]]:
    """(first, last + 1) sample of the part between the first and the last 10 ms frame that is within ``rel_db`` of
    the loudest frame and not below SILENCE_FLOOR_DB; None if there is no such frame."""
    import numpy as np
    hop = max(1, int(sr * 0.01))
    n = len(pcm) // hop
    if n == 0:
        return None
    frames = pcm[: n * hop].astype(np.float32).reshape(n, hop) / 32768.0
    db = 10.0 * np.log10((frames * frames).mean(axis=1) + 1e-12)
    loud = np.nonzero(db >= max(config.SILENCE_FLOOR_DB, float(db.max()) - rel_db))[0]
    if loud.size == 0:
        return None
    return int(loud[0]) * hop, min(len(pcm), (int(loud[-1]) + 1) * hop)


def trim_silence(pcm, sr: int):
    """Cut the silence before and after the speech down to KEEP_SILENCE_S each."""
    bounds = speech_bounds(pcm, sr, config.TRIM_REL_DB)
    if bounds is None:
        return pcm
    keep = int(config.KEEP_SILENCE_S * sr)
    return pcm[max(0, bounds[0] - keep): min(len(pcm), bounds[1] + keep)]


def stretch(pcm, speed: float):
    """``pcm`` played ``speed`` times faster or slower with its pitch kept (librosa's phase vocoder)."""
    if speed == 1.0 or len(pcm) < 1024:
        return pcm
    import librosa
    import numpy as np
    out = librosa.effects.time_stretch(pcm.astype(np.float32) / 32768.0, rate=speed)
    return np.clip(np.rint(out * 32768.0), -32768, 32767).astype(np.int16)


def resample(pcm, sr_from: int, sr_to: int):
    """int16 samples at sr_from -> sr_to (polyphase filter)."""
    import numpy as np
    from scipy.signal import resample_poly

    g = math.gcd(int(sr_from), int(sr_to))
    out = resample_poly(pcm.astype(np.float32), int(sr_to) // g, int(sr_from) // g)
    return np.clip(np.rint(out), -32768, 32767).astype(np.int16)


def find_ffmpeg(explicit: Optional[str]) -> Optional[str]:
    cands = [explicit] if explicit else []
    cands += [str(config.ENGINE_DIR / "ffmpeg" / "ffmpeg"), shutil.which("ffmpeg")]
    for c in cands:
        if c and Path(c).is_file():
            return str(c)
    return None


def ffmpeg_has_libopus(ffmpeg: str) -> bool:
    try:
        p = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, timeout=20)
        return b"libopus" in p.stdout
    except Exception:  # noqa: BLE001
        return False


def opus_bytes(pcm, sr: int, ffmpeg: str, bitrate: str) -> bytes:
    """Ogg/Opus at 48 kHz mono through an ffmpeg subprocess."""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", str(int(sr)), "-ac", "1",
           "-i", "pipe:0", "-c:a", "libopus", "-b:a", bitrate, "-ar", "48000", "-ac", "1", "-f", "ogg", "pipe:1"]
    p = subprocess.run(cmd, input=pcm.astype("<i2").tobytes(), capture_output=True, timeout=120)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("ffmpeg failed: " + p.stderr.decode("utf-8", "replace").strip()[-300:])
    return p.stdout


# ── The pipeline: load the model and speak one tagged run.
class VoiceEngine:
    """Owns the Fish Speech pipeline. Every method runs on the single worker thread."""

    def __init__(self, args: argparse.Namespace, speakers: dict[str, Speaker], ffmpeg: Optional[str]) -> None:
        self.args = args
        self.speakers = speakers
        self.ffmpeg = ffmpeg
        self.engine = None
        self.speaker: Optional[Speaker] = None
        self.device = "cpu"
        self.half = False
        self.sample_rate = 44100
        self.notes: dict[str, str] = {}
        self.state = "starting"
        self.error = ""
        self.load_s = 0.0
        self.warmup_s = 0.0
        self.requests = 0
        self.gpu = ""
        self._clips: dict[str, bytes] = {}
        self.checkpoint = Path(args.checkpoint).expanduser()

    def _pick_device(self) -> tuple[str, bool]:
        import torch
        want = (self.args.device or "auto").lower()
        mps = getattr(torch.backends, "mps", None)
        if want == "auto":
            dev = "cuda" if torch.cuda.is_available() else "mps" if (mps and mps.is_available()) else "cpu"
        elif want.startswith("cuda") and not torch.cuda.is_available():
            config.LOG.warning("CUDA requested but torch.cuda.is_available() is False; using CPU")
            dev = "cpu"
        elif want == "mps" and not (mps and mps.is_available()):
            config.LOG.warning("MPS requested but not available; using CPU")
            dev = "cpu"
        else:
            dev = want
        half = self.args.half if self.args.half is not None else dev.startswith("cuda")
        if dev == "cpu" and half:
            config.LOG.warning("fp16 is not supported on CPU; using fp32")
            half = False
        return dev, bool(half)

    def load(self, character: Optional[str]) -> None:
        t0 = time.perf_counter()
        self.state = "loading"
        self.notes = prepare_fish(Path(self.args.fish_dir).expanduser().resolve())
        import torch
        self.device, self.half = self._pick_device()
        if self.device.startswith("cuda"):
            idx = torch.device(self.device).index or 0
            self.gpu = torch.cuda.get_device_name(idx)
        config.LOG.info("torch %s, device %s%s, %s", torch.__version__, self.device,
                 f" ({self.gpu})" if self.gpu else "", "fp16" if self.half else "fp32")
        checkpoint = self.checkpoint
        decoder = checkpoint / config.DECODER_FILE
        for need in (checkpoint / "model.pth", checkpoint / "config.json", checkpoint / "tokenizer.tiktoken",
                     decoder):
            if not need.is_file():
                raise FileNotFoundError(f"missing {need} (run python -m scripts.install)")
        from tools.inference_engine import TTSInferenceEngine
        from tools.llama.generate import launch_thread_safe_queue
        from tools.vqgan.inference import load_model as load_decoder_model

        precision = torch.half if self.half else torch.bfloat16
        llama_queue = launch_thread_safe_queue(checkpoint_path=str(checkpoint), device=self.device,
                                              precision=precision, compile=False)
        decoder_model = load_decoder_model(config_name="firefly_gan_vq", checkpoint_path=str(decoder),
                                          device=self.device)
        self.engine = TTSInferenceEngine(llama_queue=llama_queue, decoder_model=decoder_model,
                                         precision=precision, compile=False)
        self.sample_rate = int(decoder_model.spec_transform.sample_rate)
        sp = self.speakers.get(character) if character else next(iter(self.speakers.values()))
        if sp is None:
            raise UnknownCharacter(f"unknown character {character!r}; have {sorted(self.speakers)}")
        self._load_speaker(sp)
        self.load_s = time.perf_counter() - t0
        config.LOG.info("model ready in %.1f s: speaker %s, Fish Speech %s, %d emotion clips, %d Hz, audio loader %s",
                 self.load_s, sp.id, fish_commit(Path(self.args.fish_dir).expanduser().resolve())[:10],
                 len(sp.emotions), self.sample_rate, self.notes.get("audio_loader"))

    def _load_speaker(self, sp: Speaker) -> None:
        self.speaker = sp
        self._clips.clear()
        config.LOG.info("loaded speaker %s (%d emotion clips)", sp.id, len(sp.emotions))

    def ensure_speaker(self, cid: Optional[str]) -> Speaker:
        assert self.speaker is not None
        if not cid or cid == self.speaker.id:
            return self.speaker
        sp = self.speakers.get(cid)
        if sp is None:
            raise UnknownCharacter(f"unknown character_id {cid!r} (available: {', '.join(sorted(self.speakers))})")
        config.LOG.info("switching speaker %s -> %s", self.speaker.id, cid)
        self._load_speaker(sp)
        return sp

    def _clip(self, emo: Emotion) -> bytes:
        """The reference clip's bytes (kept: one per emotion, a few MB at most), read once."""
        hit = self._clips.get(emo.tag)
        if hit is None:
            hit = self._clips[emo.tag] = emo.audio.read_bytes()
        return hit

    def _request(self, text: str, emo: Emotion, language: Optional[str], opts: dict):
        from tools.schema import ServeReferenceAudio, ServeTTSRequest

        a = self.args
        seed = int(opts["seed"]) if "seed" in opts else int(a.seed)
        return ServeTTSRequest(
            text=text,
            references=[ServeReferenceAudio(audio=self._clip(emo), text=emo.text)],
            format="wav",
            chunk_length=int(a.chunk_length),
            max_new_tokens=int(a.max_new_tokens),
            top_p=float(opts.get("top_p", a.top_p)),
            repetition_penalty=float(opts.get("repetition_penalty", a.repetition_penalty)),
            temperature=float(opts.get("temperature", a.temperature)),
            seed=None if seed == -1 else seed,
            normalize=chinese_text(language, text),
            # one reference per request, so the engine's own cache (keyed by the clip's SHA-256) always reuses the
            # right prompt; it is only encoded once per clip
            use_memory_cache="on",
        )

    def _run(self, req) -> tuple[int, Any]:
        """One Fish Speech synthesis: (sample rate, int16 samples)."""
        import numpy as np
        segments: list = []
        sr = self.sample_rate
        try:
            for item in self.engine.inference(req):
                if item.code == "error":
                    raise RuntimeError(str(item.error))
                if item.code in ("segment", "final") and isinstance(item.audio, tuple):
                    sr = int(item.audio[0])
                    segments.append(np.asarray(item.audio[1], dtype=np.float32))
                if item.code == "final":
                    break
        except Exception as e:
            config.LOG.error("synthesis failed (%s: %s)\n%s", type(e).__name__, e, traceback.format_exc())
            raise
        if not segments:
            raise RuntimeError("Fish Speech returned no audio")
        audio = segments[0] if len(segments) == 1 else np.concatenate(segments)
        pcm = np.clip(audio * 32768.0, -32768, 32767).astype(np.int16)
        if not pcm.any():
            config.LOG.warning("Fish Speech found nothing to speak in %r", req.text[:80])
        return sr, pcm

    def synth(self, text: str, tag: Optional[str], language: Optional[str], opts: Optional[dict] = None) -> dict:
        """Speak one tagged run; returns {sr, pcm (int16 ndarray), tag, fallback, lang, synth_s, warning}."""
        assert self.engine is not None and self.speaker is not None
        opts = opts or {}
        emo, fell_back = self.speaker.resolve(tag)
        speed = float(opts.get("speed", self.args.speed))
        t0 = time.perf_counter()
        sr, pcm = self._run(self._request(text, emo, language, opts))
        if speed != 1.0:
            pcm = stretch(pcm, speed)
        if self.args.trim_silence:
            pcm = trim_silence(pcm, sr)
        gap = int(self.args.fragment_interval * sr)
        if gap > 0:      # the pause the old engine left after each run: sentences and segments stay paced
            import numpy as np
            pcm = np.concatenate([pcm, np.zeros(gap, dtype=np.int16)])
        return {"sr": sr, "pcm": pcm, "tag": emo.tag, "fallback": fell_back, "lang": language,
                "synth_s": time.perf_counter() - t0, "warning": ""}

    def warmup(self) -> None:
        t0 = time.perf_counter()
        # Hearthside asks for English, Chinese and Japanese; each front-end (and the Chinese normalizer) is
        # loaded now rather than in the first such request.
        lines = [("Hello! I'm awake now. It's so nice to see you.", "English"),
                 ("你好呀，我准备好了。", "Chinese"),
                 ("おかえりなさい。今日もおつかれさま。", "Japanese"),
                 ("Welcome home! It's good to see you.", "English")]
        for text, language in lines:
            r = self.synth(text, config.DEFAULT_TAG, language)
            config.LOG.info("warm-up %s: %.2f s audio in %.2f s", language, len(r["pcm"]) / r["sr"], r["synth_s"])
        self.warmup_s = time.perf_counter() - t0

    def vram(self) -> dict:
        # /api/health runs this on the event loop thread, so it must never import torch (seconds while the worker is
        # still loading). The device turns to cuda only after the worker has imported torch and picked the GPU.
        torch = sys.modules.get("torch")
        if torch is None or not self.device.startswith("cuda"):
            return {}
        try:
            dev = torch.device(self.device)
            return {"vram_allocated_mb": round(torch.cuda.memory_allocated(dev) / 2**20),
                    "vram_reserved_mb": round(torch.cuda.memory_reserved(dev) / 2**20),
                    "vram_peak_mb": round(torch.cuda.max_memory_allocated(dev) / 2**20)}
        except Exception:  # noqa: BLE001
            return {}
