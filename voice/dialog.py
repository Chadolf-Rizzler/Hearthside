"""A dialog session's state: constants, construction, and the per-turn resets."""


import asyncio
import re
from collections import deque
from datetime import datetime
from typing import List, Optional

import numpy as np
from fastapi import WebSocket

from voice.sentences import _now_ms
from voice.dialog_input import DialogAudio
from voice.dialog_brain import DialogBrain
from voice.dialog_input import DialogCommit
from voice.dialog_controls import DialogControls
from voice.dialog_output import DialogTts
from hearthside.config import logger
from voice.dialog_brain import BrainClient
from voice.parser_deep import DeepSpeechExtractor
from voice.parser import SurfaceSpeechExtractor
from voice.sentences import StreamingSplitter
from voice.tts import TTSClient
from voice.dialog_input import vad_model


class DialogState:
    """Everything one WebSocket dialog holds between frames: its audio, her turn, and her voice."""

    SAMPLE_RATE = 16000

    FRAME_SAMPLES = 512            # silero-vad requires exactly 512 samples at 16 kHz

    FRAME_BYTES = FRAME_SAMPLES * 2  # s16le

    FRAME_MS = FRAME_SAMPLES * 1000 / SAMPLE_RATE  # 32ms

    # VAD hysteresis: IDLE switches to SPEAKING at >= POS, only < NEG counts as silence (no flapping).
    VAD_POS_THRESHOLD = 0.60

    VAD_NEG_THRESHOLD = 0.45

    # Redemption: REDEMPTION_FRAMES silent frames needed in a row, so one stray low frame cannot trigger a partial.
    REDEMPTION_FRAMES = 1   # 1 frame ≈ 32 ms; with NEG=0.45 that is stable enough

    LONG_PAUSE_MS = 500     # online: this much silence commits the turn; protect draws the audio boundary

    OFFLINE_PAUSE_MS = 900  # offline (no brain or voice): plain STT, reset after 900 ms

    PRE_SPEECH_PAD_MS = 200 # frames kept while idle, spliced in front so the first syllable is not cut

    MAX_UTTERANCE_SEC = 30

    # Defaults; config/settings.json → app "tts_first_audio_timeout_ms" and "tts_sentence_timeout_ms" override them.
    TTS_FIRST_AUDIO_TIMEOUT_MS = 2000  # no first audio 2 s after the request: treat it as arrived and protect

    TTS_INFLIGHT_TIMEOUT_MS = 10000  # a sentence with no audio_ready/error in 10 s is skipped, so the queue cannot stall

    # Interrupt gate (late confirmation), while she really speaks: a lock phase swallows frames, then an unlock
    # window lets sustained speech through; any silent frame restarts the probe.
    INTERRUPT_GATE_LOCK_MS = 400

    INTERRUPT_GATE_UNLOCK_END_MS = 600

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.voice_output = True
        self._pending_context = ""
        self._context_revision = 0
        self._contexts_sent = {}
        self._peer = f"{ws.client.host}:{ws.client.port}" if ws.client else "?"
        self._init_audio()
        self._init_brain()
        self._init_tts()
        self._init_playback()
        self._init_carry()
        self._init_reply_language()

    def _init_audio(self):
        self._leftover = bytearray()
        self._speech_frames: List[np.ndarray] = []
        self._silence_frames = 0
        self._state = "IDLE"  # IDLE / SPEAKING / SHORT_PAUSE / POST_COMMIT
        self._last_partial = ""
        self._last_partial_raw = ""
        self._asr_seq = 0
        self._active_asr_seq = 0
        self._pending_partial: Optional[asyncio.Task] = None
        # rolling buffer while idle: spliced in front of speech_frames when he starts talking
        pad_frames = max(1, int(self.PRE_SPEECH_PAD_MS / self.FRAME_MS))
        self._pre_buffer: deque = deque(maxlen=pad_frames)
        vad_model.reset_states()

    def _init_brain(self):
        # turn_id is YYYYMMDD-HHMMSS-N, so the brain's history can read the time back from an id.
        self._turn_seq = 0
        # _current_sent_id: id of the last message sent to the brain; _committed_turn_id: the turn the page
        # committed; _pending_chunks: early events for _current_sent_id, kept as this turn's reply.
        self._current_sent_id: Optional[str] = None
        self._committed_turn_id: Optional[str] = None
        self._pending_chunks: List[dict] = []
        self.brain = BrainClient(self)

    def _init_tts(self):
        # The voice link, one sentence at a time: _tts_inflight is the request in flight {task_id, tts_turn_id,
        # idx, text}, _tts_sentence_queue the cut sentences not sent yet, _tts_next_idx the next sentence number.
        self.tts = TTSClient(self)
        # The brain's raw output goes through one streaming extractor per surface and deep path.
        self._surface_extractor = SurfaceSpeechExtractor()
        self._deep_extractor = DeepSpeechExtractor()
        # the splitter feeds the voice short sentences: the first fast, the rest in order
        self._sentence_splitter = StreamingSplitter()
        self._tts_sentence_queue: deque = deque()
        self._tts_inflight: Optional[dict] = None
        # Effects dispatched but not reported finished: they never go through inflight, but count for the drain.
        self._tts_pending_play: set = set()
        self._tts_next_idx = 0
        self._tts_first_audio_sent = False
        # Whether protect went out for the current _committed_turn_id: it, not the 500 ms pause, is the audio
        # boundary. Before it more speech continues the utterance; after it, speaking is a new turn.
        self._protected = False
        # which tier the sentences being queued belong to ('surface' until the surface_done flush, then 'deep')
        self._tts_kind = "surface"

    def _init_playback(self):
        # Playback tracking (the page reports tts_playing / tts_finished) and the interrupt anchor:
        # _tts_playing is the clip playing now, _my_partial_pending the ~4-word anchor of an interrupt.
        self._tts_sentences_by_idx: dict = {}
        self._tts_playing: Optional[dict] = None
        self._tts_last_finished: Optional[dict] = None
        self._my_partial_pending: Optional[str] = None
        # Whether ai_end arrived: with queue, inflight and playback it tells a real interrupt from answering after.
        self._ai_end_received: bool = False
        # whether speech_done was sent for this turn (once per turn, when the audio drained)
        self._speech_done_sent: bool = False
        # Proactive turns (a comment or superchat while she talks) are buffered, not dropped: {turn_id: [event,
        # ...]} waits until the audio drains, then claims the voice; cleared when he speaks.
        self._buffered_proactive: dict = {}
        # Interrupt gate probe: _interrupt_probe_start_ms is the wall clock of the first voiced frame (None when
        # idle), _probe_frames the voiced frames spliced in front when the gate passes.
        self._interrupt_probe_start_ms: Optional[int] = None
        self._probe_frames: List[np.ndarray] = []

    def _init_carry(self):
        # Text of an utterance force-committed at MAX_UTTERANCE_SEC but never protected: prefixed to the next
        # messages to the brain, so a capped monologue keeps its first half; cleared when a turn is protected.
        self._carry_text: str = ""
        self._last_commit_text: str = ""
        self._last_commit_key = None        # (text stripped of case/punctuation/spaces, monotonic time)
        # Turn ids whose message carries the text: protecting one makes it durable, only then is the carry dropped.
        self._carry_turn_ids: set = set()
        # Turns that ended with a brain error never became durable; their protect must not drop the carry.
        self._carry_error_turns: set = set()
        # Turn whose protect is in flight, and the (turn, text) the last acknowledged protect made durable.
        self._protect_inflight: Optional[str] = None
        self._carry_snapshot: Optional[tuple] = None

    def _init_reply_language(self):
        # The turn's reply language (a LANGUAGES code, or None) from begin / surface_done, for every sentence.
        self._turn_reply_lang: Optional[str] = None
        # Whether this turn's surface extractor produced any spoken text (think-mode filler check).
        self._surface_spoke = False

    def _make_turn_id(self) -> str:
        self._turn_seq += 1
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"{ts}-{self._turn_seq}"

    def _reset_tts_for_new_turn(self):
        """Clear the previous turn's voice state; a request in flight cannot be cancelled, its audio is
dropped as stale by the turn_id comparison."""
        self._surface_extractor.reset()
        self._deep_extractor.reset()
        self._sentence_splitter.reset()
        self._tts_sentence_queue.clear()
        self._tts_inflight = None
        self._tts_next_idx = 0
        self._tts_first_audio_sent = False
        self._protected = False
        self._tts_sentences_by_idx = {}
        self._tts_playing = None
        self._tts_last_finished = None
        self._tts_pending_play.clear()
        self._ai_end_received = False
        self._speech_done_sent = False
        # this turn's reply language comes with its own begin / surface_done
        self._turn_reply_lang = None
        self._surface_spoke = False
        self._tts_kind = "surface"
        # a new turn makes a leftover probe meaningless
        self._interrupt_probe_start_ms = None
        self._probe_frames = []

    @property
    def _ai_pipeline_online(self) -> bool:
        """The pipeline is online when the brain is connected; offline, protect/post-commit is inert
        and the session falls back to plain STT (a 900 ms reset)."""
        return self.brain._connected

    @property
    def long_pause_frames(self) -> int:
        ms = self.LONG_PAUSE_MS if self._ai_pipeline_online else self.OFFLINE_PAUSE_MS
        return max(1, int(ms / self.FRAME_MS))

    @property
    def utterance_frames(self) -> int:
        return len(self._speech_frames)

    def _reset_utterance(self):
        self._speech_frames = []
        self._silence_frames = 0
        self._state = "IDLE"
        self._last_partial = ""
        self._last_partial_raw = ""
        self._pending_partial = None
        self._pre_buffer.clear()
        vad_model.reset_states()
        # An abnormal path clears the anchor too, so a stale my_partial never reaches the next turn.
        self._my_partial_pending = None
        self._interrupt_probe_start_ms = None
        self._probe_frames = []

    async def _send(self, obj: dict):
        try:
            await self.ws.send_json(obj)
        except Exception as e:
            logger.debug(f"[dlg {self._peer}] send failed: {e}")


