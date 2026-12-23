"""Voice: one sentence to speech, one utterance to text, the page's speaking signal, sound effects."""

import asyncio
import tempfile
import threading
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import Base64Bytes, Field, StringConstraints, ValidationError

from conversation.chat import Chat
from content.loader import Content
from content.schemas import Strict
from content.voices import MAX_CLIP, ClipError, check_clip, remove_voice, rename_voice, save_voice
from core.settings import SettingsStore
from channels.voice import CLIP_LENGTHS, MAX_SENTENCE, MAX_UTTERANCE, Recognizer, VoiceError, imitate, synthesize

from routes import invalid


Seconds = Annotated[float, Field(ge=0, le=3600, allow_inf_nan=False)]
Words = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SENTENCE)]


class SayIn(Strict):
    text: Words
    emotion: str = Field("", max_length=64)


class TimingIn(Strict):
    """Seconds since the person's last sound. Numbers only: nothing said is in it."""
    ended: Seconds  # the page took the speech as finished
    transcribed: Seconds  # its text was there
    first_word: Seconds | None = None  # of the model
    first_sound: Seconds | None = None  # None: nothing was said aloud


class SpeakingIn(Strict):
    speaking: bool


class RenameIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\r\n]*$")]


class ClipIn(Strict):
    """A recording and its words, in the body: a query would end up in the access log."""
    text: Words
    audio: Base64Bytes
    consent: Literal[True]  # the person recorded agrees


class TryIn(ClipIn):
    say: Words


class VoiceIn(ClipIn, RenameIn):
    replace: bool = False  # the voice that already has this name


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
        return {"configured": bool(settings.value.tts.url), "voice": bool(v and v.reference),
                "seconds": CLIP_LENGTHS[settings.value.tts_engine]}  # of a clip, shortest and longest

    # --- voices made on the page (content/voices.py) ---

    async def read_clip(request: Request, model: type[ClipIn]) -> tuple[ClipIn, bytes]:
        """The request and its recording, checked. Read by hand: the size is refused before it is all in memory."""
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_CLIP * 4 // 3 + 100_000:  # base64, and the texts
                raise ClipError("clip_size", 413)
        req = model.model_validate_json(bytes(body))
        return req, check_clip(req.audio, CLIP_LENGTHS[settings.value.tts_engine])

    def refused(e: Exception) -> JSONResponse:
        if isinstance(e, ValidationError):
            return invalid(e.errors())
        if isinstance(e, OSError):
            return JSONResponse({"code": "not_saved"}, status_code=500)
        return JSONResponse({"code": e.code}, status_code=e.status)

    def voice_list(**more) -> dict:
        return {**more, "voice": settings.value.voice,
                "voices": {i: content.get("voices", i).name for i in content.ids("voices")}}

    @api.post("/api/voices/try")
    async def voice_try(request: Request):
        """One sentence in a voice not saved: its clip is only on the disk while the speech server works."""
        try:
            req, clip = await read_clip(request, TryIn)
            s = settings.value
            with tempfile.TemporaryDirectory(prefix="hearthside-") as folder:
                path = Path(folder) / "clip.wav"
                path.write_bytes(clip)
                audio = await imitate(http, s.tts, path, req.text, req.say, s.tts_engine, s.speech_language)
        except (ValidationError, ClipError, VoiceError, OSError) as e:
            return refused(e)
        return Response(audio, media_type="audio/wav", headers={"cache-control": "no-store"})

    @api.post("/api/voices")
    async def voice_save(request: Request):
        """Saves the voice and puts it in use."""
        try:
            req, clip = await read_clip(request, VoiceIn)
            voice_id = save_voice(content, req.name, req.text, clip, req.replace)
            settings.update({"voice": voice_id})
        except (ValidationError, ClipError, OSError) as e:
            return refused(e)
        return voice_list(id=voice_id)

    @api.put("/api/voices/{voice_id}")
    async def voice_rename(voice_id: str, req: RenameIn):
        try:
            rename_voice(content, voice_id, req.name)
        except (ClipError, OSError) as e:
            return refused(e)
        return voice_list()

    @api.delete("/api/voices/{voice_id}")
    async def voice_remove(voice_id: str):
        try:
            remove_voice(content, voice_id)
            if settings.value.voice == voice_id:
                settings.update({"voice": "default"})
        except (ClipError, OSError) as e:
            return refused(e)
        return voice_list()

    @api.get("/api/sounds/{name}")
    def sound(name: str):
        rel = content.get("emotions").sounds.get(name, "")
        path = content.asset("emotions", "default", rel)
        return FileResponse(path) if path else Response(status_code=404)

    return api
