"""The service-control gate at work: its one flag, the brain controls that pass through it, and /ws/dialog."""


import asyncio
import json
from types import SimpleNamespace

import aiohttp
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from web.status import (_KNOWLEDGE_FIELDS, _LLM_FIELDS, _MESSENGERS_FIELDS, _SCHEDULER_FIELDS, _TOOLS_FIELDS)
from voice.dialog import (
    _session_busy,
    _dialog_sessions,
)
from voice.dialog import DialogSession
from hearthside import config as app_config
from hearthside.config import logger
from hearthside.config import BRAIN_URL


router = APIRouter()

# Shared admission gate: `control_in_progress` while a control is applied, `dialog` the one live session and `tab`
# its page's tab id. A second tab takes the dialog over instead of being refused.
_gate = SimpleNamespace(control_in_progress=False, dialog=None, tab="")
# One admission at a time: two tabs connecting together must not both be admitted (the second evicts the first).
_admission = asyncio.Lock()


async def _forward_control(request, route, action, allowed_fields, max_body=8192, check_busy=True, timeout=10):
    """timeout: seconds for the brain's answer (a model detection probes several models; it takes longer).
    A refusal from the brain that carries a "code" reaches the page as detail {code, message}."""
    expected_origin = f"{request.url.scheme}://{request.url.netloc}"
    if request.headers.get("origin") != expected_origin or request.headers.get("x-hearthside-action") != action:
        raise HTTPException(status_code=403, detail="Use the Hearthside page for this action.")
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="JSON is required.")
    # check_busy=False: actions that touch nothing of hers may run while she talks. The header
    # X-Hearthside-Force: 1 is the page's model switch after Unlock: what she is saying keeps the model it started with.
    forced = request.headers.get("x-hearthside-force") == "1"
    if _gate.control_in_progress or (check_busy and not forced and any(_session_busy(s) for s in list(_dialog_sessions))):
        raise HTTPException(status_code=409, detail={"code": "busy", "message": f"Wait for {app_config.persona_name()} to finish speaking, "
                            "updating memory and applying service controls, or press Unlock (she stops what she is doing)."})
    _gate.control_in_progress = True
    try:
        body = await request.body()
        if len(body) > max_body:
            raise HTTPException(status_code=400, detail="Control request is too large.")
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeError):
            raise HTTPException(status_code=400, detail="Invalid JSON.") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="A JSON object is required.")
        headers = {"X-Hearthside-Action": action}
        if forced:
            # the brain decides with this header too: the page's model switch after Unlock must really switch
            headers["X-Hearthside-Force"] = "1"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as client:
            async with client.post(BRAIN_URL.rstrip("/") + route, json=payload,
                                   headers=headers, allow_redirects=False) as response:
                result = await response.json()
                if response.status != 200 or not isinstance(result, dict):
                    # the brain refused or broke: its own status and sentence, never a generic 503
                    message = (result.get("error") if isinstance(result, dict) else None) or "Action was refused."
                    code = result.get("code") if isinstance(result, dict) else None
                    raise HTTPException(status_code=response.status if response.status >= 400 else 503,
                                        detail={"code": code, "message": message} if isinstance(code, str) and code else message)
                if result.get("ok") is not True:
                    reason = result.get("error")
                    reason = reason if isinstance(reason, str) and reason.strip() else ""
                    if result.get("ok") is False and reason:
                        if "error" not in allowed_fields:      # a report route carries its own error field
                            raise HTTPException(status_code=502, detail=reason)
                    else:
                        raise ValueError("Control result is unconfirmed")
        return {key: result.get(key) for key in allowed_fields}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="The action's result is unconfirmed. Refresh status before retrying.") from None
    finally:
        _gate.control_in_progress = False








@router.post("/api/tools/config")
async def tools_config(request: Request):
    """Save the tool layer's config: the whole document, settings.json → tools plus mcp_servers.json."""
    return await _forward_control(request, "/api/tools/config", "tools-config", _TOOLS_FIELDS, max_body=65536)


@router.post("/api/tools/test")
async def tools_test(request: Request):
    return await _forward_control(request, "/api/tools/test", "tools-test", ("ok", "server", "kind", "tools", "health"))


@router.post("/api/tools/start")
async def tools_start(request: Request):
    """Start an agent's own process (config autostart) — {server}."""
    return await _forward_control(request, "/api/tools/start", "tools-start", ("ok", "server", "health", "started"))


@router.post("/api/tools/job")
async def tools_job(request: Request):
    """Stop a running agent job or answer its question — {server, job, action, text}."""
    return await _forward_control(request, "/api/tools/job", "tools-job", ("ok", "result", "job"))




@router.post("/api/scheduler/action")
async def scheduler_action(request: Request):
    """The Reminders panel: add one by hand, cancel one, snooze one."""
    return await _forward_control(request, "/api/scheduler/action", "scheduler", _SCHEDULER_FIELDS)


