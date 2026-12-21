"""Voice: speech recognition (faster-whisper, optional) and synthesis (a fish-speech or GPT-SoVITS server).

The page owns the audio: it captures the microphone, detects speech, sends each utterance here
to be transcribed, and asks for the reply sentence by sentence while it plays the previous one.
Nothing here is on a chat turn's path: a failing voice never delays or blocks the text."""

import asyncio
import base64
import logging
import threading

import httpx

from content.loader import Content
from content.schemas import Voice
from conversation.llm import Role

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000  # what the page sends: mono, 16-bit little-endian PCM
MAX_UTTERANCE = 60 * SAMPLE_RATE * 2  # bytes: one minute
MAX_SENTENCE = 1000  # characters per synthesis request
SOVITS_LANGUAGES = {"zh", "en", "ja", "ko", "yue"}  # GPT-SoVITS's own; any other goes as "auto"
# What each server was trained on (fish-speech 1.5.1's README, GPT-SoVITS v2): another language may sound
# wrong or fail. The settings page says so; nothing is refused.
TTS_LANGUAGES = {"fish-speech": {"en", "zh", "ja", "ko", "fr", "de", "ar", "es"}, "gpt-sovits": SOVITS_LANGUAGES}


class VoiceError(Exception):
    """`code` is a stable id the page translates; never carries a key, a transcript or a reply body."""

    def __init__(self, code: str, status: int = 502):
        super().__init__(code)
        self.code, self.status = code, status


async def synthesize(http: httpx.AsyncClient, server: Role, content: Content, voice_id: str,
                     text: str, emotion: str, engine: str = "fish-speech", language: str = "en") -> bytes:
    """One sentence as WAV, in the voice's clip for `emotion` (else its main reference)."""
    if not server.url:
        raise VoiceError("tts_not_configured", 503)
    voice: Voice = content.get("voices", voice_id)
    clip = voice.clip(emotion) if voice else None
    path = clip and content.asset("voices", voice_id, clip.audio)
    if not path and voice and clip is not voice.reference and voice.reference:
        clip = voice.reference  # the emotion's clip is missing: the main one beats silence
        path = content.asset("voices", voice_id, clip.audio)
    if not path:
        raise VoiceError("no_voice", 503)
    if engine == "gpt-sovits":
        # GPT-SoVITS (api_v2.py) reads the reference from its own disk: it must run on this computer.
        endpoint = f"{server.url}/tts"
        body = {
            "text": text, "text_lang": language if language in SOVITS_LANGUAGES else "auto",
            "ref_audio_path": str(path), "prompt_text": clip.text, "prompt_lang": "auto",
            "media_type": "wav", "streaming_mode": False,
        }
    else:
        endpoint = f"{server.url}/v1/tts"
        body = {
            "text": text, "format": "wav", "normalize": True, "streaming": False,
            "references": [{"audio": base64.b64encode(path.read_bytes()).decode(), "text": clip.text}],
            "use_memory_cache": "on",  # the server encodes the reference once, not every sentence
        }
    headers = {"Authorization": f"Bearer {server.key}"} if server.key else {}
    try:
        async with asyncio.timeout(server.timeout):
            r = await http.post(endpoint, json=body, headers=headers,
                                timeout=httpx.Timeout(server.timeout, connect=min(5.0, server.timeout)))
    except (TimeoutError, httpx.TimeoutException):
        raise VoiceError("tts_timeout") from None
    except httpx.HTTPError:
        raise VoiceError("tts_unreachable") from None
    if r.status_code in (401, 403):
        raise VoiceError("tts_auth")
    if r.status_code != 200 or not r.content.startswith(b"RIFF"):
        log.warning("speech server answered %s", r.status_code)  # not the body: it may echo the request
        raise VoiceError("tts_failed")
    return r.content


class Recognizer:
    """faster-whisper, loaded on first use and kept; one transcription at a time."""

    def __init__(self):
        self._model, self._key = None, None
        self._lock = threading.Lock()

    def transcribe(self, pcm: bytes, language: str, model: str, device: str) -> str:
        try:
            import numpy as np
            from faster_whisper import WhisperModel
            from faster_whisper.tokenizer import _LANGUAGE_CODES
        except ImportError:
            raise VoiceError("stt_missing", 503) from None
        with self._lock:
            if self._key != (model, device):
                self._model = None  # free the old one first: memory is tight on small GPUs
                try:
                    self._model = WhisperModel(model, device=device,
                                               compute_type="int8" if device == "cpu" else "int8_float16")
                except Exception as e:  # unknown model, no download, missing CUDA libraries
                    log.warning("cannot load speech recognition model: %s", type(e).__name__)
                    raise VoiceError("stt_failed", 503) from None
                self._key = (model, device)
            samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
            try:
                segments, _ = self._model.transcribe(
                    samples, language=language if language in _LANGUAGE_CODES else None,
                    vad_filter=True, beam_size=1, condition_on_previous_text=False)
                # Whisper invents text over noise ("Thanks for watching"): drop what it isn't sure is speech.
                return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
            except Exception as e:
                log.warning("speech recognition failed: %s", type(e).__name__)
                raise VoiceError("stt_failed") from None
