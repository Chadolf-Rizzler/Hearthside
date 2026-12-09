"""Hearthside brain: the Flask app and the Socket.IO server, the one AppContext, the handlers and the entry point.
The live state lives in brain/state.py, which the other brain modules read rather than this one."""


from datetime import datetime

import requests as http_requests
from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_socketio import SocketIO

from brain.context import AppContext
from web.origins import install as install_write_guard
from hearthside import config
from web import origins
from contract import templates
from hearthside import paths
from brain.prompt_context import _fill_deep_defaults
from brain.prompt_history import (
    _parsed_deep,
    parse_response,
    parse_surface_response,
    reload_surface_template,
    reload_template,
    reload_thinking_template,
    run_template_check,
)
from brain.prompts import (
    _openai_messages,
    build_messages,
    build_surface_messages,
    build_thinking_messages,
    parse_thinking_response,
)
from brain.reflection import _maybe_fire_open, run_thinking_once, trigger_thinking_async
from brain.session import (
    _find_turn,
    _idle_watch_loop,
    _init_current_cp,
    _load_history,
    _load_thinking_log,
    _mark_activity,
    _save_history,
    _unconsolidated_turns,
    _voice_stopped,
    add_thinking_entry,
    discard_turn,
)
from brain.runtime import register as _register_wiring
from brain.turn import (
    _cancel_turn_gen,
    _mark_committed,
    _protect_latest,
    _start_inject_gen,
    _start_message_gen,
    _start_open_gen,
    _ws_run_generation,
)





from brain import state


# Her pages' origins (settings.json's chat_port and brain_port on localhost and 127.0.0.1), and nothing
# else: no other site may call her routes, and her write guard (web/origins.py) refuses what CORS ignores.
_PAGE_ORIGINS = sorted(origins.allowed_origins(paths.ROOT))

__all__ = ["app", "socketio", "ctx", "main"]

app = Flask(__name__)
CORS(app, origins=_PAGE_ORIGINS)
socketio = SocketIO(app, cors_allowed_origins=_PAGE_ORIGINS, async_mode="threading")
install_write_guard(app, paths.ROOT)
state.app, state.socketio = app, socketio


@app.route("/api/health")
def health():
    return jsonify({"app": state.APP_NAME, "component": "brain", "status": "ok"})


@socketio.on("connect")
def ws_connect(auth=None):
    # a chat channel (Telegram) connects as one more client but is never "the page": an open turn she starts
    # herself is pushed to the stage, not to a text conversation.
    channel = str((auth or {}).get("channel") or "").strip().lower() if isinstance(auth, dict) else ""
    if channel:
        print(f"[brain ws] {channel} client connected: {request.sid}")
        return
    state._LAST_SID = ctx.last_sid = request.sid
    _mark_activity()
    print(f"[brain ws] page connected: {request.sid}")


@socketio.on("disconnect")
def ws_disconnect():
    sid = request.sid
    if state._LAST_SID == sid:
        state._LAST_SID = ctx.last_sid = None
        _voice_stopped(None)            # the page went away: no clip of hers is playing anymore
    print(f"[brain ws] client disconnected: {sid}")
    with state._ws_active_lock:
        # cancel only this sid's generation; the background thread pops its entry in its finally block
        for entry in state._ws_active.values():
            if entry.get("sid") == sid:
                entry["reason"] = entry.get("reason") or "discard"
                entry["cancel"].set()


@socketio.on("message")
def ws_message(data):
    sid = request.sid
    data = data or {}
    # the stage (voice/typing) has no channel -> he is home and this client is the one an open turn goes to;
    # another channel -> she reads it elsewhere, and that client never becomes the target of a turn she starts
    channel = str(data.get("channel") or "").strip().lower()
    if not channel:
        state._LAST_SID = ctx.last_sid = sid
    # he talks: whatever she was still saying is over (or cut off), and the silence clock restarts
    _voice_stopped(None)
    state._CURRENT_CHANNEL = channel
    # the page with her voice off sends "voice": false — her reply is read, so it keeps the long form
    state._CURRENT_VOICE = data.get("voice") is not False
    text = (data.get("text") or "").strip()
    turn_id = (data.get("turn_id") or "").strip() or None
    if not text:
        socketio.emit(
            "error",
            {"message": "text is required", **({"turn_id": turn_id} if turn_id else {})},
            to=sid,
        )
        return
    my_partial = (data.get("my_partial") or "").strip()
    ctx.start_message(
        sid, text, my_partial,
        ctx.default_surface_model, ctx.default_deep_model,
        turn_id=turn_id, context=str(data.get("context") or ""),
        speculative=bool(data.get("speculative")),
        # this message's own channel and voice: the turn keeps them (another channel may write before it generates)
        channel=channel, voice=data.get("voice") is not False,
    )


@socketio.on("inject")
def ws_inject(data):
    state._LAST_SID = ctx.last_sid = request.sid
    _mark_activity()
    data = data or {}
    note = str(data.get("text") or "").strip()
    if not note:
        return {"ok": False}
    tid = ctx.start_inject(request.sid, note, ctx.default_surface_model, ctx.default_deep_model,
                            turn_id=data.get("turn_id"), context=str(data.get("context") or ""))
    return {"ok": bool(tid), "turn_id": tid}


