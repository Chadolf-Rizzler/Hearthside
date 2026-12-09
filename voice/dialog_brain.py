"""Her reply as it arrives: speech extraction, sentence splitting, and the events the page shows."""


from typing import Optional, TYPE_CHECKING

import socketio

from contract.emotions import LANG_TO_TTS
from voice import sentences as stt_carry
from voice.dialog_output import _SFX_QUEUE
from hearthside.config import LANGUAGES
from hearthside.config import logger
from hearthside.config import BRAIN_URL
from voice.sfx import parse_sfx_delta


class DialogBrain:
    """Brain events to her speech: surface first, then deep, each sentence queued for her voice."""

    async def _emit_speech_parts(
        self, kind: str, turn_id: str, parts,
    ) -> bool:
        """The extractor's [(emotion_key, delta), ...] pieces: each delta goes to the page, then into the
        splitter, and every cut sentence is queued under the tone in force (a "\\n" delta flushes the residue)."""
        produced = False
        for emotion_key, delta in parts:
            if not delta:
                continue
            # Sound-effect sentinel: split at the tag (pushing out the half sentence before it), then queue
            # the effect as its own item (not spoken, not displayed).
            sfx_name = parse_sfx_delta(delta)
            if sfx_name is not None:
                for s in self._sentence_splitter.flush():
                    self._tts_sentence_queue.append((emotion_key, s, self._tts_kind))
                self._tts_sentence_queue.append((_SFX_QUEUE, (sfx_name, emotion_key), self._tts_kind))
                produced = True
                continue
            await self._send({
                "type": f"ai_{kind}_chunk",
                "turn_id": turn_id,
                "text": delta,
                "emotion": emotion_key,
            })
            if kind == "surface" and delta.strip():
                self._surface_spoke = True
            sentences = self._sentence_splitter.feed(delta)
            if sentences:
                for s in sentences:
                    self._tts_sentence_queue.append((emotion_key, s, self._tts_kind))
                produced = True
            if delta == "\n":
                # segment-closed sentinel: force this segment's residue below min_len onto the current tone
                residue = self._sentence_splitter.flush()
                if residue:
                    for s in residue:
                        self._tts_sentence_queue.append((emotion_key, s, self._tts_kind))
                    produced = True
        return produced

    def _flush_splitter_with_tone(self, tone_key) -> bool:
        """Flush the splitter unconditionally; the residue is queued under the given tone."""
        residue = self._sentence_splitter.flush()
        if not residue:
            return False
        for s in residue:
            self._tts_sentence_queue.append((tone_key, s, self._tts_kind))
        return True

    async def _handle_committed_event(self, event_type: str, turn_id: str, data: dict):
        """The brain's events for a committed turn: chunks stream a delta to the page and the splitter, done
        flushes that extractor, end drains and pumps the voice; anything else (begin, error) is passed through."""
        self._note_turn_carry(event_type, turn_id)
        if event_type == "surface_chunk":
            await self._on_surface_chunk(turn_id, data)
            return
        if event_type == "deep_chunk":
            await self._on_deep_chunk(turn_id, data)
            return
        if event_type == "surface_done":
            await self._on_surface_done(turn_id, data)
            return
        if event_type == "deep_done":
            await self._on_deep_done(turn_id, data)
            return
        if event_type == "end":
            await self._on_turn_end(turn_id, data)
            return
        if event_type == "begin":
            self._note_reply_lang(data)
        await self._send({**data, "type": f"ai_{event_type}"})

    def _note_turn_carry(self, event_type: str, turn_id: str):
        """A brain error discards that turn: its carried text is kept, and restored when protected."""
        if event_type == "error":
            self._carry_error_turns.add(turn_id)
            if self._carry_snapshot and self._carry_snapshot[0] == turn_id:
                self._carry_text = stt_carry.with_carry(self._carry_snapshot[1], self._carry_text)
                self._carry_snapshot = None
                logger.info(f"[dlg {self._peer}] brain error after protect; carried text restored")
        elif event_type == "end" and self._carry_snapshot and self._carry_snapshot[0] == turn_id and turn_id not in self._carry_error_turns:
            self._carry_snapshot = None

    async def _on_surface_chunk(self, turn_id, data):
        parts = self._surface_extractor.feed(data.get("text", "") or "")
        if await self._emit_speech_parts("surface", turn_id, parts):
            await self._pump_tts_queue()

    async def _on_deep_chunk(self, turn_id, data):
        self._tts_kind = "deep"
        parts = self._deep_extractor.feed(data.get("text", "") or "")
        if await self._emit_speech_parts("deep", turn_id, parts):
            await self._pump_tts_queue()

    async def _on_surface_done(self, turn_id, data):
        tail = self._surface_extractor.flush()
        produced = await self._emit_speech_parts("surface", turn_id, tail)
        # surface is over: flush the splitter unconditionally so its residue keeps the surface tone
        if self._flush_splitter_with_tone(
            self._surface_extractor.current_emotion_key
        ):
            produced = True
        # every sentence queued from here on is the deep's (surface and deep are sequential)
        self._tts_kind = "deep"
        if produced:
            await self._pump_tts_queue()
        self._note_reply_lang(data)
        self._arm_deep_blurt(data)
        payload = dict(data)
        # the "loading" emote: True when no surface audio is still to come (all sent, none, or TTS off)
        payload["surface_tts_done"] = not self._surface_tts_pending()
        await self._send({**payload, "type": "ai_surface_done"})

    async def _on_deep_done(self, turn_id, data):
        self._tts_kind = "deep"
        tail = self._deep_extractor.flush()
        produced = await self._emit_speech_parts("deep", turn_id, tail)
        # normally each segment's `\n` sentinel already flushed; this is the safety net
        if self._flush_splitter_with_tone(
            self._deep_extractor.current_emotion_key
        ):
            produced = True
        if produced:
            await self._pump_tts_queue()
        await self._send({**data, "type": "ai_deep_done"})

    async def _on_turn_end(self, turn_id, data):
        """The brain's end: flush whatever is left, protect the turn, then drain her audio."""
        s_tail = self._surface_extractor.flush()
        if s_tail:
            await self._emit_speech_parts("surface", turn_id, s_tail)
        d_tail = self._deep_extractor.flush()
        if d_tail:
            await self._emit_speech_parts("deep", turn_id, d_tail)
        # splitter residue: use the tone known so far (surface first, else the deep's last segment)
        residue = self._sentence_splitter.flush()
        if residue:
            residue_key = (
                self._surface_extractor.current_emotion_key
                or self._deep_extractor.current_emotion_key
            )
            for s in residue:
                self._tts_sentence_queue.append((residue_key, s, self._tts_kind))
        self._ai_end_received = True
        # Text displayed in the standalone UI must survive the next turn even
        # with voice disabled or unavailable. Await the brain's acknowledgement.
        if not self._protected:
            await self._protect_after_first_audio(turn_id, delay=0)
        await self._send({**data, "type": "ai_end"})
        await self._pump_tts_queue()
        # if the audio already finished before ai_end (a fast deep, a short clip), check for a drain
        await self._maybe_send_speech_done()

    def _note_reply_lang(self, data: dict) -> None:
        """begin / surface_done carry the brain's reply_lang for this turn."""
        if not isinstance(data, dict) or "reply_lang" not in data:
            return
        lang = data.get("reply_lang")
        self._turn_reply_lang = lang if lang in LANGUAGES else None

    def _tts_language(self) -> Optional[str]:
        """The TTS `language` for every sentence of the turn: its reply language."""
        return LANG_TO_TTS[self._turn_reply_lang] if self._turn_reply_lang else None

    def _arm_deep_blurt(self, data: dict) -> None:
        """surface_done: when the deep continues after a spoken surface reply, hand that reply to the
        deep extractor so its first segment does not say it twice (the brain passes the same blurt)."""
        mode = str(data.get("mode") or "")
        reply = data.get("reply")
        if not isinstance(reply, str):
            reply = getattr(self._surface_extractor, "reply_text", "") or ""
        reply = reply.strip()
        if mode == "think" and reply:
            # think-mode filler is spoken like a say reply
            logger.info(f"[dlg {self._peer}] think-mode filler spoken={self._surface_spoke}: {reply[:40]!r}")
        if mode not in ("say+think", "think") or not reply:
            return
        set_blurt = getattr(self._deep_extractor, "set_blurt", None)
        if set_blurt is not None and set_blurt(reply) is False:
            logger.info(f"[dlg {self._peer}] deep already speaking; blurt dedupe skipped")

    async def _on_ai_event(self, event_type: str, data: dict):
        """Dispatch of an event the brain pushes back: the committed turn_id is forwarded, a _current_sent_id
        one is buffered raw (cleaned at commit), anything else is a stale turn, dropped."""
        turn_id = data.get("turn_id") if isinstance(data, dict) else None
        if turn_id is None:
            await self._on_untracked_event(event_type, data)
            return

        if event_type == "superseded":
            # a newer message dropped this turn (most recent wins): the page may show it or let it go
            await self._send({"type": "ai_superseded", "turn_id": turn_id,
                              "reason": (data or {}).get("reason") or "superseded"})
            return

        if turn_id == self._committed_turn_id:
            await self._handle_committed_event(event_type, turn_id, data)
            return

        if turn_id == self._current_sent_id:
            # a speculative turn's chunks arrive early: buffer the raw events, cleaned at _do_commit
            self._pending_chunks.append({"event_type": event_type, "data": data})
            return

        # A proactive turn already buffered (audio busy at begin): keep its deep_chunk/deep_done/end in
        # the same buffer, replayed whole after the drain (_maybe_fire_buffered_proactive).
        if turn_id in self._buffered_proactive:
            self._buffered_proactive[turn_id].append(
                {"event_type": event_type, "data": data}
            )
            return

        # A turn the brain started itself (the reflection tier's speak or inject) matches neither committed
        # nor current; a `proactive` begin is adopted, else its chunks would be dropped and the deep unheard.
        if event_type == "begin" and isinstance(data, dict) and data.get("proactive"):
            await self._adopt_proactive_turn(turn_id, data)
            return

        # a stale turn (pruned by a newer partial)
        logger.debug(
            f"[dlg {self._peer}] drop stale {event_type} "
            f"(tid={turn_id}, current={self._current_sent_id}, "
            f"committed={self._committed_turn_id})"
        )

    async def _on_untracked_event(self, event_type: str, data):
        """A global error (no turn id yet) is passed on; anything else without one is dropped."""
        if event_type == "error":
            await self._send({**(data or {}), "type": "ai_error"})
            logger.warning(f"[dlg {self._peer}] AI error (no turn_id): {data}")
        else:
            logger.warning(
                f"[dlg {self._peer}] AI {event_type} came without a turn_id: dropped"
            )

    async def _adopt_proactive_turn(self, turn_id: str, data: dict):
        """Take a turn the brain started on its own (a reflection) as this round, or buffer it."""
        # Race guard: step aside only when audio is really playing, in flight or queued. _is_ai_speaking_now
        # cannot be used here: it also reports "speaking" before any ai_end and would block a real turn.
        if (self._tts_playing is not None or self._tts_inflight is not None
                or self._tts_sentence_queue):
            # Audio busy: buffer the events and claim the voice once it drains, so a comment triggered
            # while she talks is read after that sentence, not only written to history.
            logger.info(
                f"[dlg {self._peer}] buffer proactive begin (audio busy), tid={turn_id}"
            )
            self._buffered_proactive[turn_id] = [
                {"event_type": "begin", "data": data}
            ]
            return
        logger.info(f"[dlg {self._peer}] adopt proactive turn tid={turn_id}")
        self._committed_turn_id = turn_id
        self._current_sent_id = None
        self._pending_chunks = []
        self._reset_tts_for_new_turn()
        await self._handle_committed_event("begin", turn_id, data)


