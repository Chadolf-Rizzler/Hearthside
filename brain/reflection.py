"""One reflection round: stream the reflection prompt, hand the guidance back as soon as it is
complete, log the result, hang the hint on the turn that asked, and start an open turn when asked."""


from __future__ import annotations

import threading
import uuid
from datetime import datetime

from brain import state as live
from brain.session import _find_turn, _save_history, _save_thinking_log
from brain.prompts import _pick_stream, _with_capabilities
from brain.prompt_history import _clean_hint_piece
from brain.prompts import _norm_think_text
from contract import emotions, markers


def run_thinking_once(deep_request: str = "", on_guidance=None,
                      target_turn_id: str = None) -> dict:
    """Run the reflection tier once, streaming, and record it in the private log: the guidance is handed to
    on_guidance(dict) as soon as the stream reaches [ANALYSIS], without waiting for the analysis."""
    parts = _with_capabilities(live.ctx.build_thinking_messages(deep_request), voice="third")
    raw, parsed = _stream_reflection(parts, on_guidance)
    after_turn_num, after_turn_id = _reflection_anchor(target_turn_id)
    entry = _reflection_entry(deep_request, raw, parsed, after_turn_num, after_turn_id)
    live.ctx.add_thinking_entry(entry)
    _attach_hint(after_turn_id, parsed)
    _deliver_open(entry, parsed)
    return entry


def _stream_reflection(parts: dict, on_guidance):
    """Stream the reflection and hand the guidance out as soon as it is complete; then parse it all."""
    raw = ""
    guidance_fired = False
    _think_stream = _pick_stream(parts, None)
    for chunk in _think_stream:
        raw += chunk
        if on_guidance and not guidance_fired:
            guidance_fired = _fire_guidance(raw, on_guidance)
    parsed = live.ctx.parse_thinking_response(raw)
    # when the stream could not fire early (no [ANALYSIS], an unclosed tag…), a full parse sends the guidance once
    if on_guidance and not guidance_fired:
        _safe_guidance(on_guidance, parsed)
    return raw, parsed


def _fire_guidance(raw: str, on_guidance) -> bool:
    """True once a guidance block inside the stream so far is complete: a closing guidance tag appeared
    before some [ANALYSIS], so a preamble that literally mentions [ANALYSIS] cannot fire it empty."""
    norm = _norm_think_text(raw)
    for am in markers.SECTION_ANALYSIS_RE.finditer(norm):
        if markers.CLOSING_CHANNEL_RE.search(norm[:am.start()]):
            _safe_guidance(on_guidance, live.ctx.parse_thinking_response(norm[:am.start()]))
            return True
    return False


def _safe_guidance(on_guidance, parsed: dict) -> None:
    try:
        on_guidance(parsed)
    except Exception as e:
        print(f"[brain] reflection on_guidance callback failed: {e}")


def _reflection_anchor(target_turn_id=None) -> tuple:
    """(after_turn_num, after_turn_id): the turn that asked for this reflection, else the latest one."""
    with live._hist_lock:
        if target_turn_id is not None:
            for t in live.CONVERSATION_HISTORY:
                if t.get("turn_id") == target_turn_id:
                    return t.get("turn_num", 0), target_turn_id
            return 0, target_turn_id
        last = live.CONVERSATION_HISTORY[-1] if live.CONVERSATION_HISTORY else None
        return (last.get("turn_num", 0) if last else 0), (last.get("turn_id") if last else None)


def _reflection_entry(deep_request: str, raw: str, parsed: dict, after_turn_num, after_turn_id) -> dict:
    """The private log record of one reflection round."""
    now = datetime.now(live.LOCAL_TZ)
    return {
        "id": f"think_{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}",
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "after_turn_num": after_turn_num,
        "after_turn_id": after_turn_id,
        "deep_request": deep_request.strip(),
        "analysis": parsed["analysis"],
        "channels": parsed["channels"],
        "hint": parsed["hint"],
        "plan": parsed["plan"],
        "speak": parsed["speak"],
        "raw": raw,
    }


def _attach_hint(after_turn_id, parsed: dict) -> None:
    """Slow channel: the hint and plan hang on the turn they were thought after and travel back with the history."""
    hint_text = "\n".join(
        p for p in (_clean_hint_piece(parsed["hint"]), _clean_hint_piece(parsed["plan"])) if p
    )
    if not (hint_text and after_turn_id):
        return
    with live._hist_lock:
        t = _find_turn(after_turn_id)
        if t is not None:
            t["think_hint"] = hint_text
    # persist at once: the reflection tier is asynchronous, and an unsaved entry waits for some other save
    if t is not None:
        _save_history()


