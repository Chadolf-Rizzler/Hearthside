"""The memory day: it starts at 5 a.m., so a conversation after midnight still belongs to the evening
before. Checkpoints name a ten-minute slot inside it ("15 3"), which is what the history window is keyed by."""


from __future__ import annotations

import contextlib
import json
import os
import threading
import time as _time
from datetime import datetime, timedelta

from brain import state as live


def _make_raw_cp(sd: str, hour: int, cp_num: int) -> str:
    """Build a raw turn checkpoint id: '0318 15 3'."""
    mmdd = sd[5:7] + sd[8:10]
    return f"{mmdd} {hour} {cp_num}"


def _session_minutes(h: int, m: int = 0) -> int:
    """Hours and minutes as minutes into the session (5 a.m. = 0, 6 a.m. = 60, 4 a.m. = 1380), for ordering."""
    if h < live.SESSION_BOUNDARY_HOUR:
        h += 24
    return (h - live.SESSION_BOUNDARY_HOUR) * 60 + m


def _session_date(now: datetime = None) -> str:
    """The current session date (before 5 a.m. it is still the day before)."""
    if now is None:
        now = datetime.now(live.LOCAL_TZ)
    if now.hour < live.SESSION_BOUNDARY_HOUR:
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    return now.strftime("%Y-%m-%d")


def _session_date_from_ts(ts_str: str) -> str:
    dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    if dt.hour < live.SESSION_BOUNDARY_HOUR:
        return (dt - timedelta(days=1)).strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%d")


def _mark_activity():
    """Any activity (he speaks, a turn of hers finishes) resets the idle timer and clears this stretch's
    lock."""
    with live._idle_state_lock:
        live._last_activity_ts = _time.monotonic()
        live._idle_fired = False


def _idle_interval():
    """Seconds of silence (after her voice stopped) before she may remark on it; None when silence remarks are off."""
    factor = live.SILENCE_REMARK_FACTORS.get(live.SILENCE_REMARKS)
    return None if factor is None else live.IDLE_TRIGGER_SECONDS * factor


def _idle_deep_request(seconds) -> str:
    """IDLE_DEEP_REQUEST, saying how long the silence really was."""
    span = live._IDLE_SPANS.get(int(seconds), f"{int(seconds)} seconds")
    return live.IDLE_DEEP_REQUEST.replace("thirty seconds", span, 1)


def _voice_started(turn_id):
    """A stage turn begins (her text, then her voice): the silence clock waits for its speech_done."""
    if turn_id and not live._CURRENT_CHANNEL:      # a text channel's reply is delivered when its text ends
        with live._idle_state_lock:
            live._voice_pending[turn_id] = _time.monotonic()


def _voice_dropped(turn_id):
    """A turn that ended without her speaking (cancelled, failed): nothing of it will play."""
    with live._idle_state_lock:
        live._voice_pending.pop(turn_id, None)


def _voice_stopped(turn_id=None):
    """Her voice stopped: speech_done for turn_id, or None when what she was saying was cut off. That turn and every
    earlier one not generating anymore are over; the silence clock starts now."""
    with live._ws_active_lock:
        generating = set(live._ws_active)
    with live._idle_state_lock:
        since = live._voice_pending.get(turn_id) if turn_id else None
        for tid, started in list(live._voice_pending.items()):
            if tid == turn_id or (tid not in generating and (since is None or started <= since)):
                del live._voice_pending[tid]
    _mark_activity()


def _idle_check_and_arm() -> bool:
    """Is it time for the idle rhythm? Then set _idle_fired (once per stretch) and return True: needs an active
    client, no generation running, her voice stopped, silence over the threshold and this stretch not fired."""
    interval = _idle_interval()
    if interval is None or not live._LAST_SID:
        return False
    with live._ws_active_lock:
        if live._ws_active:                  # she is speaking or generating: not idle
            return False
    with live._hist_lock:
        unanswered = 0
        for t in reversed(live.CONVERSATION_HISTORY):
            if not t.get("open_cue"):
                break
            unanswered += 1
    if unanswered >= live.IDLE_MAX_UNANSWERED_OPENS:
        return False
    with live._idle_state_lock:
        now = _time.monotonic()
        for tid, started in list(live._voice_pending.items()):
            if now - started > live.VOICE_PENDING_MAX_S:
                del live._voice_pending[tid]
        if live._voice_pending:              # her voice has not stopped yet: there is no silence to count
            return False
        idle = now - live._last_activity_ts
        if idle < interval or live._idle_fired:
            return False
        live._idle_fired = True
        return True