# The Socket.IO link to her brain: messages, commits, protects, and one event per reply part.
if TYPE_CHECKING:         # the session calls in; importing it here would be a cycle
    from voice.dialog import DialogSession

class BrainClient:
    """Socket.IO client for the brain (AI Core); each DialogSession owns one connection, so the brain
    keeps a sid and history per client. Every emit carries a turn_id, echoed by the brain's events."""

    def __init__(self, session: "DialogSession"):
        self.session = session
        self.url = BRAIN_URL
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
            logger.info(f"[brain] connected to {self.url}")
        except Exception as e:
            logger.warning(f"[brain] connect failed ({self.url}): {e}")
            self._connected = False

    async def disconnect(self):
        try:
            if self._connected:
                await self.sio.disconnect()
        except Exception as error:
            logger.debug(f"[brain] disconnect ignored: {error}")
        self._connected = False

    async def send_message(
        self, text: str, turn_id: int, my_partial: Optional[str] = None, *, deep_only: bool = False,
        speculative: bool = False,
    ):
        if not self._connected:
            logger.debug(f"[brain] skip emit message (not connected), turn={turn_id}")
            return
        payload: dict = {"text": text, "turn_id": turn_id, "context": self.session._pending_context}
        if speculative:
            # a micro-pause partial: the brain runs the surface at once, the deep only after our "commit"
            payload["speculative"] = True
        if not getattr(self.session, "voice_output", True):
            # Voice output is off on the page: her reply is read, not heard, so the brain keeps the long text
            # form (a spoken reply is asked for about four sentences).
            payload["voice"] = False
        self.session._contexts_sent[turn_id] = (self.session._context_revision, self.session._pending_context)
        if len(self.session._contexts_sent) > 100:
            self.session._contexts_sent.pop(next(iter(self.session._contexts_sent)))
        if my_partial:
            payload["my_partial"] = my_partial
        try:
            await self.sio.emit("inject" if deep_only else "message", payload)
            if turn_id == self.session._committed_turn_id:
                await self.session.consume_context(turn_id)
        except Exception as e:
            logger.warning(f"[brain] emit message failed: {e}")

    async def send_protect(self) -> bool:
        """Returns True only when the brain acknowledged the protect."""
        if not self._connected:
            return False
        try:
            ack = await self.sio.call("protect", {}, timeout=5)
        except Exception as e:
            logger.warning(f"[brain] emit protect failed: {e}")
            return False
        if isinstance(ack, dict) and ack.get("ok") is False:
            return False
        return True

    async def send_commit(self, turn_id) -> None:
        """The utterance is final and reuses this speculative turn id; the brain may start the deep."""
        if not self._connected:
            return
        try:
            await self.sio.emit("commit", {"turn_id": turn_id})
        except Exception as e:
            logger.warning(f"[brain] emit commit failed: {e}")

    async def send_speech_done(self, turn_id: Optional[str]):
        """Tell the brain this turn's audio has fully played out: the drain point at which a buffered
        proactive turn may claim the voice."""
        if not self._connected:
            return
        try:
            await self.sio.emit("speech_done", {"turn_id": turn_id})
        except Exception as e:
            logger.warning(f"[brain] emit speech_done failed: {e}")

    def _register_handlers(self):
        sio = self.sio

        @sio.event
        async def connect():
            self._connected = True

        @sio.event
        async def disconnect():
            self._connected = False
            logger.info("[brain] disconnected")
            lost = getattr(self.session, "_brain_lost", None)       # a turn in progress ends here
            if lost is not None:
                try:
                    await lost()
                except Exception as e:
                    logger.debug(f"[brain] brain-lost cleanup failed: {e}")

        for evt in ("begin", "surface_chunk", "surface_done",
                    "deep_chunk", "deep_done", "end", "error", "superseded"):
            async def handler(data=None, _evt=evt):
                await self.session._on_ai_event(_evt, data or {})
            sio.on(evt, handler)