@router.post("/api/messengers/config")
async def messengers_config(request: Request):
    """Save Text her: the document (the Telethon login is written once by python -m messengers.login)."""
    return await _forward_control(request, "/api/messengers/config", "messengers-config",
                                  _MESSENGERS_FIELDS, max_body=16384, check_busy=False)


@router.post("/api/messengers/test")
async def messengers_test(request: Request):
    """One test message to the first allowed id — touches nothing of the conversation."""
    return await _forward_control(request, "/api/messengers/test", "messengers-test", ("ok", "error"),
                                  check_busy=False, timeout=30)


@router.post("/api/knowledge/config")
async def knowledge_config(request: Request):
    """Save her documents' settings: the switch, the remote-excerpts switch and the folder."""
    return await _forward_control(request, "/api/knowledge/config", "knowledge-config",
                                  _KNOWLEDGE_FIELDS, max_body=16384, check_busy=False)


@router.post("/api/knowledge/reindex")
async def knowledge_reindex(request: Request):
    """Queue a re-index of the inbox; the brain's background worker does it, no turn is blocked."""
    return await _forward_control(request, "/api/knowledge/reindex", "knowledge-reindex",
                                  (*_KNOWLEDGE_FIELDS, "queued"), check_busy=False, timeout=20)


@router.post("/api/knowledge/collection")
async def knowledge_collection(request: Request):
    """Switch one collection on or off — {name: "recipes", enabled: false}; it stays indexed either way."""
    return await _forward_control(request, "/api/knowledge/collection", "knowledge-collection",
                                  _KNOWLEDGE_FIELDS, max_body=4096, check_busy=False)


@router.post("/api/knowledge/delete")
async def knowledge_delete(request: Request):
    """Delete one document and its chunks — {document: "<id>"}."""
    return await _forward_control(request, "/api/knowledge/delete", "knowledge-delete",
                                  _KNOWLEDGE_FIELDS, max_body=4096, check_busy=False)


@router.post("/api/knowledge/upload")
async def knowledge_upload(request: Request):
    """Upload one document as base64 (a PDF is binary, so the page sends bytes, not text)."""
    return await _forward_control(request, "/api/knowledge/upload", "knowledge-upload",
                                  (*_KNOWLEDGE_FIELDS, "path"), max_body=8_000_000, check_busy=False, timeout=30)


@router.post("/api/mcp-builder/generate")
async def mcp_builder_generate(request: Request):
    """Write a draft from a description: it calls the deep model, so it waits for a quiet stage like other controls."""
    return await _forward_control(request, "/api/mcp-builder/generate", "mcp-builder-generate",
                                  ("ok", "manifest", "status"), max_body=16384, timeout=180)


@router.post("/api/mcp-builder/save")
async def mcp_builder_save(request: Request):
    """An edited server.py: the draft's whole text, bounded well under any model or browser limit."""
    return await _forward_control(request, "/api/mcp-builder/save", "mcp-builder-save",
                                  ("ok", "manifest", "status"), max_body=262144, check_busy=False)


@router.post("/api/mcp-builder/check")
async def mcp_builder_check(request: Request):
    """Syntax, AST and a real start: the subprocess may take a few seconds before it lists its tools."""
    return await _forward_control(request, "/api/mcp-builder/check", "mcp-builder-check",
                                  ("ok", "syntax", "warnings", "tools", "error", "checked_at"),
                                  max_body=4096, check_busy=False, timeout=60)


@router.post("/api/mcp-builder/approve")
async def mcp_builder_approve(request: Request):
    """The page's own approval: the check runs again, then the server is registered switched off."""
    return await _forward_control(request, "/api/mcp-builder/approve", "mcp-builder-approve",
                                  ("ok", "manifest", "status"), max_body=4096, check_busy=False, timeout=60)


@router.post("/api/mcp-builder/disable")
async def mcp_builder_disable(request: Request):
    return await _forward_control(request, "/api/mcp-builder/disable", "mcp-builder-disable",
                                  ("ok", "manifest", "status"), max_body=4096, check_busy=False)


@router.post("/api/mcp-builder/delete")
async def mcp_builder_delete(request: Request):
    return await _forward_control(request, "/api/mcp-builder/delete", "mcp-builder-delete",
                                  ("ok", "status"), max_body=4096, check_busy=False)


@router.post("/api/persona/identity")
async def persona_identity(request: Request):
    return await _forward_control(request, "/api/persona/identity", "persona-identity",
                                  ("ok", "user_name", "persona_name", "timezone", "city", "onboarded", "clock", "note"))


@router.post("/api/persona/reset")
async def persona_reset(request: Request):
    """Restore the shipped persona over the personal copy (brain/persona_default/ → brain/persona/)."""
    return await _forward_control(request, "/api/persona/reset", "persona-reset",
                                  ("ok", "files", "template_check", "note"))




@router.post("/api/llm/detect")
async def llm_detect(request: Request):
    """Probe the server and record its models; touches no conversation state, so it may run while she talks."""
    return await _forward_control(request, "/api/llm/detect", "llm-detect", _LLM_FIELDS,
                                  check_busy=False, timeout=60)


