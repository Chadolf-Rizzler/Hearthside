"""A turn from message to voice: start it (surface, deep, or a cue she speaks first), stream it to
the page, save what she said, and cancel or commit it when the page or the speech server says so."""


from __future__ import annotations

import threading
import time as _time
import uuid
from datetime import datetime

from brain import state as live
from brain.prompt_history import _extract_surface_fields, parse_response, parse_surface_response
from brain.session import (
    _find_turn,
    _save_history,
    create_turn,
    discard_turn,
    mark_turn_interrupted,
    update_turn_deep,
    update_turn_surface,
)
from brain.session import _mark_activity, _voice_dropped, _voice_started
from brain.prompts import _pick_stream, _with_capabilities, _with_round_context
from brain.reflection import _fire_pending_think, _stash_pending_think
from contract import emotions


def _user_language() -> str:
    """config/settings.json → app "Language you speak" (one of config.py USER_LANGUAGES)."""
    return str(getattr(live.ctx, "user_language", "") or "en").strip().lower()


def _cancel_turn_gen(turn_id: str, reason: str) -> bool:
    with live._ws_active_lock:
        entry = live._ws_active.get(turn_id)
    if entry:
        entry["reason"] = reason
        entry["cancel"].set()
        return True
    return False


def _emit_superseded(turn_id: str) -> None:
    """A newer message dropped this turn (most recent wins): say so, so its client is not left waiting on a turn
    that will never answer. Lightweight: no text, no state change."""
    with live._ws_active_lock:
        entry = live._ws_active.get(turn_id)
    if not entry:
        return              # nothing is running for it any more: no client is waiting on that answer
    sid = entry.get("sid")
    payload = {"turn_id": turn_id, "reason": "superseded"}
    try:
        if sid:
            live.socketio.emit("superseded", payload, to=sid)
        else:
            live.socketio.emit("superseded", payload)
    except Exception as error:
        print(f"[brain] could not report the dropped turn {turn_id}: {error}")


