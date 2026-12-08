"""The page's own messages and the controls the gateway asks for: text, stop, unlock, brain lost."""


from voice import sentences as stt_carry
from voice.sentences import _now_ms
from hearthside.config import logger


class DialogControls:
    """What the page sends (playback acks, typed text) and what stops her."""

    async def on_frontend_tts_playing(self, data: dict):
        """The page says a clip really started. Its idx gives the text and duration from
        _tts_sentences_by_idx; the start timestamp is kept so an interrupt can estimate the position."""
        turn_id = data.get("turn_id") or ""
        idx = data.get("idx")
        brain_tid = turn_id.rsplit("-", 1)[0] if "-" in turn_id else turn_id
        if brain_tid != self._committed_turn_id:
            return
        info = self._tts_sentences_by_idx.get(idx)
        if not info:
            return
        start_ms = _now_ms()
        self._tts_playing = {
            "idx": idx,
            "text": info.get("text") or "",
            "duration": info.get("duration", 0.0),
            "start_ms": start_ms,
            "is_sfx": info.get("is_sfx", False),
        }

    async def _maybe_send_speech_done(self):
        """Once this turn's audio is drained (ai_end, empty queue, nothing in flight or playing), send
        speech_done once: the brain may continue the reply after a breath, claiming the voice."""
        if self._speech_done_sent:
            return
        if self._committed_turn_id is None or not self._ai_end_received:
            return
        if (self._tts_sentence_queue
                or self._tts_inflight is not None
                or self._tts_playing is not None
                or self._tts_pending_play):
            return
        self._speech_done_sent = True
        logger.info(f"[dlg {self._peer}] speech_done turn {self._committed_turn_id}")
        await self.brain.send_speech_done(self._committed_turn_id)
        # this turn's audio has drained: a buffered proactive turn can come out and claim the voice now
        await self._maybe_fire_buffered_proactive()

    async def _maybe_fire_buffered_proactive(self):
        """Release the first buffered proactive turn (a comment or SC triggered while she talked): claim it
        as the committed turn, reset the voice state and replay its begin…end events."""
        if not self._buffered_proactive:
            return
        # still busy (an extreme race): wait for the next drain
        if (self._tts_sentence_queue
                or self._tts_inflight is not None
                or self._tts_playing is not None
                or self._tts_pending_play):
            return
        turn_id = next(iter(self._buffered_proactive))
        events = self._buffered_proactive.pop(turn_id)
        logger.info(f"[dlg {self._peer}] fire buffered proactive turn tid={turn_id}")
        self._committed_turn_id = turn_id
        self._current_sent_id = None
        self._pending_chunks = []
        self._reset_tts_for_new_turn()
        for ev in events:
            await self._handle_committed_event(ev["event_type"], turn_id, ev["data"])

    async def on_frontend_tts_finished(self, data: dict):
        """The page says a clip finished."""
        turn_id = data.get("turn_id") or ""
        idx = data.get("idx")
        brain_tid = turn_id.rsplit("-", 1)[0] if "-" in turn_id else turn_id
        if brain_tid != self._committed_turn_id:
            return
        self._tts_pending_play.discard(idx)
        if self._tts_playing and self._tts_playing.get("idx") == idx:
            # an effect has no text, so it must not overwrite the interrupt anchor: the end of the real
            # line before it stays, and an interrupt while the effect plays still lands on real speech
            if not self._tts_playing.get("is_sfx"):
                self._tts_last_finished = {
                    "idx": idx,
                    "text": self._tts_playing.get("text"),
                    "duration": self._tts_playing.get("duration"),
                }
            self._tts_playing = None
        # once this clip ends and the whole turn drained, tell the brain (it may continue the reply)
        await self._maybe_send_speech_done()

    async def on_text(self, data: dict):
        text = str(data.get("text") or "").strip()
        if not text:
            return
        if len(text) > 12000:
            await self._send({"type": "ai_error", "message": "Message exceeds 12,000 characters."})
            return
        if not self.brain._connected:
            await self._send({"type": "ai_error", "message": "Brain disconnected. Reconnect the chat."})
            return
        speaking = self._is_ai_speaking_now()
        partial = self._compute_my_partial() if speaking else None
        if self._pending_partial and not self._pending_partial.done():
            self._pending_partial.cancel()
        self._asr_seq += 1
        self._active_asr_seq = self._asr_seq
        self._reset_utterance()
        self._leftover.clear()
        self._reset_tts_for_new_turn()
        self._buffered_proactive.clear()
        self._my_partial_pending = partial
        tid = self._make_turn_id()
        self._committed_turn_id = self._current_sent_id = tid
        self._pending_chunks = []
        commit_ms = _now_ms()
        await self._send({"type": "commit", "text": text, "raw": text,
                          "turn_id": tid, "ts": commit_ms, "input": data.get("type", "text")})
        text_for_brain = text
        if data.get("type") != "inject" and self._carry_text:
            # a typed message is the next turn too; the carry is dictation
            text_for_brain = stt_carry.with_carry(self._carry_text, text)
            self._carry_turn_ids.add(tid)
        await self.brain.send_message(text_for_brain, tid, my_partial=partial,
                                     deep_only=(data.get("type") == "inject"))

    async def consume_context(self, turn_id):
        sent = self._contexts_sent.pop(turn_id, None)
        if sent and sent[0] == self._context_revision and sent[1]:
            self._pending_context = ""
            await self._send({"type": "context_status", "queued": False, "turn_id": turn_id})

    async def queue_context(self, data):
        text = str(data.get("text") or "").strip()
        if len(text) > 12000:
            await self._send({"type": "ai_error", "message": "Context exceeds 12,000 characters."})
            return
        self._context_revision += 1
        self._pending_context = text
        await self._send({"type": "context_status", "queued": bool(text)})

    async def force_stop(self):
        """A stop from outside commits an utterance still in progress (SPEAKING / SHORT_PAUSE); one already
        committed waits for her protect, since committing it again made her answer twice."""
        if self._speech_frames and self._state in ("SPEAKING", "SHORT_PAUSE"):
            await self._do_commit(cut_ms=_now_ms() if self._state == "SPEAKING" else None)
        self._reset_utterance()

    async def stop_her(self):
        """Unlock : the brain stopped her turn; end it here as well and stop her audio on the page, so no
        stale turn or clip keeps a control refusing ("busy" until the page was reloaded)."""
        turn_id = self._committed_turn_id
        ended = turn_id is not None and not self._ai_end_received
        self._ai_end_received = True
        self._tts_sentence_queue.clear()
        self._tts_inflight = None            # a clip still coming back from the TTS is dropped (task id mismatch)
        self._tts_playing = None
        self._tts_pending_play.clear()
        await self._send({"type": "stop_audio"})
        if ended:
            await self._send({"type": "ai_end", "turn_id": turn_id})

    async def _brain_lost(self):
        """The brain's connection dropped mid-turn: end it here, so the page stops waiting and the busy check
        stops counting it. What she said so far still plays."""
        turn_id = self._committed_turn_id
        if turn_id is None or self._ai_end_received:
            return
        self._ai_end_received = True
        await self._send({"type": "ai_error", "turn_id": turn_id,
                          "message": "Her brain stopped while answering (a crash or a restart). Say it again in a moment."})
        await self._send({"type": "ai_end", "turn_id": turn_id})