def _deliver_open(entry: dict, parsed: dict) -> None:
    """The third kind of guidance (speak): have her speak now — an open turn goes out at once, on the
    fast channel."""
    open_content = _clean_hint_piece(parsed["speak"])
    if not open_content:
        return
    delivered = live.ctx.maybe_fire_open(open_content)
    with live._think_lock:
        entry["open_delivered"] = bool(delivered)
        if delivered:
            entry["open_turn_id"] = delivered
        _save_thinking_log()


def _maybe_fire_open(open_content: str):
    """The speak channel produced something: she speaks at once, unless no client or another generation runs."""
    if not open_content or not open_content.strip():
        return False
    sid = live._LAST_SID
    if not sid:
        print("[brain] speaking first: no page connected: skipped")
        return False
    with live._ws_active_lock:
        busy = bool(live._ws_active)
    if busy:
        print("[brain] speaking first: a reply is being written: skipped this time")
        return False
    cue = _wrap_open_cue(open_content)
    tid = live.ctx.start_open(sid, cue, live.ctx.default_surface_model, live.ctx.default_deep_model)
    print(f"[brain] speaking first: started turn {tid}" if tid else "[brain] speaking first: no turn started (switched off, or nothing to say)")
    return tid or False


def _wrap_open_cue(open_content: str) -> str:
    inner = (open_content or "").strip()
    # drop the outermost pair of brackets the reflection tier may add, so they are not doubled
    if (inner[:1] in "（(") and (inner[-1:] in "）)"):
        inner = inner[1:-1].strip()
    return (
        "(It is your turn to speak first — this is what you want to say; put it in your own words "
        f"and say it naturally, do not recite it: {inner})"
    )


def trigger_thinking_async(deep_request: str = "", target_turn_id: str = None,
                           reason: str = "", set_pending: bool = True) -> bool:
    """Run the reflection tier once in the background (the slow channel), asked for by [[THINK_MORE]] or the idle
    rhythm. At most _THINKING_MAX runs at once; each result finds its turn by target_turn_id."""
    if not live.THINKING_ENABLED:
        return False
    with live._think_state_lock:
        if live.ctx.thinking_inflight >= live._THINKING_MAX:
            print(f"[brain] reflection busy ({live._THINKING_MAX} running): skipped this trigger ({reason})")
            return False
        live.ctx.thinking_inflight += 1
        live._pending_seq += 1
        my_seq = live._pending_seq
        owns_pending = False
        if set_pending:
            req_clean = emotions.strip_controls(deep_request or '').strip()
            if req_clean:
                live._pending_think = req_clean
                owns_pending = True

    def _run():
        try:
            entry = live.ctx.run_reflection(deep_request=deep_request,
                                      target_turn_id=target_turn_id)
            ch = entry.get("channels") or "-"
            print(f"[brain] reflection done ({reason}), channels={ch}, "
                  f"after turn={entry.get('after_turn_id')}")
        except Exception as e:
            print(f"[brain] reflection failed in the background ({reason}): {e}")
        finally:
            with live._think_state_lock:
                live.ctx.thinking_inflight -= 1
                # Only the newest request that registered a pending clears it; one overtaken by a newer request
                # leaves it, so pending always points at what the deep is waiting for.
                if owns_pending and live._pending_seq == my_seq:
                    live._pending_think = None

    threading.Thread(target=_run, daemon=True).start()
    return True


def _stash_pending_think(turn_id: str, deep_request: str, reason: str) -> None:
    """A deep [[THINK_MORE]] is stashed on its turn and fired once that turn is protected, so the result cannot be
    lost to a prune. An already protected turn (first audio before the deep ended) fires at once."""
    fire_now = False
    with live._hist_lock:
        t = _find_turn(turn_id)
        if t is None:
            return
        t["pending_think"] = {"deep_request": deep_request or "", "reason": reason}
        fire_now = bool(t.get("protected"))
    if fire_now:
        _fire_pending_think(turn_id)


def _fire_pending_think(turn_id: str) -> None:
    """Hand a stashed [[THINK_MORE]] to the reflection tier, called when that turn is protected. The pop is
    atomic: whichever path pops first fires and the other gets None and skips, so no double run."""
    with live._hist_lock:
        t = _find_turn(turn_id)
        req = t.pop("pending_think", None) if t is not None else None
    if not req:
        return
    live.ctx.trigger_thinking(
        deep_request=req["deep_request"],
        target_turn_id=turn_id,
        reason=req["reason"],
    )