def _close_stream(stream) -> None:
    """Stop reading a model stream the moment its turn stops: the generator's own finally settles the in-flight
    entry, so a cancelled or disconnected turn never waits for a collection to release it."""
    close = getattr(stream, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception as error:
        print(f"[brain] could not close a model stream: {error}")


def _prune_unprotected():
    """Pop from the end of history until a protected=True turn. A dropped turn with a running generation
    is marked discard, which cancels it."""
    removed_ids = []
    with live._hist_lock:
        while live.CONVERSATION_HISTORY:
            t = live.CONVERSATION_HISTORY[-1]
            if t.get("protected"):
                break
            removed_ids.append(t.get("turn_id"))
            live.CONVERSATION_HISTORY.pop()
    if removed_ids:
        _save_history()
    for tid in removed_ids:
        if not tid:
            continue
        # cancelling stops the generation; the event tells its page the turn was dropped, not broken
        _cancel_turn_gen(tid, "discard")
        _emit_superseded(tid)
    if removed_ids:
        print(f"[brain] cleared {len(removed_ids)} unprotected turn(s)")
    return len(removed_ids)


def _protect_latest() -> bool:
    with live._hist_lock:
        if not live.CONVERSATION_HISTORY:
            return False
        t = live.CONVERSATION_HISTORY[-1]
        if t.get("protected"):
            return True
        t["protected"] = True
        tid = t.get("turn_id")
        has_pending = bool(t.get("pending_think"))
    _save_history()
    print(f"[brain] protected turn {tid}")
    # it asked [[THINK_MORE]] before the reflection tier could start (waiting for protection): fire the slow channel now
    if has_pending:
        _fire_pending_think(tid)
    return True


def _last_user_turn(exclude_turn_id: str = None, within_s: float = 600):
    """The last thing he said (the newest turn with user text; open and injected turns have none). Older
    than within_s seconds counts as expired (None)."""
    now = datetime.now(live.LOCAL_TZ).replace(tzinfo=None)
    with live._hist_lock:
        for t in reversed(live.CONVERSATION_HISTORY):
            if t.get("turn_id") == exclude_turn_id:
                continue
            text = (t.get("f_user_text") or t.get("user") or "").strip()
            if not text:
                continue
            try:
                age = (now - datetime.strptime(str(t.get("ts")), "%Y-%m-%d %H:%M:%S")).total_seconds()
            except (TypeError, ValueError):
                age = None
            if age is not None and age > within_s:
                return None
            return {"turn_id": t.get("turn_id"), "text": text, "reply_lang": t.get("reply_lang")}
    return None


def _tools_after_turn(turn_id: str, user_text: str, surface_reply: str, deep_parsed: dict | None,
                      proactive_cue, reply_lang=None, entry: dict | None = None) -> None:
    """Tools come only after she has spoken (tools.after_turn), handing over only what she agreed to. An open turn
    quotes his recent words and grants no approval, an injected one does not run, and no exception may reach the turn."""
    hook = live.ctx.tools_after_turn
    if hook is None:
        return
    source_turn_id = None
    if proactive_cue:
        if not (entry or {}).get("open_cue"):
            return
        last = _last_user_turn(exclude_turn_id=turn_id)
        if last is None:
            return
        user_text, source_turn_id = last["text"], last["turn_id"]
        reply_lang = reply_lang or last.get("reply_lang")
    if not (user_text or "").strip():
        return
    spoken = " ".join(s for s in (surface_reply or "", (deep_parsed or {}).get("speech") or "") if s).strip()
    thought = (deep_parsed or {}).get("thought") or ""
    try:
        hook(turn_id, user_text, spoken, thought, reply_lang, source_turn_id)
    except Exception as error:
        print(f"[tools] after-turn hook failed: {error}")


def _reply_language_mode() -> str:
    """config/settings.json → app "reply_language": "follow" (default) or "fixed" (the configured language)."""
    return str(getattr(live.ctx, "reply_language", "follow") or "follow").strip().lower()


def _lang_override() -> str:
    """The language he last asked her to answer in explicitly, still standing until he tells her otherwise."""
    with live._hist_lock:
        for turn in reversed(live.CONVERSATION_HISTORY):
            if turn.get("reply_lang_reason") == "explicit" and turn.get("reply_lang") in emotions.LANG_NAMES:
                return turn["reply_lang"]
    return ""


def _inherited_reply_lang() -> tuple:
    """An open or injected turn has no words of his to judge: an explicit request still stands, else the setting."""
    override = _lang_override() if _reply_language_mode() != "fixed" else ""
    if override:
        return override, "explicit"
    return _user_language(), "setting"


def _finish_text_turn(turn_id: str, entry: dict) -> bool:
    """A turn on a text channel (Telegram, …) is delivered when its text ends: no speech_done will ever come
    for it, so it marks itself protected and spoken and the memory writer archives it like a voice turn."""
    if not (entry or {}).get("text_only"):
        return False
    with live._hist_lock:
        turn = _find_turn(turn_id)
        if turn is None:
            return False
        turn["protected"] = True
        turn["f_speech_done"] = True
    return True


def _proactive_remark(turn_id: str, deep_parsed: dict | None) -> None:
    """A reflection-initiated turn may reach a chat channel (brain.messengers, off unless configured); never raises."""
    hook = getattr(live.ctx, "notify_proactive", None)
    if hook is None or not isinstance(deep_parsed, dict):
        return
    try:
        hook(turn_id, deep_parsed)
    except Exception as error:
        print(f"[messengers] the proactive remark was not forwarded: {error}")


def _error_code(error) -> str | None:
    """The translation key the page can show for this failure (a timeout), or None when only the server's words fit."""
    return "use.dialog.model_timeout" if getattr(error, "timeout_kind", None) else None


def _describe_provider_error(error):
    """What the model server said about a failed turn, first line only (llm.describe_error), or None."""
    try:
        from brain.llm import describe_error
        return describe_error(error)
    except Exception:
        return None


class _TurnRun:
    """One turn's surface → deep pipeline, streamed to its page."""

    def __init__(self, sid: str, turn_id: str, text: str, model_key: str, deep_model_key: str,
                 entry: dict):
        self.sid, self.turn_id, self.text = sid, turn_id, text
        self.model_key, self.deep_model_key, self.entry = model_key, deep_model_key, entry
        self.cancel = entry["cancel"]
        self.surface_full = ""
        self.deep_full = ""
        self.surface_reply_saved = ""
        # an open / injected-guidance turn: both skip the surface, and the deep answers the bracketed line ending the history
        self.proactive_cue = entry.get("open_cue") or entry.get("inject_cue")
        # this turn's reply language was decided when the turn was built (_start_*_gen); read it here
        with live._hist_lock:
            turn = _find_turn(turn_id) or {}
            self.reply_lang = turn.get("reply_lang")
            self.reply_lang_reason = turn.get("reply_lang_reason") or "unknown"

    def emit(self, event: str, data: dict = None):
        payload = dict(data) if data else {}
        payload["turn_id"] = self.turn_id
        live.socketio.emit(event, payload, to=self.sid)

    def run(self):
        """Run the whole pipeline; every exit completes, discards or interrupts the turn."""
        # this turn's own channel and voice for everything below (the prompt's spoken note, the silence clock): a page
        # turn and a Telegram turn can generate at the same time, and the newest message's globals are not ours
        live.set_turn_context(self.entry.get("channel", ""), self.entry.get("voice", True))
        # the silence clock waits for this turn's voice to stop (its speech_done), not for its text to end
        _voice_started(self.turn_id)
        self.entry["_spoke"] = False
        try:
            if self.model_key not in live.AVAILABLE_MODELS:
                self.emit("error", {"message": f"Unknown model: {self.model_key}"})
                discard_turn(self.turn_id)
                self.emit("end")
                return
            self.model_config = live.AVAILABLE_MODELS[self.model_key]
            self.deep_model_config = live.AVAILABLE_MODELS.get(self.deep_model_key, self.model_config)
            self.emit("begin", self.begin_payload())
            if self.proactive_cue:
                self.speak_first()
            else:
                self.surface_then_deep()
        except Exception as error:
            self.failed(error)
        finally:
            live.clear_turn_context()
            with live._ws_active_lock:
                live._ws_active.pop(self.turn_id, None)
            if not self.entry.get("_spoke"):
                _voice_dropped(self.turn_id)     # cancelled or failed: nothing of it will play
            # a generation finished (an open included) -> reset the idle timer; while her voice still plays, the count starts at speech_done
            _mark_activity()

    def begin_payload(self) -> dict:
        # proactive=True tells the voice side (STT) the server started this turn: without it begin/deep_chunk/deep_done
        # would be dropped as stale (turn_id matches neither committed nor current), leaving no audio.
        payload = {"proactive": bool(self.proactive_cue),
                   "continuation": bool(self.entry.get("continuation")),
                   "reply_lang": self.reply_lang,
                   "reply_lang_reason": self.reply_lang_reason}
        return payload

    def speak_first(self):
        """Open and injected-guidance turns: skip the surface and let the deep answer the bracketed line at
        the end of history (build_deep_history renders it)."""
        deep_parts = live.ctx.build_messages("", reply_lang=self.reply_lang, reply_lang_reason=self.reply_lang_reason)
        if not self.run_deep(deep_parts, None, "speak-first deep [[THINK_MORE]]"):
            self.handle_cancel()
            return
        _finish_text_turn(self.turn_id, self.entry)
        live.ctx.mark_complete(self.turn_id)
        self.emit("end")
        self.entry["_spoke"] = True  # proactive audio also waits for speech_done before counting silence
        # an open turn goes through the clerk too, but may only now agree to what he asked for
        _tools_after_turn(self.turn_id, "", None, self.entry.get("deep_parsed"), self.proactive_cue,
                          self.reply_lang, self.entry)
        if self.entry.get("open_cue"):             # a reflection-initiated remark, never an injected cue
            _proactive_remark(self.turn_id, self.entry.get("deep_parsed"))

    def surface_then_deep(self):
        """The usual turn: the surface triage first, then the deep when she has more to say."""
        sf = self.run_surface()
        if sf is None:
            return                          # cancelled while the surface was streaming
        # in think mode with a filler ("Let me think…") the filler was said aloud too, so it goes to the deep
        # as the blurt just like say+think, and the deep continues without repeating it.
        if sf["mode"] in ("say+think", "think"):
            # a speculative turn waits for the speech server's commit before the deep starts.
            if not _await_commit(self.entry, self.cancel):
                self.handle_cancel()
                return
            blurt = self.surface_reply_saved or None
            deep_parts = live.ctx.build_messages(self.text, blurted_reply=blurt, reply_lang=self.reply_lang,
                                                 reply_lang_reason=self.reply_lang_reason)
            if not self.run_deep(deep_parts, blurt, "deep [[THINK_MORE]]"):
                self.handle_cancel()
                return
        _finish_text_turn(self.turn_id, self.entry)
        live.ctx.mark_complete(self.turn_id)
        self.emit("end")
        self.entry["_spoke"] = True          # her audio plays on; its speech_done starts the silence clock
        _tools_after_turn(self.turn_id, self.text, self.surface_reply_saved,
                          self.entry.get("deep_parsed"), self.proactive_cue, self.reply_lang)

    def run_surface(self) -> dict:
        """Stream the surface: surface_chunk -> surface_done -> into history. None when cancelled."""
        parts = live.ctx.build_surface_messages(self.text)
        parts = _with_round_context(parts, self.entry.get("context", ""))
        parts = _with_capabilities(parts)
        # the surface takes _pick_stream like the deep: roles gives this tier's model to the one metered transport
        stream = _pick_stream(parts, self.model_config)
        try:
            for chunk in stream:
                if self.cancel.is_set():
                    self.handle_cancel()
                    return None
                self.surface_full += chunk
                self.emit("surface_chunk", {"text": chunk})
        finally:
            _close_stream(stream)
        if self.cancel.is_set():
            self.handle_cancel()
            return None
        sf = _extract_surface_fields(self.surface_full)
        self.surface_reply_saved = sf["reply"]
        with live._hist_lock:
            current = _find_turn(self.turn_id)
            if current is not None:
                current["f_surface_mode"] = sf["mode"]
        # status is informational and never blocks generation
        self.emit("surface_done", {
            "mode": sf["mode"],
            "reply": self.surface_reply_saved,
            "tone": sf["tone"],
            "status": sf["status"],
            "raw": self.surface_full,
            "reply_lang": self.reply_lang,
            "reply_lang_reason": self.reply_lang_reason,
        })
        update_turn_surface(self.turn_id, self.surface_reply_saved, sf["status"], sf["tone"])
        return sf

    def run_deep(self, deep_parts: dict, blurt, help_reason: str) -> bool:
        """Stream the deep: deep_chunk -> deep_done (with segments) -> into history -> [[THINK_MORE]] stashed. False
        when cancelled (the caller handles it)."""
        # no tool runs before the deep: this only inserts the [Your tools] list into the prompt so she
        # knows what she can do.
        deep_parts = _with_round_context(deep_parts, self.entry.get("context", ""))
        deep_parts = _with_capabilities(deep_parts)
        stream = _pick_stream(deep_parts, self.deep_model_config)
        try:
            for chunk in stream:
                if self.cancel.is_set():
                    return False
                self.deep_full += chunk
                self.emit("deep_chunk", {"text": chunk})
        finally:
            _close_stream(stream)
        if self.cancel.is_set():
            return False
        deep = parse_response(self.deep_full, blurt=blurt)[0]
        self.entry["deep_parsed"] = deep
        self.emit("deep_done", {
            "speech": deep["speech"],
            "thought": deep["thought"],
            "segments": deep["segments"],
            "raw": self.deep_full,
        })
        update_turn_deep(self.turn_id, self.deep_full)
        # [[THINK_MORE]] -> the slow channel: stashed on this turn and fired once it is protected, so the target turn
        # is still in history and the result (hint/plan/speak) hangs back on it for later turns.
        if deep["needs_help"]:
            _stash_pending_think(self.turn_id, deep_request=deep["thought"] or deep["speech"],
                                 reason=help_reason)
        return True

    def handle_cancel(self):
        """Cancelled: a discarded turn is dropped whole, an interrupted one keeps what was said."""
        reason = self.entry.get("reason") or "discard"
        if reason == "discard":
            discard_turn(self.turn_id)  # missing means _prune already dropped it; harmless
            return
        # interrupt: keep partial + protected + interrupted
        partial_sr = self.surface_reply_saved
        if not self.surface_reply_saved and self.surface_full:
            partial_sr = parse_surface_response(self.surface_full)[0]["speech"]
        mark_turn_interrupted(self.turn_id, surface_partial=partial_sr, deep_partial=self.deep_full)
        with live._hist_lock:
            t = _find_turn(self.turn_id)
            if t is not None:
                t["protected"] = True
        _save_history()

    def failed(self, error: Exception):
        """The pipeline raised: cancelled turns are handled as cancellations, the rest say why."""
        if self.cancel.is_set():
            self.handle_cancel()
            return
        # the server's own first line ("Your model server (HTTP 401): invalid key") when it said one; the
        # page shows it in the chat log, a Telegram reply carries it as her system line. A timeout also carries
        # its translation key, so the page says it in the person's language instead of showing a traceback line.
        detail = _describe_provider_error(error)
        payload = {"message": detail or str(error), "provider": bool(detail)}
        code = _error_code(error)
        if code:
            payload["code"] = code
        self.emit("error", payload)
        discard_turn(self.turn_id)
        self.emit("end")


def _ws_run_generation(sid: str, turn_id: str, text: str,
                       model_key: str, deep_model_key: str,
                       entry: dict):
    _TurnRun(sid, turn_id, text, model_key, deep_model_key, entry).run()


def _handle_first_interrupt_if_needed() -> None:
    """First message after an interrupt: mark the newest protected turn interrupted and interrupt its running
    generation so the background thread keeps the partial. A later call in the same state skips."""
    with live._hist_lock:
        prot = None
        for t in reversed(live.CONVERSATION_HISTORY):
            if t.get("protected"):
                prot = t
                break
        if prot is None or prot.get("interrupted"):
            return
        prot["interrupted"] = True
        prot_turn_id = prot.get("turn_id")
    _save_history()

    if prot_turn_id:
        _cancel_turn_gen(prot_turn_id, "interrupt")


def _mark_committed(turn_id: str) -> bool:
    """Speech-server commit for a (speculative) turn still in flight: release its deep."""
    with live._ws_active_lock:
        entry = live._ws_active.get(turn_id)
    if not entry:
        return False
    event = entry.get("committed")
    if event is not None:
        event.set()
    return True


def _await_commit(entry: dict, cancel, poll: float = 0.05) -> bool:
    """Before the deep: True = go ahead (committed, not speculative, waiting disabled, or waited out);
    False = the turn was cancelled meanwhile (a newer partial superseded it)."""
    if not entry.get("speculative") or not live.DEEP_WAITS_FOR_COMMIT:
        return not cancel.is_set()
    event = entry.get("committed")
    budget = max(0.0, float(live.SPECULATIVE_DEEP_WAIT_S or 0))
    deadline = _time.monotonic() + budget
    while True:
        if cancel.is_set():
            return False
        if event is not None and event.is_set():
            return True
        remaining = deadline - _time.monotonic()
        if remaining <= 0:
            print(f"[brain] speculative turn not committed within {budget:.1f}s; starting the deep anyway")
            return True
        if event is not None:
            event.wait(min(poll, remaining))
        else:
            _time.sleep(min(poll, remaining))


def _start_message_gen(sid: str, text: str, my_partial: str,
                       model_key: str, deep_model_key: str,
                       turn_id: str | None = None, context: str = "", speculative: bool = False,
                       channel: str = None, voice: bool = None):
    """Handle my_partial, drop unprotected turns, build the User turn and start generating. A client-supplied
    turn_id is reused; otherwise a UUID is made. channel and voice are this message's own (the page sends none): they
    go into the turn's entry, never read back from the newest message once the generation runs."""
    channel = live._CURRENT_CHANNEL if channel is None else str(channel or "")
    voice = live._CURRENT_VOICE if voice is None else bool(voice)
    if my_partial:
        _handle_first_interrupt_if_needed()
        user_field = live.INTERRUPT_MARKER + f'When I was saying "{my_partial}", they cut in: "{text}"'
    else:
        user_field = text

    _prune_unprotected()
    # the language this turn's speech uses: his message's language, unless he asked for one or the setting is fixed.
    reply_lang, reply_lang_reason = emotions.reply_lang(forced=_user_language(), message=text,
                                                        mode=_reply_language_mode(), override=_lang_override())
    turn_id = turn_id or str(uuid.uuid4())
    turn = create_turn(turn_id, user_field)
    with live._hist_lock:
        turn["f_user_text"] = text
        turn["reply_lang"] = reply_lang
        turn["reply_lang_reason"] = reply_lang_reason
        if context:
            turn["context_inject"] = context
    _save_history()
    # a text channel's turn is delivered when its text ends: nothing of it plays, and it must still reach memory
    entry = {"cancel": threading.Event(), "reason": None, "sid": sid, "context": context,
             "speculative": bool(speculative), "committed": threading.Event(),
             "channel": channel, "voice": voice, "text_only": bool(channel)}
    if not speculative:
        entry["committed"].set()
    with live._ws_active_lock:
        live._ws_active[turn_id] = entry
    live.socketio.start_background_task(
        live.ctx.run_generation, sid, turn_id, user_field,
        model_key, deep_model_key, entry,
    )


def _start_open_gen(sid: str, cue: str,
                    model_key: str = None,
                    deep_model_key: str = None,
                    turn_id: str | None = None) -> str | None:
    """Open (the reflection tier's third kind of guidance): build an open turn, skip the surface, let the deep speak
    first. cue goes into this turn's prompt only, never history; a blank cue starts nothing."""
    if not cue or not cue.strip():
        return None
    cue = cue.strip()
    model_key = model_key or live.ctx.default_surface_model
    deep_model_key = deep_model_key or live.ctx.default_deep_model
    _prune_unprotected()
    reply_lang, reply_lang_reason = _inherited_reply_lang()
    turn_id = turn_id or str(uuid.uuid4())
    turn = create_turn(turn_id, "")
    with live._hist_lock:
        turn["open_cue"] = cue
        turn["reply_lang"] = reply_lang
        turn["reply_lang_reason"] = reply_lang_reason
    _save_history()
    entry = {"cancel": threading.Event(), "reason": None,
             "sid": sid, "open_cue": cue}
    with live._ws_active_lock:
        live._ws_active[turn_id] = entry
    live.socketio.start_background_task(
        live.ctx.run_generation, sid, turn_id, "",
        model_key, deep_model_key, entry,
    )
    return turn_id


def _start_inject_gen(sid: str, note: str,
                      model_key: str = None,
                      deep_model_key: str = None,
                      turn_id: str | None = None, context: str = "",
                      reply_lang: str | None = None) -> str | None:
    """A manually injected guidance turn: like an open, but the bare bracketed line stays in history instead of being
    used once. A missing pair of brackets is added."""
    if not note or not note.strip():
        return None
    note = note.strip()
    if not note.startswith("("):
        note = f"({note})"
    model_key = model_key or live.ctx.default_surface_model
    deep_model_key = deep_model_key or live.ctx.default_deep_model
    _prune_unprotected()
    # a tool relay turn carries the language of the turn that made the request; other injected turns use the configured one
    if reply_lang in emotions.LANG_NAMES:
        reply_lang_reason = "tools"
    else:
        reply_lang, reply_lang_reason = _inherited_reply_lang()
    turn_id = turn_id or str(uuid.uuid4())
    turn = create_turn(turn_id, "")
    with live._hist_lock:
        turn["inject_cue"] = note
        turn["reply_lang"] = reply_lang
        turn["reply_lang_reason"] = reply_lang_reason
        if context:
            turn["context_inject"] = context
    _save_history()
    entry = {"cancel": threading.Event(), "reason": None,
             "sid": sid, "inject_cue": note, "context": context}
    with live._ws_active_lock:
        live._ws_active[turn_id] = entry
    live.socketio.start_background_task(
        live.ctx.run_generation, sid, turn_id, "",
        model_key, deep_model_key, entry,
    )
    return turn_id