@router.post("/api/llm/use")
async def llm_use(request: Request):
    return await _forward_control(request, "/api/llm/use", "llm-use",
                                  ("ok", "selections", "transport", "in_use"))




def _dialog_refusal() -> str:
    """Why a new dialog cannot open at all, or "" when it can. A second tab is no longer refused: it takes over."""
    if _gate.control_in_progress:
        return "A service control is in progress. Reconnect when it finishes."
    return ""


async def _evict(session, same_tab: bool) -> None:
    """Hand the dialog to a newer tab: tell the old page, close it, and let its own handler clean up.

    `same_tab` is a page reload: the old page is already gone, so it is closed silently. The evicted page stops
    its microphone and playback and does not reconnect (use/socket.js), so two tabs can never evict each other in
    a loop. A turn or a memory write it had running is not lost: the brain keeps the turn until its gateway client
    goes away, and memory jobs are not tied to the page.
    """
    try:
        await session._send({"type": "evicted", "reason": "reload" if same_tab else "other_tab"})
    except Exception:                     # the old page may already be gone
        pass
    try:
        await session.ws.close(code=4001)
    except Exception:
        logger.debug("could not close an evicted dialog", exc_info=True)


async def _start_session(ws: WebSocket) -> DialogSession:
    """Admit one dialog: connect her brain and voice, then tell the page the frame format."""
    session = DialogSession(ws)
    session._connecting = True
    session._input_busy = False
    _dialog_sessions.add(session)
    await asyncio.gather(session.brain.connect(), session.tts.connect())
    session._connecting = False
    await ws.send_json({"type": "ready", "sample_rate": DialogSession.SAMPLE_RATE,
                        "frame_samples": DialogSession.FRAME_SAMPLES,
                        "format": "pcm_s16le_mono", "brain": session.brain._connected,
                        "tts": session.tts._connected})
    return session


async def _end_session(session: DialogSession):
    """Close one dialog: no queued partial, no round left open, and both links down."""
    _dialog_sessions.discard(session)
    if session._pending_partial and not session._pending_partial.done():
        session._pending_partial.cancel()
    session._committed_turn_id = None
    await session.brain.disconnect()
    await session.tts.disconnect()


async def _refuse_during_control(session, msg) -> bool:
    """True when a service control is running and this message would start work."""
    if not _gate.control_in_progress:
        return False
    # Her playback acks still count during a control: they start nothing, and dropping one left her clip
    # "playing" forever, so every later model switch answered "busy" .
    kind = None
    if msg.get("text") is not None:
        try:
            peek = json.loads(msg["text"])
            kind = peek.get("type") if isinstance(peek, dict) else None
        except json.JSONDecodeError:
            pass
    if kind in ("tts_playing", "tts_finished"):
        return False
    await session._send({"type": "ai_error", "message": "A service control is in progress. This input was not sent; try again when it finishes."})
    return True


async def _handle_page_message(session, msg):
    """One message from the page: a control object or a block of PCM."""
    if msg.get("text") is not None:
        try:
            data = json.loads(msg["text"])
        except json.JSONDecodeError:
            return
        if not isinstance(data, dict):
            return
        kind = data.get("type")
        if kind in ("text", "inject"):
            await session.on_text(data)
        elif kind == "context_inject":
            await session.queue_context(data)
        elif kind == "settings":
            session.voice_output = bool(data.get("voice_output", True))
        elif kind == "reset":
            session._reset_utterance()
        elif kind == "stop":
            await session.force_stop()
        elif kind == "tts_playing":
            await session.on_frontend_tts_playing(data)
        elif kind == "tts_finished":
            await session.on_frontend_tts_finished(data)
    elif msg.get("bytes") is not None:
        await session.feed_pcm(msg["bytes"])


@router.websocket("/ws/dialog")
async def ws_dialog(ws: WebSocket):
    # The page's own tab id (sessionStorage, so a reload keeps it): the same id reconnecting is a reload, not a
    # second tab, and must not be evicted by its own new connection.
    tab = (ws.query_params.get("tab") or "").strip()[:64]
    await ws.accept()
    refusal = _dialog_refusal()
    if refusal:
        await ws.send_json({"type": "ai_error", "message": refusal})
        await ws.close(code=1008)
        return
    session = None
    try:
        async with _admission:
            previous, previous_tab = _gate.dialog, _gate.tab
            if previous is not None:
                _gate.dialog, _gate.tab = None, ""
                await _evict(previous, same_tab=bool(tab) and tab == previous_tab)
            session = await _start_session(ws)
            _gate.dialog, _gate.tab = session, tab
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if await _refuse_during_control(session, msg):
                continue
            session._input_busy = True
            await _handle_page_message(session, msg)
            session._input_busy = False
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Hearthside dialog failed")
    finally:
        if session is not None:
            await _end_session(session)
        if _gate.dialog is session:       # a newer tab may already own the dialog: never clear its gate
            _gate.dialog, _gate.tab = None, ""
