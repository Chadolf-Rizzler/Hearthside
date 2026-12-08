"""The Socket.IO link to her voice server: one sentence out, one audio back."""


from typing import TYPE_CHECKING, Optional, Tuple

import socketio

from contract import emotions
from contract.emotions import DEFAULT_EMOTION
from voice import adapter as voice_adapter
from hearthside import config as app_config
from hearthside import paths
from hearthside.config import logger
from hearthside.config import TTS_AUDIO_FORMAT, TTS_URL, tts_character


if TYPE_CHECKING:         # the session calls in; importing it here would be a cycle
    from voice.dialog import DialogSession

class TTSClient:
    """Socket.IO client for the voice server (turn mode): one emit('tts_request_gateway') answers one
    audio_ready or error. Every event is filtered by task_id / turn_id, since the load balancer broadcasts."""

    def __init__(self, session: "DialogSession"):
        self.session = session
        self.url = TTS_URL
        self.sio = socketio.AsyncClient(
            reconnection=True, reconnection_attempts=0,
            logger=False, engineio_logger=False,
        )
        self._connected = False
        self._register_handlers()

    async def connect(self):
        try:
            await self.sio.connect(self.url, transports=["websocket"])
            self._connected = True
            logger.info(f"[tts] connected to {self.url}")
        except Exception as e:
            logger.warning(f"[tts] connect failed ({self.url}): {e}")
            self._connected = False

    async def disconnect(self):
        try:
            if self._connected:
                await self.sio.disconnect()
        except Exception as error:
            logger.debug(f"[tts] disconnect ignored: {error}")
        self._connected = False

    async def request(
        self, task_id: str, tts_turn_id: str, text: str,
        language: Optional[str] = None,
    ) -> bool:
        """Send a TTS request; `language` is a LANGUAGES name, None lets the voice use its character
        default. Returns whether it went out."""
        if not self._connected:
            logger.debug(f"[tts] skip emit (not connected), turn={tts_turn_id}")
            return False
        try:
            payload: dict = {
                "task_id": task_id,
                "turn_id": tts_turn_id,
                "text": text,
                "character_id": tts_character({}),      # empty: the voice pack in data/voice/
                "audio_format": TTS_AUDIO_FORMAT,
            }
            if language:
                payload["language"] = language
            va_enabled, va_voice, va_map = voice_adapter.live_state()
            if va_enabled:
                # Old-voice path: the leading V2 tag becomes a V1 id and the speaker is swapped; the V2
                # `emotion` reported to the browser/avatar stays untouched.
                payload["text"] = voice_adapter.remap_leading_tag(payload["text"], va_map)
                payload["character_id"] = va_voice
            await self.sio.emit("tts_request_gateway", payload)
            return True
        except Exception as e:
            logger.warning(f"[tts] emit failed: {e}")
            return False

    def _register_handlers(self):
        sio = self.sio

        @sio.event
        async def connect():
            self._connected = True

        @sio.event
        async def disconnect():
            self._connected = False
            logger.info("[tts] disconnected")

        @sio.on("task_queued")
        async def on_queued(data=None):
            await self.session._on_tts_event("task_queued", data or {})

        @sio.on("audio_ready")
        async def on_audio(data=None):
            await self.session._on_tts_event("audio_ready", data or {})

        @sio.on("error")
        async def on_err(data=None):
            await self.session._on_tts_event("error", data or {})


# TTS emotion keys: the suffixes that really exist per register (the contract keeps them ordered).
EMOTION_SETS = {register: set(suffixes) for register, suffixes in emotions.EMOTION_SETS.items()}

# fallback when the character has no emotion tag or the tag is unknown
FALLBACK = DEFAULT_EMOTION

_DEFAULT_REGISTER = "casual"


def prefix_emotion(emotion_key: Optional[str], text: str) -> str:
    """Prefix a line with its emotion; an empty emotion_key adds nothing (the voice then falls back
    on its own)."""
    if not emotion_key:
        return text
    return f"【{emotion_key}】{text}"


# The pause after each spoken sentence, by actual emotion × language (Chinese, Japanese, English).
_LANG_INDEX = {"zh": 0, "yue": 0, "ja": 1}
_DEFAULT_COLUMN = 2

DEFAULT_PAUSE = 0.2

