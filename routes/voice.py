"""Voice: one sentence to speech, one utterance to text, the page's speaking signal, sound effects."""

import asyncio
import threading
from typing import Annotated

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import Field, StringConstraints

from conversation.chat import Chat
from content.loader import Content
from content.schemas import Strict
from core.settings import SettingsStore
from channels.voice import MAX_SENTENCE, MAX_UTTERANCE, Recognizer, VoiceError, synthesize


Seconds = Annotated[float, Field(ge=0, le=3600, allow_inf_nan=False)]


class SayIn(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SENTENCE)]
    emotion: str = Field("", max_length=64)


class TimingIn(Strict):
    """Seconds since the person's last sound. Numbers only: nothing said is in it."""
    ended: Seconds  # the page took the speech as finished
    transcribed: Seconds  # its text was there
    first_word: Seconds | None = None  # of the model
    first_sound: Seconds | None = None  # None: nothing was said aloud


class SpeakingIn(Strict):
    speaking: bool


def routes(chat: Chat, content: Content, settings: SettingsStore, http: httpx.AsyncClient) -> APIRouter:
    api = APIRouter()

    recognizer = Recognizer()

    @api.post("/api/voice/say")
    async def say(req: SayIn):
        """One sentence of the reply as WAV. Errors are codes: the page then just stays silent."""
        try:
            s = settings.value
            audio = await synthesize(http, s.tts, content, s.voice, req.text, req.emotion, s.tts_engine, s.speech_language)
        except VoiceError as e:
            return JSONResponse({"code": e.code}, status_code=e.status)
        return Response(audio, media_type="audio/wav", headers={"cache-control": "no-store"})

    @api.post("/api/voice/listen")
    async def listen(request: Request):
        """One utterance (16 kHz mono 16-bit PCM) to text. The transcript is never logged. The page closes the request
        when the speech resumes: the transcription is then dropped. `quick`: see Recognizer."""
        pcm = bytearray()
        async for chunk in request.stream():
            pcm += chunk
            if len(pcm) > MAX_UTTERANCE:
                return JSONResponse({"code": "too_long"}, status_code=413)
        s, gone = settings.value, threading.Event()

        async def closed():  # not request.is_disconnected(): it never sees it behind the app's middleware
            while (await request.receive())["type"] != "http.disconnect":
                pass
            gone.set()
        watcher = asyncio.create_task(closed())
        try:
            text = await asyncio.to_thread(recognizer.transcribe, bytes(pcm), s.speech_language, s.stt_model, s.stt_device, gone)
        except VoiceError as e:
            return JSONResponse({"code": e.code}, status_code=e.status)
        finally:
            watcher.cancel()
        return {"text": text, "quick": recognizer.quick}

    @api.post("/api/voice/timing")
    async def timing(t: TimingIn):
        """How long one spoken turn took, step by step, for the table in the settings."""
        chat.record_voice(t.model_dump())
        return {"recorded": True}

    @api.post("/api/voice/speaking")
    async def voice_speaking(s: SpeakingIn):
        """Sent by the page every few seconds while it plays the companion's voice: the muse and tool results wait."""
        chat.heard_speaking(s.speaking)
        return {"speaking": chat.speaking}

    @api.get("/api/voice")
    def voice_info():
        """What the page needs to decide whether to speak: no request to the speech server."""
        v = content.get("voices", settings.value.voice)
        return {"configured": bool(settings.value.tts.url), "voice": bool(v and v.reference)}

    @api.get("/api/sounds/{name}")
    def sound(name: str):
        rel = content.get("emotions").sounds.get(name, "")
        path = content.asset("emotions", "default", rel)
        return FileResponse(path) if path else Response(status_code=404)

    return api
