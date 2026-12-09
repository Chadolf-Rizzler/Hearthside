"""The read-only brain routes the pages poll: status, models, tools, persona."""


import asyncio
import json

import aiohttp
from fastapi import APIRouter, HTTPException

from web.app import APP_NAME
from hearthside.config import BRAIN_URL, TTS_URL
from hearthside import paths


router = APIRouter()

@router.get("/api/status")
async def brain_status():
    """Read one fixed, local brain status route; never starts an AI request."""
    try:
        timeout = aiohttp.ClientTimeout(total=4)
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.get(
                BRAIN_URL.rstrip("/") + "/api/status",
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Hearthside status unavailable")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("app") != APP_NAME:
            raise HTTPException(status_code=502, detail="Unexpected Hearthside status response")
        # Only these fields are forwarded, never arbitrary backend fields or paths; "usage" instead of the whole payload.
        return {key: payload.get(key) for key in ("app", "usage", "memory", "template_check")}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Hearthside status unavailable") from None




# ── her one model server (settings.json → llm); its key is never in a reply ──
_LLM_FIELDS = ("ok", "base_url", "models", "detected_at", "key_saved", "reachable", "error", "in_use")


@router.get("/api/llm")
async def brain_llm():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/llm", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Server status is unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected server status")
        return {key: payload.get(key) for key in _LLM_FIELDS}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Server status is unavailable (is the brain running?).") from None






# everything the tool layer reports to her pages: jobs/relay_queue (agent delegations), clerk_role and "config" (settings.json
# → tools plus mcp_servers.json, env/cwd included, so a save never strips what the cards do not show)
_TOOLS_FIELDS = ("ok", "enabled", "clerk_role", "limits", "servers", "jobs", "relay_queue", "log", "config", "dialogue")


@router.get("/api/tools")
async def brain_tools():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/tools", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Tool status is unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected tool status")
        return {key: payload.get(key) for key in _TOOLS_FIELDS}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Tool status is unavailable.") from None


# Text her (Telegram): the messenger config and the running service's own live report. The bot token is a secret:
# the brain never sends it, only whether one is saved.
_MESSENGERS_FIELDS = ("ok", "enabled", "telegram", "token_set", "service")


@router.get("/api/messengers")
async def brain_messengers():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/messengers", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Text her status is unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected messenger status")
        return {key: payload.get(key) for key in _MESSENGERS_FIELDS}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Text her status is unavailable (is the brain running?).") from None


# Reminders (settings.json → scheduler): what is set, and what was missed while the stack was off.
_SCHEDULER_FIELDS = ("ok", "enabled", "config", "reminders", "missed", "now")


@router.get("/api/scheduler")
async def brain_scheduler():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/scheduler", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Reminder status is unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected reminder status")
        return {key: payload.get(key) for key in _SCHEDULER_FIELDS}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Reminder status is unavailable (is the brain running?).") from None


# Her document knowledge base (settings.json → knowledge): the config, whether the model server is remote, the
# indexed documents and the indexer's own status. Document text never travels to the page, only names and counts.
_KNOWLEDGE_FIELDS = ("ok", "config", "enabled", "remote_llm", "excerpts_allowed", "status", "documents",
                     "ocr", "embedder")


@router.get("/api/knowledge")
async def brain_knowledge():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/knowledge", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Documents are unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected documents status")
        return {key: payload.get(key) for key in _KNOWLEDGE_FIELDS}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Documents are unavailable (is the brain running?).") from None


# The servers "My tools" wrote (servers/<name>/): their status and their files, never a path outside servers/.
_BUILDER_FIELDS = ("ok", "servers", "model_ready", "servers_dir", "limits")


@router.get("/api/mcp-builder")
async def brain_mcp_builder():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/mcp-builder", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="My tools is unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected tool-builder status")
        return {key: payload.get(key) for key in _BUILDER_FIELDS}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="My tools is unavailable (is the brain running?).") from None


@router.get("/api/persona")
async def brain_persona():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(BRAIN_URL.rstrip("/") + "/api/persona", allow_redirects=False) as response:
                if response.status != 200:
                    raise HTTPException(status_code=503, detail="Personality data is unavailable.")
                payload = await response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("Unexpected personality payload")
        return {key: payload.get(key) for key in ("ok", "user_name", "persona_name", "timezone", "city",
                                                  "user_language", "onboarded",
                                                  "clock", "timezones", "files", "template_check")}
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise HTTPException(status_code=503, detail="Personality data is unavailable.") from None




@router.get("/api/preflight")
async def preflight_report():
    """The launcher's last pre-flight report (data/logs/preflight.json) — the same lights the console showed at
    start, so a red or yellow item is visible in the web UI too."""
    path = paths.LOGS_DIR / "preflight.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"at": None, "checks": [], "summary": {}}


# ── One line in her voice outside a conversation: the name preview, the TTS probe.

@router.get("/api/tts_probe")
async def tts_probe():
    """Lightweight reachability check of the configured TTS server."""
    info = {"url": TTS_URL}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
            async with client.get(TTS_URL.rstrip("/") + "/ping", allow_redirects=False) as response:
                return {**info, "ok": response.status == 200, "status": response.status}
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        return {**info, "ok": False, "error": str(error)[:200]}


# ---------------------- one-shot speech: name previews ---------------------- #
_TTS_SAY_EMOTION_DEFAULT = "casual_happy"


_TTS_SAY_TIMEOUT_S = 25




