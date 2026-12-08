"""Committing an utterance: the speculative partial, the reuse of its turn id, and the fresh ASR fallback."""


import asyncio
import time
from typing import Optional

import numpy as np
import torch
from silero_vad import load_silero_vad

from voice import sentences as stt_carry
from voice.asr import _asr_async, _is_trivial_utterance
from voice.sentences import _now_ms
from hearthside.config import logger


class DialogCommit:
    """One utterance, committed once: reuse the running partial, or transcribe the clip anew."""

    async def _do_partial(self, trigger_ms: int):
        """`trigger_ms` is the epoch-ms instant the VAD entered SHORT_PAUSE, sent with the partial."""
        if not self._speech_frames:
            return
        self._asr_seq += 1
        seq = self._asr_seq
        self._active_asr_seq = seq
        audio = np.concatenate(self._speech_frames)
        t0 = time.time()
        text, raw = await _asr_async(audio)
        dt = time.time() - t0
        if seq != self._active_asr_seq:
            logger.info(f"[dlg {self._peer}] partial #{seq} dropped (stale, took {dt:.2f}s)")
            return
        if self._state not in ("SHORT_PAUSE", "SPEAKING"):
            return
        # Noise filter: a too-short recognition neither updates _last_partial nor reaches the brain. In an
        # interrupt it passes, and _send_to_ai replaces it with a noise placeholder ("interrupted, nothing said").
        trivial = _is_trivial_utterance(text)
        is_interrupt = self._my_partial_pending is not None
        if trivial and not is_interrupt:
            logger.info(f"[dlg {self._peer}] partial #{seq} ({dt:.2f}s) trivial, skip AI: {text!r}")
            await self._send({
                "type": "partial",
                "text": text,
                "raw": raw,
                "trivial": True,
                "ts": _now_ms(),
                "trigger_ms": trigger_ms,
                "asr_ms": int(dt * 1000),
            })
            return
        self._last_partial = text
        self._last_partial_raw = raw
        if trivial:
            logger.info(f"[dlg {self._peer}] partial #{seq} ({dt:.2f}s) trivial UNDER INTERRUPT: {text!r} -> noise placeholder")
        else:
            logger.info(f"[dlg {self._peer}] partial #{seq} ({dt:.2f}s): {text!r}")
        await self._send({
            "type": "partial",
            "text": text,
            "raw": raw,
            "ts": _now_ms(),
            "trigger_ms": trigger_ms,
            "asr_ms": int(dt * 1000),
        })
        # the speculative call has the brain generate without committing, so its chunks are dropped
        await self._send_to_ai(text, is_commit=False)

    # A commit repeating the previous one within this many seconds is the same utterance committed twice
    # (a second push-to-talk release: dropped, she must not answer twice).
    DUPLICATE_COMMIT_S = 5.0

    def _duplicate_commit(self, text) -> bool:
        """True when text repeats the previous commit within DUPLICATE_COMMIT_S (lower-cased, without
        punctuation or spaces); otherwise text becomes the previous commit."""
        key = "".join(c for c in (text or "").lower() if c.isalnum())
        now = time.monotonic()
        last = getattr(self, "_last_commit_key", None)
        if key and last is not None and last[0] == key and now - last[1] <= self.DUPLICATE_COMMIT_S:
            logger.info(f"[dlg {self._peer}] commit dropped: the same text was committed {now - last[1]:.1f}s ago: {text!r}")
            return True
        if key:
            self._last_commit_key = (key, now)
        return False

    async def _do_commit(self, cut_ms: Optional[int] = None):
        """Commit: reuse the last partial's turn_id, so the brain's buffered chunks go straight through.
        Fallback: when no partial ran (too short, silent, unrecognised), a fresh ASR sends a new message."""
        if not self._speech_frames:
            return
        await self._await_pending_partial()

        text = self._last_partial
        raw = self._last_partial_raw
        reuse_id = self._current_sent_id
        self._last_commit_text = text or ""

        if text and reuse_id is not None:
            if self._duplicate_commit(text):
                await self._send({"type": "commit", "text": "", "raw": raw, "ts": _now_ms()})
                return
            await self._commit_reused_partial(reuse_id, text, raw, cut_ms)
            return
        await self._commit_fresh_turn(text, raw, cut_ms)

    async def _await_pending_partial(self):
        """Wait for the last partial's ASR (usually done: this is the safety net)."""
        pending = self._pending_partial
        if pending is not None and not pending.done():
            try:
                await pending
            except Exception as error:
                logger.debug(f"[dialog] pending partial failed: {error}")

    async def _commit_reused_partial(self, reuse_id, text, raw, cut_ms):
        """Commit the running partial's own turn: reuse its id and flush its buffered chunks."""
        logger.info(
            f"[dlg {self._peer}] commit (reuse partial id={reuse_id}): {text!r}; "
            f"buffered chunks={len(self._pending_chunks)}"
        )
        self._committed_turn_id = reuse_id
        await self.consume_context(reuse_id)
        await self.brain.send_commit(reuse_id)   # : release the deep of the reused speculative turn
        self._reset_tts_for_new_turn()
        commit_ms = _now_ms()
        await self._send({
            "type": "commit", "text": text, "raw": raw,
            "turn_id": reuse_id, "ts": commit_ms,
        })
        # cleaned, split and sent in arrival order (_handle_committed_event pumps the voice on end and on
        # every sentence, so nothing extra is needed here)
        pending = self._pending_chunks
        self._pending_chunks = []
        for entry in pending:
            await self._handle_committed_event(
                entry["event_type"], reuse_id, entry["data"]
            )

    async def _commit_fresh_turn(self, text, raw, cut_ms):
        """No partial to reuse: transcribe the clip, then commit what it says (if anything)."""
        if not text:
            audio = np.concatenate(self._speech_frames)
            t0 = time.time()
            text, raw = await _asr_async(audio)
            dt = time.time() - t0
            logger.info(f"[dlg {self._peer}] commit (fresh ASR {dt:.2f}s): {text!r}")
            # the fresh ASR goes through the same noise filter as a partial, except in an interrupt
            is_interrupt = self._my_partial_pending is not None
            if _is_trivial_utterance(text) and not is_interrupt:
                logger.info(f"[dlg {self._peer}] commit fresh trivial, skip AI: {text!r}")
                text = ""
            self._last_commit_text = text or ""
            if text and self._duplicate_commit(text):
                text = ""
        if text:
            tid = self._make_turn_id()
            self._committed_turn_id = tid
            self._current_sent_id = tid
            self._pending_chunks = []
            self._reset_tts_for_new_turn()
            commit_ms = _now_ms()
            await self._send({
                "type": "commit", "text": text, "raw": raw,
                "turn_id": tid, "ts": commit_ms,
            })
            text_for_brain = self._maybe_substitute_noise(text)
            if text_for_brain == text and self._carry_text:
                # a force-committed earlier segment rides along (not for noise placeholders).
                text_for_brain = stt_carry.with_carry(self._carry_text, text)
                self._carry_turn_ids.add(tid)
            await self.brain.send_message(text_for_brain, tid, my_partial=self._my_partial_pending)
        else:
            # nothing recognised: do not bother the brain
            await self._send({"type": "commit", "text": "", "raw": raw, "ts": _now_ms()})

    # the placeholder for an interrupt still noise: the brain is told "interrupted, nothing said"
    NOISE_INTERRUPT_PLACEHOLDER = "(Some noise interrupted you.)"

    def _maybe_substitute_noise(self, text: str) -> str:
        """In an interrupt, text that is still noise becomes the placeholder "interrupted, nothing said";
        outside one such a text was already filtered."""
        if self._my_partial_pending and _is_trivial_utterance(text):
            return self.NOISE_INTERRUPT_PLACEHOLDER
        return text

    async def _send_to_ai(self, text: str, is_commit: bool):
        """Send text to the brain under a new turn_id; a partial clears the committed turn and voids
        buffered chunks. _my_partial_pending (the interrupt anchor) rides along until a turn is protected."""
        tid = self._make_turn_id()
        self._current_sent_id = tid
        self._pending_chunks = []
        if is_commit:
            self._committed_turn_id = tid
        else:
            # a new speculative attempt voids the old committed turn, if there is one
            self._committed_turn_id = None
        text_to_send = self._maybe_substitute_noise(text)
        if text_to_send == text and self._carry_text:
            # a force-committed earlier segment rides along (not for noise placeholders).
            text_to_send = stt_carry.with_carry(self._carry_text, text)
            self._carry_turn_ids.add(tid)
        await self.brain.send_message(text_to_send, tid, my_partial=self._my_partial_pending, speculative=not is_commit)