def _idle_watch_loop():
    """The background rhythm: once her voice has stopped and he has said nothing for _idle_interval()
    seconds, nudge the reflection tier through the deep channel."""
    while True:
        _time.sleep(3)
        try:
            if _idle_check_and_arm():
                seconds = _idle_interval() or live.IDLE_TRIGGER_SECONDS
                if live.ctx.trigger_thinking(
                    deep_request=_idle_deep_request(seconds),
                    reason=f"idle {seconds}s",
                    set_pending=False,  # not her [[THINK_MORE]], do not pollute the next turn's [[THINK]]
                ):
                    print(f"[brain] quiet for {seconds} s (counted from when her voice stopped): asked the reflection whether she speaks first")
        except Exception as e:
            print(f"[brain] the quiet watch failed: {e}")


def _init_current_cp():
    now = datetime.now(live.LOCAL_TZ)
    sd = _session_date(now)
    hour = now.hour
    cp_num = now.minute // 10 + 1
    with live._cp_lock:
        live._CURRENT_CP = _make_raw_cp(sd, hour, cp_num)
        with live._hist_lock:
            existing = [t for t in live.CONVERSATION_HISTORY if t.get("checkpoint") == live._CURRENT_CP]
        live._CURRENT_TURN_NUM = len(existing)
    print(f"[brain] current checkpoint: {live._CURRENT_CP}, {live._CURRENT_TURN_NUM} turn(s) so far")


def _load_history():
    if live.MEMORY_FILE.exists():
        try:
            data = json.loads(live.MEMORY_FILE.read_text(encoding="utf-8"))
            with live._hist_lock:
                live.CONVERSATION_HISTORY.clear()
                live.CONVERSATION_HISTORY.extend(data.get("turns", []))
            print(f"[brain] conversation history loaded: {len(live.CONVERSATION_HISTORY)} turn(s)")
        except Exception as e:
            print(f"[brain] could not load the conversation history: {e}")


_hist_write_lock = threading.Lock()   # guards the file only; never take _hist_lock while holding it
# The save counter and the last sequence on disk, so an older snapshot never overwrites a newer one.
_hist_seq = {"taken": 0, "written": 0}


def _hist_shape() -> tuple:
    """The caller holds _hist_lock."""
    last = live.CONVERSATION_HISTORY[-1].get("turn_id") if live.CONVERSATION_HISTORY else None
    return len(live.CONVERSATION_HISTORY), last


def _save_history():
    live.MEMORY_DIR.mkdir(exist_ok=True)
    for _attempt in range(3):
        with live._hist_lock:
            _hist_seq["taken"] += 1
            seq = _hist_seq["taken"]
            data = {
                "total_turns": len(live.CONVERSATION_HISTORY),
                "last_updated": datetime.now(live.LOCAL_TZ).isoformat(),
                "turns": live.CONVERSATION_HISTORY,
            }
            payload = json.dumps(data, ensure_ascii=False, indent=2)
            shape = _hist_shape()
        with _hist_write_lock:
            if seq < _hist_seq["written"]:
                return          # a newer snapshot is already on disk
            tmp = live.MEMORY_FILE.with_name(live.MEMORY_FILE.name + ".tmp")
            try:
                tmp.write_text(payload, encoding="utf-8")
                os.replace(tmp, live.MEMORY_FILE)
            except OSError as e:
                # on Windows replace fails when the target is open: fall back to overwriting
                print(f"[brain] could not replace the conversation history in one step, writing it directly: {e}")
                live.MEMORY_FILE.write_text(payload, encoding="utf-8")
                with contextlib.suppress(OSError):
                    tmp.unlink()
            _hist_seq["written"] = seq
        with live._hist_lock:
            if _hist_seq["taken"] != seq or _hist_shape() == shape:
                return          # either a newer save took over, or nothing replaced it meanwhile