# The one dialog at a time: who is busy.
_dialog_sessions = set()


def _session_busy(session):
    pending = session._pending_partial
    return bool(
        getattr(session, "_connecting", False) or getattr(session, "_input_busy", False)
        or session._state in ("SPEAKING", "SHORT_PAUSE")
        or (pending is not None and not pending.done())
        or (session._committed_turn_id is not None and not session._ai_end_received)
        or session._tts_playing is not None or session._tts_inflight is not None
        or session._tts_sentence_queue or session._tts_pending_play
    )


# Barge-in: is she speaking, may this frame interrupt her, and where did she get to.
class DialogInterrupt:
    """The interrupt gate and the my_partial anchor: about four words of where her voice had got to."""

    _SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
    _KANA_RE = re.compile(r"[\u3040-\u30ff]")

    @staticmethod
    def _effective_chars(text: str) -> List[str]:
        """The characters she really says aloud: the leading 【emotion】 and every character that is not a
        letter, digit or CJK mark are removed."""
        if not text:
            return []
        text = re.sub(r"^\s*【[^】]*】\s*", "", text)
        out: List[str] = []
        for c in text:
            if c.isspace():
                continue
            is_cjk = "\u4e00" <= c <= "\u9fff"
            is_kana = (
                "\u3040" <= c <= "\u309f"
                or "\u30a0" <= c <= "\u30ff"
                or "\u31f0" <= c <= "\u31ff"
                or "\uff66" <= c <= "\uff9f"
            )
            if c.isalnum() or is_cjk or is_kana:
                out.append(c)
        return out

    @staticmethod
    def _english_words(text: str) -> List[str]:
        """The English words of a sentence, so an English my_partial aligns on words (don't / it's and digits
        kept as written)."""
        if not text:
            return []
        text = re.sub(r"^\s*【[^】]*】\s*", "", text)
        return re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", text)

    @classmethod
    def _window_for_text(cls, text: str) -> int:
        """The window size of a my_partial: 6 when the sentence has kana (several make a word), 4 otherwise."""
        return 6 if cls._KANA_RE.search(text or "") else 4

    def _is_ai_speaking_now(self) -> bool:
        """Whether she is speaking right now (a clip playing, queued, in flight, or no ai_end yet): it tells a
        real interrupt from him answering after she finished."""
        if self._tts_playing is not None:
            return True
        if self._tts_inflight is not None:
            return True
        if self._tts_sentence_queue:
            return True
        if self._tts_pending_play:
            return True
        if not self._ai_end_received:
            return True
        return False

    def _gate_handle_probe(self, frame: np.ndarray) -> bool:
        """The real-interrupt gate: the probe starts at the first voiced frame while she speaks. True means
        this frame breaks through; the lock swallows frames, the unlock window lets one through, then it restarts."""
        now = _now_ms()
        start = self._interrupt_probe_start_ms
        if start is None:
            self._interrupt_probe_start_ms = now
            self._probe_frames = [frame]
            return False
        elapsed = now - start
        if elapsed < self.INTERRUPT_GATE_LOCK_MS:
            self._probe_frames.append(frame)
            return False
        if elapsed <= self.INTERRUPT_GATE_UNLOCK_END_MS:
            # the caller appends this frame to speech_frames, so it is not added here
            return True
        self._interrupt_probe_start_ms = now
        self._probe_frames = [frame]
        return False

    @classmethod
    def _tokenize_for_my_partial(cls, text: str):
        """(tokens, joiner) for a sentence's script: Han/kana splits into characters, other text into words."""
        if cls._SCRIPT_RE.search(text or ""):
            return cls._effective_chars(text), ""
        return cls._english_words(text), " "

    def _compute_my_partial(self) -> Optional[str]:
        """At an interrupt, about four words around where she is in the playing sentence (6 tokens with kana);
        with nothing playing, the end of the last finished sentence."""
        playing = self._tts_playing
        if playing and playing.get("duration", 0) > 0:
            text = playing.get("text") or ""
            tokens, joiner = self._tokenize_for_my_partial(text)
            if tokens:
                n_window = self._window_for_text(text)
                elapsed = (_now_ms() - playing["start_ms"]) / 1000.0
                ratio = max(0.0, min(1.0, elapsed / playing["duration"]))
                k = int(round(ratio * len(tokens)))
                start = max(0, k - n_window)
                snippet = tokens[start:k]
                if len(snippet) < n_window:
                    # not enough before it: take from after, or the whole sentence
                    end = min(len(tokens), start + n_window)
                    snippet = tokens[start:end]
                if len(snippet) < n_window:
                    snippet = tokens
                return joiner.join(snippet)
        last = self._tts_last_finished
        if last:
            text = last.get("text") or ""
            tokens, joiner = self._tokenize_for_my_partial(text)
            if tokens:
                n_window = self._window_for_text(text)
                tail = tokens[-n_window:] if len(tokens) >= n_window else tokens
                return joiner.join(tail)
        return None


class DialogSession(DialogState, DialogAudio, DialogCommit, DialogBrain, DialogTts, DialogInterrupt,
                    DialogControls):
    """One WebSocket dialog's state machine: page frames in (PCM16 binary, JSON control), speech events out
    (speech_start, partial, cancel, commit, ai_*, tts_audio, tts_sfx, tts_error)."""