# The voice-activity detector every dialog session shares (Silero VAD, 16 kHz, 512-sample frames).
logger.info("Loading Silero VAD ...")
_vad_load_start = time.time()
vad_model = load_silero_vad()
logger.info(f"Silero VAD loaded in {time.time() - _vad_load_start:.2f}s")


# The audio side of a dialog: 512-sample frames, VAD hysteresis, and when an utterance starts.
class DialogAudio:
    """Turns PCM into utterances: frame-by-frame VAD, pre-speech padding, and the 30 s cap."""

    async def feed_pcm(self, data: bytes):
        """Append raw PCM16 and process it in 512-sample frames."""
        if not data:
            return
        self._leftover.extend(data)
        while len(self._leftover) >= self.FRAME_BYTES:
            raw = bytes(self._leftover[:self.FRAME_BYTES])
            del self._leftover[:self.FRAME_BYTES]
            pcm16 = np.frombuffer(raw, dtype="<i2")
            pcm_f32 = pcm16.astype(np.float32) / 32768.0
            await self._on_frame(pcm_f32)

    async def _on_frame(self, frame: np.ndarray):
        with torch.no_grad():
            prob = vad_model(torch.from_numpy(frame), self.SAMPLE_RATE).item()

        if self._state == "IDLE":
            is_speech = prob >= self.VAD_POS_THRESHOLD
        else:
            is_speech = prob >= self.VAD_NEG_THRESHOLD

        if is_speech:
            if not await self._on_voiced_frame(frame):
                return
            self._silence_frames = 0
            self._speech_frames.append(frame)
        else:
            await self._on_silent_frame(frame)

        await self._enforce_utterance_cap()

    async def _on_voiced_frame(self, frame: np.ndarray) -> bool:
        """One frame with speech in it. False: the interrupt gate is still holding this frame back."""
        if self._state == "IDLE":
            return await self._start_utterance(frame)
        if self._state == "SHORT_PAUSE":
            # he spoke again inside the short pause: the speculative turn is void
            self._state = "SPEAKING"
            self._active_asr_seq = self._asr_seq + 1  # invalidate the partial in flight
            await self._send({"type": "cancel", "ts": _now_ms()})
        elif self._state == "POST_COMMIT":
            await self._resume_after_commit()
        return True

    async def _start_utterance(self, frame: np.ndarray) -> bool:
        """She starts talking from idle: pass the interrupt gate, drop the old turn, pad the head."""
        # While she speaks, a real interrupt must pass the gate: 0.4 s of probe swallows a cough, sustained
        # speech after the lock breaks through (False = the frame has not broken through yet).
        if self._protected and self._is_ai_speaking_now():
            if not self._gate_handle_probe(frame):
                return False
            # The gate passed: compute my_partial (before _reset_tts_for_new_turn clears _tts_playing),
            # then take the normal interrupt path.
            mp = self._compute_my_partial()
            if mp:
                self._my_partial_pending = mp
                logger.info(f"[dlg {self._peer}] interrupt AI (gate passed), my_partial={mp!r}")
        # When the gate passes _probe_frames holds the locked frames plus the current speech, so it
        # must be stashed before _reset_tts_for_new_turn clears it.
        stashed_probe = self._probe_frames
        self._probe_frames = []
        self._interrupt_probe_start_ms = None
        self._state = "SPEAKING"
        now_ms = _now_ms()
        # He speaks: the old turn is void: committed is cleared and the voice queue and inflight are reset,
        # so a late audio_ready of the old turn fails the task_id check and is dropped.
        self._committed_turn_id = None
        self._reset_tts_for_new_turn()
        # he takes over: buffered proactive turns are stale, dropped whole, never read late
        self._buffered_proactive.clear()
        # Pre-speech padding: audio kept while idle goes in front, so a lagging VAD cannot cut the first syllable.
        if self._pre_buffer:
            self._speech_frames.extend(self._pre_buffer)
            self._pre_buffer.clear()
        if stashed_probe:
            self._speech_frames.extend(stashed_probe)
        await self._send({"type": "speech_start", "ts": now_ms})
        return True

    async def _resume_after_commit(self):
        """He talks again after the commit: a continuation before protect, a new turn after it."""
        # Protected and she is already talking: a real new turn / interrupt. Not protected: this continues
        # the utterance — the old AI turn is void but _speech_frames is kept for the next partial's ASR.
        was_protected = self._protected
        if was_protected and self._is_ai_speaking_now():
            # a new turn and a real interrupt: compute my_partial before resetting the audio and voice state
            mp = self._compute_my_partial()
            if mp:
                self._my_partial_pending = mp
                logger.info(f"[dlg {self._peer}] interrupt AI, my_partial={mp!r}")
            self._speech_frames = []
            vad_model.reset_states()
        self._committed_turn_id = None
        self._reset_tts_for_new_turn()
        # he takes over: buffered proactive turns are stale, dropped whole
        self._buffered_proactive.clear()
        # the old turn's buffered and speculative chunks are all void
        self._pending_chunks = []
        self._last_partial = ""
        self._last_partial_raw = ""
        if was_protected and self._pre_buffer:
            self._speech_frames.extend(self._pre_buffer)
        self._pre_buffer.clear()
        self._state = "SPEAKING"
        await self._send({
            "type": "speech_start",
            "ts": _now_ms(),
            "continuation": (not was_protected),
        })

    async def _on_silent_frame(self, frame: np.ndarray):
        """One frame of silence: roll the pre-buffer, then count towards the short and long pauses."""
        if self._state == "IDLE":
            # while idle, keep the last frames for the next speech_start's padding
            self._pre_buffer.append(frame)
            # Silence during the gate probe resets it: only continuous speech breaks through, a
            # stuttering burst does not.
            if self._interrupt_probe_start_ms is not None:
                self._interrupt_probe_start_ms = None
                self._probe_frames = []
        elif self._state == "SPEAKING":
            self._speech_frames.append(frame)
            self._silence_frames += 1
        # redemption: only consecutive silent frames make a short pause (no trigger on word gaps)
            if self._silence_frames >= self.REDEMPTION_FRAMES:
                self._state = "SHORT_PAUSE"
                trigger_ms = _now_ms()
                self._pending_partial = asyncio.create_task(self._do_partial(trigger_ms))
        elif self._state == "SHORT_PAUSE":
            # Keep accumulating audio, silence included: if he speaks again the recording stays continuous.
            self._speech_frames.append(frame)
            self._silence_frames += 1
            if self._silence_frames >= self.long_pause_frames:
                online = self._ai_pipeline_online
                await self._do_commit()
                if online:
                    # Online: the long pause commits (the turn is final), but the audio is not cut:
                    # protect draws the boundary.
                    self._state = "POST_COMMIT"
                else:
                    # offline plain STT: there is no protect to wait for, so reset at once
                    self._reset_utterance()
        elif self._state == "POST_COMMIT":
            # Committed, waiting for protect: silence keeps accumulating so the recording still spans from the
            # last protect to now; it is cleared when protect goes out or a new speech_start starts.
            self._speech_frames.append(frame)
            self._silence_frames += 1

    async def _enforce_utterance_cap(self):
        """A single utterance never grows past MAX_UTTERANCE_SEC: commit it and keep its text."""
        # Committed whatever the state, so the audio cannot grow without bound (a broken brain or voice
        # that never sends protect is one example)
        if not self.utterance_frames * self.FRAME_MS / 1000 > self.MAX_UTTERANCE_SEC:
            return
        logger.warning(f"[dlg {self._peer}] utterance too long, force commit")
        if self._state != "POST_COMMIT":
            if self._state == "SPEAKING":
                # the last partial does not cover speech after the owner resumed: drop it so _do_commit
                # runs fresh ASR over every frame
                self._last_partial = ""
                self._last_partial_raw = ""
            await self._do_commit(cut_ms=_now_ms() if self._state == "SPEAKING" else None)
        # Keep the committed text for the next message unless this turn is protected or its protect is in
        # flight (then it is durable). Offline dictation and noise placeholders are never carried.
        committed_text = self._last_commit_text or self._last_partial
        substituted = bool(self._my_partial_pending) and _is_trivial_utterance(committed_text)
        durable = self._protected or (self._protect_inflight is not None and self._protect_inflight == self._committed_turn_id)
        if self._ai_pipeline_online and not substituted:
            before = self._carry_text
            self._carry_text = stt_carry.note_force_commit(self._carry_text, committed_text, durable)
            if self._carry_text != before:
                if self._committed_turn_id:
                    self._carry_turn_ids.add(self._committed_turn_id)
                logger.info(f"[dlg {self._peer}] carry force-committed text ({len(self._carry_text)} chars)")
        self._reset_utterance()
