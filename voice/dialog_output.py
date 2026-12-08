"""Her voice's pipeline: the sentence queue, one request in flight, the watchdogs and the protect."""


import asyncio
import base64
import re
import uuid
from typing import Optional

from voice import sentences as stt_carry
from voice.sentences import _now_ms
from hearthside.config import logger
from voice.tts import prefix_emotion
from voice.tts import pause_after
from voice.tts import _voice_timeout_ms
from voice.sfx import resolve_sfx
from voice.dialog_input import vad_model


# The "effect item" sentinel of the voice queue: items are (key, value); a spoken line's key
# is an emotion_key, an effect's key is this unique object and its value (name, emotion_key).
_SFX_QUEUE = object()


class DialogTts:
    """Her sentences out loud: serial requests, a sound effect between them, and the first-audio protect."""

    def _surface_tts_pending(self) -> bool:
        """A surface sentence that has not gone out to the page yet: in flight at the TTS, or queued."""
        if (self._tts_inflight or {}).get("kind") == "surface":
            return True
        return any(len(item) > 2 and item[2] == "surface" for item in self._tts_sentence_queue)

    def _surface_last_item(self, kind) -> bool:
        """This surface item is the surface's last audio: the surface stream is closed and no surface
        sentence waits behind it."""
        return (kind == "surface" and self._tts_kind == "deep"
                and not any(len(item) > 2 and item[2] == "surface" for item in self._tts_sentence_queue))

    async def _pump_tts_queue(self):
        """Send the head of the queue while no TTS request is in flight. Strictly serial: the next
        sentence waits for _on_tts_event('audio_ready') or _on_tts_event('error')."""
        if self._tts_inflight is not None:
            return
        if not self._tts_sentence_queue:
            return
        if self._committed_turn_id is None:
            # sentences with no committed turn belong to a void speculative turn: dropped
            self._tts_sentence_queue.clear()
            return
        if not self.voice_output or not self.tts._connected:
            # voice unavailable: clear the queue, keep the text only
            logger.warning(f"[dlg {self._peer}] tts offline, drop {len(self._tts_sentence_queue)} sentences")
            self._tts_sentence_queue.clear()
            return

        item = self._tts_sentence_queue.popleft()
        key, payload = item[0], item[1]
        kind = item[2] if len(item) > 2 else None
        # effect item: no TTS request, dispatch tts_sfx so the page plays the local clip, then continue
        if key is _SFX_QUEUE:
            await self._dispatch_sfx(payload, kind)
            await self._pump_tts_queue()
            return
        await self._request_sentence(key, payload, kind)

    async def _request_sentence(self, emotion_key, sentence, kind):
        """Send one sentence to her voice; its audio comes back through _on_tts_event."""
        # Skip degenerate pieces with nothing readable: some voice requests never return audio_ready and
        # would wedge _tts_inflight for good, swallowing every later inject.
        if not re.search(r"[^\W_]", sentence or ""):   # no letter, digit, CJK or kana = nothing to say
            logger.info(f"[dlg {self._peer}] skip empty/punct-only fragment: {sentence!r}")
            await self._pump_tts_queue()
            return
        # Prefix an English '.' as a start anchor (shorter first-audio wait), after the emotion prefix and
        # only in the text sent to TTS: inflight['sentence'] stays as written.
        tts_text = prefix_emotion(emotion_key, "." + sentence)
        tts_language = self._tts_language()
        idx = self._tts_next_idx
        self._tts_next_idx += 1
        tts_turn_id = f"{self._committed_turn_id}-{idx}"
        task_id = str(uuid.uuid4())
        self._tts_inflight = {
            "task_id": task_id,
            "tts_turn_id": tts_turn_id,
            "idx": idx,
            "text": tts_text,
            "emotion": emotion_key,
            "sentence": sentence,
            "sent_ms": _now_ms(),
            "language": tts_language,
            "kind": kind,
        }
        logger.info(
            f"[dlg {self._peer}] tts request #{idx} turn={tts_turn_id} "
            f"emotion={emotion_key} lang={tts_language or 'default'}: {sentence!r}"
        )
        ok = await self.tts.request(task_id, tts_turn_id, tts_text, language=tts_language)
        if not ok:
            # send failed: treat it as done and move on
            self._tts_inflight = None
            await self._pump_tts_queue()
            return
        asyncio.create_task(
            self._tts_inflight_watchdog(task_id, self._committed_turn_id)
        )
        if not self._tts_first_audio_sent:
            asyncio.create_task(
                self._tts_first_audio_watchdog(task_id, self._committed_turn_id)
            )

    async def _dispatch_sfx(self, payload, kind: Optional[str] = None):
        """Dispatch one effect: a clip from the previous sentence's register, sent as tts_sfx so the page
        plays the local file. It takes an idx but never goes through TTS; no clip, no idx."""
        name, emotion_key = payload
        filename = resolve_sfx(name, emotion_key)
        if not filename:
            logger.info(
                f"[dlg {self._peer}] sfx '{name}' unresolved (emotion={emotion_key}), skip"
            )
            return
        idx = self._tts_next_idx
        self._tts_next_idx += 1
        tts_turn_id = f"{self._committed_turn_id}-{idx}"
        self._tts_sentences_by_idx[idx] = {
            "text": "", "duration": 0.0, "turn_id": tts_turn_id, "is_sfx": True,
        }
        self._tts_pending_play.add(idx)
        logger.info(
            f"[dlg {self._peer}] sfx #{idx} turn={tts_turn_id} {name} -> {filename}"
        )
        await self._send({
            "type": "tts_sfx",
            "turn_id": tts_turn_id,
            "idx": idx,
            "file": filename,
            "kind": kind,                                   # surface | deep, like tts_audio
            "surface_last": self._surface_last_item(kind),
            "pause_after": 0.0,   # an effect is not a sentence: no extra pause after it
        })
        # an effect as first audio also protects the turn (its history is kept)
        if not self._tts_first_audio_sent:
            self._tts_first_audio_sent = True
            asyncio.create_task(self._protect_after_first_audio(self._committed_turn_id))

    async def _on_tts_event(self, event_type: str, data: dict):
        """Dispatch of task_queued / audio_ready / error: the broadcast is claimed by task_id first, then
        compared against committed_turn_id (a turn no longer committed means he interrupted: dropped)."""
        task_id = data.get("task_id")
        tts_turn_id = data.get("turn_id") or ""

        inflight = self._tts_inflight
        if inflight is None or task_id != inflight.get("task_id"):
            return

        if event_type == "task_queued":
            logger.debug(f"[dlg {self._peer}] tts queued: {tts_turn_id}")
            return

        # audio_ready / error consume the inflight request
        self._tts_inflight = None

        # prefix comparison (committed_turn_id is the tts_turn_id without its final -idx)
        brain_turn_id = tts_turn_id.rsplit("-", 1)[0] if "-" in tts_turn_id else tts_turn_id
        is_current = (brain_turn_id == self._committed_turn_id)

        if event_type == "error":
            await self._on_tts_error(inflight, tts_turn_id, brain_turn_id, is_current, data)
            return
        await self._on_tts_audio(inflight, tts_turn_id, brain_turn_id, is_current, data)

    async def _on_tts_error(self, inflight, tts_turn_id, brain_turn_id, is_current, data):
        """A sentence her voice could not say: tell the page, then skip to the next one."""
        err = data.get("error") or "unknown"
        logger.warning(f"[dlg {self._peer}] tts error turn={tts_turn_id}: {err}")
        if is_current:
            await self._send({
                "type": "tts_error",
                "turn_id": tts_turn_id,
                "idx": inflight.get("idx"),
                "error": err,
                "kind": inflight.get("kind"),
                # a failed final surface sentence still closes the surface for the "loading" emote
                "surface_last": self._surface_last_item(inflight.get("kind")),
            })
        # carry on with the next sentence (a bad one is skipped)
        await self._pump_tts_queue()

    async def _on_tts_audio(self, inflight, tts_turn_id, brain_turn_id, is_current, data):
        """One sentence's audio: forward it, mark it pending playback, and ask for the next."""
        if not is_current:
            logger.info(
                f"[dlg {self._peer}] drop stale tts audio: {tts_turn_id} "
                f"(committed={self._committed_turn_id})"
            )
            await self._pump_tts_queue()
            return

        audio = data.get("audio")
        if not isinstance(audio, (bytes, bytearray)):
            logger.warning(f"[dlg {self._peer}] audio_ready without bytes: {type(audio)}")
            await self._pump_tts_queue()
            return

        received_ms = _now_ms()
        duration = data.get("audio_duration", 0)
        audio_b64 = base64.b64encode(bytes(audio)).decode("ascii")
        audio_fmt = data.get("audio_format", "opus")
        latency_ms = received_ms - inflight.get("sent_ms", received_ms)
        logger.info(
            f"[dlg {self._peer}] tts audio #{inflight.get('idx')} turn={tts_turn_id} "
            f"fmt={audio_fmt} dur={duration:.2f}s bytes={len(audio)} latency={latency_ms}ms"
        )
        # Count the audio once delivered/decoded/queued in the browser, not only once playback began.
        idx = inflight.get("idx")
        if idx is not None:
            self._tts_pending_play.add(idx)
            self._tts_sentences_by_idx[idx] = {
                "text": inflight.get("sentence") or "",
                "duration": float(duration) if duration else 0.0,
                "turn_id": tts_turn_id,
            }
        await self._send(self._tts_audio_payload(inflight, tts_turn_id, data, audio_fmt, duration, audio_b64))
        # Send protect 0.4 s after the first audio, to keep the turn's history.
        if not self._tts_first_audio_sent:
            self._tts_first_audio_sent = True
            asyncio.create_task(self._protect_after_first_audio(self._committed_turn_id))

        # serial: the next sentence waits for this one
        await self._pump_tts_queue()

    def _tts_audio_payload(self, inflight, tts_turn_id, data, audio_fmt, duration, audio_b64) -> dict:
        """The tts_audio event the page plays: her display text, its emotion and tier, and the audio itself."""
        return {
            "type": "tts_audio",
            "turn_id": tts_turn_id,
            "idx": inflight.get("idx"),
            # the page shows this text (no emotion prefix): whichever sentence plays is the one shown
            "text": inflight.get("sentence") or data.get("text", ""),
            "emotion": inflight.get("emotion"),
            "kind": inflight.get("kind"),
            "surface_last": self._surface_last_item(inflight.get("kind")),   # the surface's final audio
            # the pause after this sentence (PAUSE_TABLE, sentence emotion × turn language), sent with the clip
            "pause_after": pause_after(inflight.get("emotion"), self._turn_reply_lang),
            "audio_format": audio_fmt,
            "audio_duration": duration,
            "audio_b64": audio_b64,
        }

    async def _protect_after_first_audio(
        self, turn_id_at_request: Optional[str], delay: float = 0.4,
    ):
        """Send protect `delay` seconds after the first audio arrives: 0.4 s normally (the page decodes and
        plays), 0 on the timeout path. If he spoke in between, the brain's next message prunes that turn."""
        if delay > 0:
            await asyncio.sleep(delay)
        if self._committed_turn_id != turn_id_at_request:
            logger.info(
                f"[dlg {self._peer}] skip protect (turn changed): "
                f"was={turn_id_at_request} now={self._committed_turn_id}"
            )
            return
        logger.info(f"[dlg {self._peer}] protect turn {turn_id_at_request}")
        # protecting a turn that holds the carried text makes it durable. Take the carry before the round
        # trip so a continuation partial racing it is not prefixed twice; restore on failure.
        carried = ""
        if turn_id_at_request in self._carry_turn_ids and turn_id_at_request not in self._carry_error_turns:
            carried, self._carry_text = self._carry_text, ""
            self._carry_turn_ids.clear()
            self._carry_error_turns.clear()
        self._protect_inflight = turn_id_at_request
        try:
            acknowledged = await self.brain.send_protect()
        except Exception:
            acknowledged = False
        finally:
            self._protect_inflight = None
        if carried:
            if acknowledged:
                # a later brain error on the same turn puts the text back in front
                self._carry_snapshot = (turn_id_at_request, carried)
            else:
                logger.warning(f"[dlg {self._peer}] protect not acknowledged; carried text kept")
                self._carry_text = stt_carry.with_carry(carried, self._carry_text)
                self._carry_turn_ids.add(turn_id_at_request)
        # protect sent = the audio boundary, and the moment _speech_frames is cleared. _committed_turn_id is
        # left alone: the AI's later chunks (deep_chunk / end) still carry it.
        self._protected = True
        # she spoke this turn, so the previous turn's interrupt anchor no longer matters
        self._my_partial_pending = None
        if self._state == "POST_COMMIT":
            # he never spoke after the commit: back to IDLE, and the pre-buffer rolls again
            self._speech_frames = []
            self._silence_frames = 0
            self._state = "IDLE"
            self._last_partial = ""
            self._last_partial_raw = ""
            self._pending_partial = None
            self._pre_buffer.clear()
            vad_model.reset_states()

    async def _tts_first_audio_watchdog(
        self, task_id: str, turn_id_at_request: Optional[str],
    ):
        """After tts_first_audio_timeout_ms the first audio counts as arrived and the turn is protected, so a
        lost reply cannot leave the session stuck in POST_COMMIT. The sentence stays in flight."""
        first_audio_ms = _voice_timeout_ms("tts_first_audio_timeout_ms", self.TTS_FIRST_AUDIO_TIMEOUT_MS)
        await asyncio.sleep(first_audio_ms / 1000)
        # first audio received, or the request is no longer the inflight one: do nothing
        if self._tts_first_audio_sent:
            return
        inflight = self._tts_inflight
        if inflight is None or inflight.get("task_id") != task_id:
            return
        # protect now; if the turn changed meanwhile, _protect_after_first_audio sees it and skips
        logger.warning(
            f"[dlg {self._peer}] tts first-audio timeout ({first_audio_ms}ms), "
            f"turn={turn_id_at_request} — treat as arrived"
        )
        # Mark the first audio as arrived but keep the sentence in flight: a slow first sentence (the voice
        # shares the GPU) still plays when it arrives; a lost one is skipped by _tts_inflight_watchdog.
        self._tts_first_audio_sent = True
        # protect at once (delay=0): a second was already spent waiting
        asyncio.create_task(
            self._protect_after_first_audio(turn_id_at_request, delay=0.0)
        )

    async def _tts_inflight_watchdog(
        self, task_id: str, turn_id_at_request: Optional[str],
    ):
        """Per-sentence safety net: no audio_ready nor error within TTS_INFLIGHT_TIMEOUT_MS means lost, its
        inflight cleared and the queue drained, so one stuck sentence cannot swallow every later inject."""
        sentence_ms = _voice_timeout_ms("tts_sentence_timeout_ms", self.TTS_INFLIGHT_TIMEOUT_MS)
        await asyncio.sleep(sentence_ms / 1000)
        inflight = self._tts_inflight
        if inflight is None or inflight.get("task_id") != task_id:
            return                       # already consumed by audio_ready / error / reset
        logger.warning(
            f"[dlg {self._peer}] tts inflight timeout ({sentence_ms}ms) "
            f"idx={inflight.get('idx')} turn={turn_id_at_request} — skip, drain queue"
        )
        self._tts_inflight = None
        await self._pump_tts_queue()