@socketio.on("protect")
def ws_protect(_data=None):
    """Called when TTS starts: mark the newest turn protected. The return value feeds the Socket.IO ack, so
    a client can wait on it synchronously."""
    sid = request.sid
    ok = ctx.protect_latest()
    if not ok:
        socketio.emit("error", {"message": "no turn to protect"}, to=sid)
        return {"ok": False}
    return {"ok": True}


@socketio.on("commit")
def ws_commit(data=None):
    """The voice side's commit signal: the turn that reused the speculative id is now real input and the
    deep can start."""
    tid = str((data or {}).get("turn_id") or "").strip()
    return {"ok": bool(tid) and _mark_committed(tid)}


# What the server injects into the one AppContext: the turn bookkeeping, the prompt builders, the
# parsers and the orchestration hooks, all passed to the constructor so nothing is patched on afterwards.
_HOOKS = {
    "template_check": state.TEMPLATE_CHECK,
    "clock": datetime,
    "find_turn": _find_turn,
    "save_history": _save_history,
    "parsed_deep": _parsed_deep,
    "discard_turn": discard_turn,
    "on_identity": state.apply_identity,
    "on_silence_remarks": state.set_silence_remarks,
    "run_generation": _ws_run_generation,
    "run_reflection": run_thinking_once,
    "fill_deep_defaults": _fill_deep_defaults,
    "unconsolidated_turns": _unconsolidated_turns,
    "protect_latest": _protect_latest,
    "start_message": _start_message_gen,
    "start_inject": _start_inject_gen,
    "start_open": _start_open_gen,
    "cancel_turn": _cancel_turn_gen,
    "voice_stopped": _voice_stopped,
    "idle_watch_loop": _idle_watch_loop,
    "trigger_thinking": trigger_thinking_async,
    "ws_message": ws_message,
    "ws_inject": ws_inject,
    "build_surface_messages": build_surface_messages,
    "build_messages": build_messages,
    "build_thinking_messages": build_thinking_messages,
    "parse_response": parse_response,
    "parse_surface_response": parse_surface_response,
    "parse_thinking_response": parse_thinking_response,
    "add_thinking_entry": add_thinking_entry,
    "maybe_fire_open": _maybe_fire_open,
    "openai_messages": _openai_messages,
    "template_reloaders": {"deep": reload_template, "surface": reload_surface_template,
                           "thinking": reload_thinking_template},
    "run_template_check": run_template_check,
}

ctx = AppContext(
    root=paths.ROOT, brain_dir=state.PROMPTS_DIR,
    app=app, socketio=socketio, request=request, jsonify=jsonify, http=http_requests, config=None,
    app_name=state.APP_NAME, persona_name=templates.PERSONA_NAME or config.DEFAULT_PERSONA_NAME,
    user_name=state.USER_NAME, city=state.CITY,
    user_language=state.USER_LANGUAGE, local_tz=state.LOCAL_TZ,
    history_thought_turns=state.HISTORY_THOUGHT_TURNS, history_gap_minutes=state.HISTORY_GAP_MINUTES,
    deep_waits_for_commit=state.DEEP_WAITS_FOR_COMMIT, speculative_deep_wait_s=state.SPECULATIVE_DEEP_WAIT_S,
    silence_remarks=state.SILENCE_REMARKS, idle_trigger_seconds=state.IDLE_TRIGGER_SECONDS,
    auto_open=state.AUTO_OPEN, idle_reflection=state.IDLE_REFLECTION,
    available_models=state.AVAILABLE_MODELS, default_surface_model=state.DEFAULT_SURFACE_MODEL,
    default_deep_model=state.DEFAULT_DEEP_MODEL, default_thinking_model=state.DEFAULT_THINKING_MODEL,
    surface_model_keys=state.SURFACE_MODEL_KEYS, deep_model_keys=state.DEEP_MODEL_KEYS,
    thinking_model_keys=state.THINKING_MODEL_KEYS, history=state.CONVERSATION_HISTORY,
    history_lock=state._hist_lock, think_lock=state._think_lock,
    active=state._ws_active, active_lock=state._ws_active_lock,
    hooks=_HOOKS,
)
state.ctx = ctx
_register_wiring(ctx)


def main():
    """Start her brain (`python -m brain`): load the persona, the conversation and the memory, then serve."""
    reload_template()
    reload_surface_template()
    reload_thinking_template()
    run_template_check()          # log it only; never refuse to start
    _load_history()
    _load_thinking_log()
    _init_current_cp()
    ctx.resume_pending()
    ctx.start_idle_reflection()     # start the idle rhythm thread when idle_reflection is true
    print(f"[{state.APP_NAME}] Evidence memory active; idle reflection "
          f"{'on' if state.IDLE_REFLECTION else 'off'}, reflection-initiated speech "
          f"{'on' if state.AUTO_OPEN else 'off'}; self-continuation disabled.")
    host = config.get("BRAIN_HOST", "127.0.0.1")
    # the launcher passes settings.json's brain_port as HEARTHSIDE_BRAIN_PORT; started by hand, read the file itself
    port = int(config.get("BRAIN_PORT") or config.her_port("brain_port", 5202))
    print(f"[{state.APP_NAME} brain] http://{host}:{port}")
    socketio.run(app, host=host, port=port, debug=False, use_reloader=False,
                 allow_unsafe_werkzeug=True)