# emotion -> (Chinese, Japanese, English) pause in seconds, grouped by register, 69 in all.
PAUSE_TABLE = {
    # polite (11)
    "polite_neutral":     (0.2, 0.2, 0.2),
    "polite_smile":       (0.2, 0.2, 0.2),
    "polite_happy":       (0.2, 0.2, 0.2),
    "polite_caring":      (0.2, 0.2, 0.2),
    "polite_sad":         (0.2, 0.2, 0.2),
    "polite_worried":     (0.2, 0.2, 0.2),
    "polite_cold":        (0.2, 0.2, 0.2),
    "polite_angry":       (0.2, 0.2, 0.2),
    "polite_embarrassed": (0.2, 0.2, 0.2),
    "polite_surprise":    (0.2, 0.2, 0.2),
    "polite_fear":        (0.2, 0.2, 0.2),

    # casual (19)
    "casual_neutral":     (0.2, 0.2, 0.2),
    "casual_smile":       (0.2, 0.2, 0.2),
    "casual_happy":       (0.2, 0.2, 0.2),
    "casual_very_happy":  (0.2, 0.2, 0.2),
    "casual_playful":     (0.2, 0.2, 0.2),
    "casual_laughing":    (0.2, 0.2, 0.2),
    "casual_relieved":    (0.2, 0.2, 0.2),
    "casual_shy":         (0.2, 0.2, 0.2),
    "casual_embarrassed": (0.2, 0.2, 0.2),
    "casual_mumbling":    (0.2, 0.2, 0.2),
    "casual_jealous":     (0.2, 0.2, 0.2),
    "casual_caring":      (0.2, 0.2, 0.2),
    "casual_surprise":    (0.2, 0.2, 0.2),
    "casual_angry":       (0.2, 0.2, 0.2),
    "casual_frustrated":  (0.2, 0.2, 0.2),
    "casual_sad":         (0.2, 0.2, 0.2),
    "casual_tired":       (0.2, 0.2, 0.2),
    "casual_fear":        (0.2, 0.2, 0.2),
    "casual_worried":     (0.2, 0.2, 0.2),

    # serious (11)
    "serious_neutral":      (0.2, 0.2, 0.2),
    "serious_cold":         (0.2, 0.2, 0.2),
    "serious_disappointed": (0.2, 0.2, 0.2),
    "serious_surprise":     (0.2, 0.2, 0.2),
    "serious_angry":        (0.2, 0.2, 0.2),
    "serious_very_angry":   (0.2, 0.2, 0.2),
    "serious_protective":   (0.2, 0.2, 0.2),
    "serious_worried":      (0.2, 0.2, 0.2),
    "serious_anxious":      (0.2, 0.2, 0.2),
    "serious_sad":          (0.2, 0.2, 0.2),
    "serious_fear":         (0.2, 0.2, 0.2),

    # intimate (18)
    "intimate_neutral":     (0.2, 0.2, 0.2),
    "intimate_happy":       (0.2, 0.2, 0.2),
    "intimate_very_happy":  (0.2, 0.2, 0.2),
    "intimate_smile":       (0.2, 0.2, 0.2),
    "intimate_playful":     (0.2, 0.2, 0.2),
    "intimate_shy":         (0.2, 0.2, 0.2),
    "intimate_very_shy":    (0.2, 0.2, 0.2),
    "intimate_caring":      (0.2, 0.2, 0.2),
    "intimate_very_caring": (0.2, 0.2, 0.2),
    "intimate_jealous":     (0.2, 0.2, 0.2),
    "intimate_mumbling":    (0.2, 0.2, 0.2),
    "intimate_relieved":    (0.2, 0.2, 0.2),
    "intimate_tearful":     (0.2, 0.2, 0.2),
    "intimate_sad":         (0.2, 0.2, 0.2),
    "intimate_very_sad":    (0.2, 0.2, 0.2),
    "intimate_sleepy":      (0.2, 0.2, 0.2),
    "intimate_tired":       (0.2, 0.2, 0.2),
    "intimate_worried":     (0.2, 0.2, 0.2),

    # whisper (10)
    "whisper_neutral":  (0.2, 0.2, 0.2),
    "whisper_happy":    (0.2, 0.2, 0.2),
    "whisper_smile":    (0.2, 0.2, 0.2),
    "whisper_caring":   (0.2, 0.2, 0.2),
    "whisper_relieved": (0.2, 0.2, 0.2),
    "whisper_shy":      (0.2, 0.2, 0.2),
    "whisper_sad":      (0.2, 0.2, 0.2),
    "whisper_worried":  (0.2, 0.2, 0.2),
    "whisper_tearful":  (0.2, 0.2, 0.2),
    "whisper_sleepy":   (0.2, 0.2, 0.2),
}


def pause_after(emotion_key: str, lang: Optional[str]) -> float:
    """The pause after one sentence, from its emotion and the turn's language code; an unknown emotion
    gives the default, a language with no column uses the English one."""
    row: Tuple[float, float, float] = PAUSE_TABLE.get(emotion_key or "")
    if not row:
        return DEFAULT_PAUSE
    return row[_LANG_INDEX.get(lang or "", _DEFAULT_COLUMN)]


# How long her voice may take, from settings.json "app"; the defaults apply when it has no usable value
# (DialogState keeps the same two numbers as class attributes).
TTS_FIRST_AUDIO_TIMEOUT_MS = 2000
TTS_SENTENCE_TIMEOUT_MS = 10000

# settings.json "app": the first-audio timeout (the sentence still plays when it arrives) and the
# per-sentence timeout (then the sentence is skipped); re-read when the file changes.


VOICE_TIMEOUT_RANGE_MS = (500, 60000)


_voice_timeouts = {"mtime": None, "values": {}}


def _voice_timeout_ms(key, default):
    """The timeout from settings.json "app", or the default when it is missing or out of range. The
    first-audio timeout never exceeds the sentence timeout: past it the sentence is already skipped."""
    try:
        mtime = app_config.settings_mtime(paths.ROOT)
        if mtime != _voice_timeouts["mtime"]:
            _voice_timeouts["values"] = app_config.read_section("app", paths.ROOT) or {}
            _voice_timeouts["mtime"] = mtime
    except (OSError, ValueError):
        _voice_timeouts["values"], _voice_timeouts["mtime"] = {}, None
    low, high = VOICE_TIMEOUT_RANGE_MS

    def read(name, fallback):
        value = _voice_timeouts["values"].get(name)
        if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
            return value
        return fallback

    value = read(key, default)
    if key == "tts_first_audio_timeout_ms":
        value = min(value, read("tts_sentence_timeout_ms", TTS_SENTENCE_TIMEOUT_MS))
    return value