def _load_thinking_log():
    if live.THINKING_LOG_FILE.exists():
        try:
            data = json.loads(live.THINKING_LOG_FILE.read_text(encoding="utf-8"))
            with live._think_lock:
                live.THINKING_LOG.clear()
                live.THINKING_LOG.extend(data.get("entries", []))
            print(f"[brain] reflection log loaded: {len(live.THINKING_LOG)} entries")
        except Exception as e:
            print(f"[brain] could not load the reflection log: {e}")


def _save_thinking_log():
    live.MEMORY_DIR.mkdir(exist_ok=True)
    with live._think_lock:
        data = {
            "total": len(live.THINKING_LOG),
            "last_updated": datetime.now(live.LOCAL_TZ).isoformat(),
            "entries": live.THINKING_LOG,
        }
        payload = json.dumps(data, ensure_ascii=False, indent=2)
    live.THINKING_LOG_FILE.write_text(payload, encoding="utf-8")


def add_thinking_entry(entry: dict) -> dict:
    """Append a reflection entry and persist it; only the latest THINKING_LOG_MAX stay."""
    with live._think_lock:
        live.THINKING_LOG.append(entry)
        if len(live.THINKING_LOG) > live.THINKING_LOG_MAX:
            del live.THINKING_LOG[:-live.THINKING_LOG_MAX]
        _save_thinking_log()
    return entry


def create_turn(turn_id: str, user_message: str) -> dict:
    now = datetime.now(live.LOCAL_TZ)
    with live._cp_lock:
        live._CURRENT_TURN_NUM += 1
        cp = live._CURRENT_CP
        tn = live._CURRENT_TURN_NUM
    turn = {
        "turn_id": turn_id,
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "checkpoint": cp,
        "turn_num": tn,
        "user": user_message,
    }
    with live._hist_lock:
        live.CONVERSATION_HISTORY.append(turn)
    _save_history()
    return turn


def _find_turn(turn_id: str) -> dict | None:
    """The caller holds _hist_lock (or tolerates the race when only reading)."""
    for t in live.CONVERSATION_HISTORY:
        if t.get("turn_id") == turn_id:
            return t
    return None


def update_turn_surface(turn_id: str, surface_reply: str, status: str = "", tone: str = ""):
    """Store the surface's result. tone is the parsed emotion key, used to tag the
    line in history."""
    with live._hist_lock:
        t = _find_turn(turn_id)
        if t is None:
            return
        if surface_reply:
            t["surface_reply"] = surface_reply
        if status:
            t["status"] = status
        if tone:
            t["surface_tone"] = tone
    _save_history()


def update_turn_deep(turn_id: str, deep_raw: str):
    with live._hist_lock:
        t = _find_turn(turn_id)
        if t is None:
            return
        if deep_raw:
            t["deep_raw"] = deep_raw
    _save_history()


def mark_turn_interrupted(turn_id: str, surface_partial: str = "",
                          deep_partial: str = ""):
    with live._hist_lock:
        t = _find_turn(turn_id)
        if t is None:
            return
        if surface_partial and not t.get("surface_reply"):
            t["surface_reply"] = surface_partial
        if deep_partial and not t.get("deep_raw"):
            t["deep_raw"] = deep_partial
        t["interrupted"] = True
    _save_history()
    print(f"[brain] interrupted turn {turn_id}")


def discard_turn(turn_id: str) -> bool:
    """Drop a turn whole (a speculation was cancelled)."""
    with live._hist_lock:
        for i, t in enumerate(live.CONVERSATION_HISTORY):
            if t.get("turn_id") == turn_id:
                live.CONVERSATION_HISTORY.pop(i)
                break
        else:
            return False
    _save_history()
    print(f"[brain] dropped turn {turn_id}")
    return True


def _unconsolidated_turns() -> list:
    sd = _session_date()
    with live._hist_lock:
        return [t for t in live.CONVERSATION_HISTORY
                if _session_date_from_ts(t.get("ts", "1970-01-01 12:00:00")) == sd]
