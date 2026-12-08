"""One request, its pieces, and the single worker thread that speaks them."""


from __future__ import annotations

import argparse
import asyncio
import json
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from voice.voice_server import config
from voice.voice_server.engine import ffmpeg_has_libopus, find_ffmpeg, opus_bytes, wav_bytes
from voice.voice_server.config import check_option
from voice.voice_server.engine import VoiceEngine
from voice.voice_server.engine import fish_commit
from voice.voice_server.config import discover_speakers
from voice.voice_server.config import Segment, speakable, split_sentences, split_tagged


@dataclass
class Job:
    task_id: str
    turn_id: Optional[str]
    character_id: Optional[str]
    language: str
    audio_format: str
    segments: list[Segment]          # the tagged runs that have something to speak
    opts: dict
    skipped: int = 0                 # runs left out because they hold only punctuation or symbols
    notes: list[str] = field(default_factory=list)   # request problems reported in the audio's "warning"
    received: float = field(default_factory=time.perf_counter)

    @property
    def turn_mode(self) -> bool:
        return bool(self.turn_id)

    def pieces(self) -> list[list[Segment]]:
        """Turn mode: one piece (every run). Sentence mode: one piece per sentence. A text with nothing to speak is
        one empty piece, answered with SILENT_REPLY_S of silence."""
        if self.turn_mode:
            out = [self.segments] if self.segments else []
        else:
            out = [[Segment(s.tag, sent)] for s in self.segments for sent in split_sentences(s.text) if speakable(sent)]
        return out or [[]]


def parse_job(data: Any) -> Job:
    if not isinstance(data, dict):
        raise ValueError("payload must be an object")
    text = "" if data.get("text") is None else str(data["text"])
    if not text.strip():
        raise ValueError("empty text")
    segs = split_tagged(text)
    spoken = [s for s in segs if speakable(s.text)]
    notes: list[str] = []
    asked = str(data.get("audio_format") or "wav").strip().lower()
    fmt = {"ogg": "opus", "ogg_opus": "opus", "wave": "wav"}.get(asked, asked)
    if fmt not in ("wav", "opus"):
        notes.append(f"audio_format {asked!r} is not supported (wav or opus); sent WAV")
        fmt = "wav"
    opts = {k: check_option(k, data[k]) for k in config.OPTIONS if data.get(k) is not None}
    return Job(task_id=str(data.get("task_id") or uuid.uuid4()), turn_id=(str(data["turn_id"]) if data.get("turn_id") else None),
               character_id=(str(data["character_id"]) if data.get("character_id") else None),
               language=str(data.get("language") or "English"), audio_format=fmt, segments=spoken,
               opts=opts, skipped=len(segs) - len(spoken), notes=notes)


class SingleWorker:
    """One daemon worker thread for every model call (Fish Speech's pipeline is not thread-safe); daemon so Ctrl-C
    exits at once instead of waiting for a synthesis that may still run for many seconds."""

    def __init__(self, name: str = "voice") -> None:
        import queue
        self._jobs: "queue.SimpleQueue[Optional[tuple]]" = queue.SimpleQueue()
        self._closed = False
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._thread.start()

    def submit(self, fn, /, *args: Any, **kwargs: Any):
        from concurrent.futures import Future

        if self._closed:
            raise RuntimeError("the voice worker has shut down")
        fut: "Future" = Future()
        self._jobs.put((fut, fn, args, kwargs))
        return fut

    def _loop(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            fut, fn, args, kwargs = job
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(*args, **kwargs))
            except BaseException as e:  # noqa: BLE001  (handed to the awaiting coroutine)
                fut.set_exception(e)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        import queue
        self._closed = True
        if cancel_futures:
            while True:
                try:
                    job = self._jobs.get_nowait()
                except queue.Empty:
                    break
                if job is not None:
                    job[0].cancel()
        self._jobs.put(None)
        if wait:
            self._thread.join()


# ── The Socket.IO and HTTP server in front of the engine.
class Server:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.speakers = discover_speakers(args.speakers_dir.resolve())
        self.ffmpeg = find_ffmpeg(args.ffmpeg)
        self.opus_ok = bool(self.ffmpeg) and ffmpeg_has_libopus(self.ffmpeg)
        self.engine = VoiceEngine(args, self.speakers, self.ffmpeg)
        self.pool = SingleWorker("voice")
        self.job_lock = asyncio.Lock()   # one request at a time, so a request's sentences stay together
        self.pending = 0
        self.started = time.time()
        self.sio = None
        self._tasks: set[asyncio.Task] = set()
        self.clients: set[str] = set()   # connected Socket.IO sids; work for a client that left is dropped

    def _render(self, job: Job, piece: list[Segment]) -> dict:
        import numpy as np
        t0 = time.perf_counter()
        sp = self.engine.ensure_speaker(job.character_id)
        outs = [self.engine.synth(s.text, s.tag, job.language, job.opts) for s in piece]
        sr = outs[0]["sr"] if outs else self.engine.sample_rate   # every run comes back at this rate
        pcm = np.concatenate([o["pcm"] for o in outs]) if outs else np.zeros(0, dtype=np.int16)
        warns = list(job.notes) + list(dict.fromkeys(o["warning"] for o in outs if o["warning"]))
        if not len(pcm):   # only tags, punctuation or emoji: a short pause
            pcm = np.zeros(int(config.SILENT_REPLY_S * sr), dtype=np.int16)
            warns.append(f"nothing to speak in this text; sent {config.SILENT_REPLY_S:g} s of silence")
        synth_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        fmt = job.audio_format
        if fmt == "opus":
            if not self.opus_ok:
                fmt = "wav"
                warns.append("ffmpeg with libopus not found; sent WAV instead of Opus")
            else:
                try:
                    audio = opus_bytes(pcm, sr, self.ffmpeg, self.args.opus_bitrate)
                except Exception as e:  # noqa: BLE001
                    fmt = "wav"
                    warns.append(f"Opus encoding failed ({e}); sent WAV instead")
        if fmt == "wav":
            audio = wav_bytes(pcm, sr)
        self.engine.requests += 1
        return {"audio": audio, "audio_format": fmt, "sr": sr, "duration": len(pcm) / float(sr),
                "text": " ".join(s.text for s in piece), "emotions": [o["tag"] for o in outs],
                "fallback": [s.tag for s, o in zip(piece, outs) if o["fallback"]],
                "lang": job.language, "character_id": sp.id,
                "synth_s": synth_s, "encode_s": time.perf_counter() - t1, "warning": "; ".join(warns)}

    async def handle(self, sid: str, data: Any) -> None:
        loop = asyncio.get_running_loop()
        try:
            job = parse_job(data)
        except Exception as e:  # noqa: BLE001
            tid = str((data or {}).get("task_id", "")) if isinstance(data, dict) else ""
            await self.sio.emit("error", {"task_id": tid, "error": f"bad request: {e}"}, to=sid)
            return
        pieces = job.pieces()
        self.pending += 1
        await self.sio.emit("task_queued", {"task_id": job.task_id, "turn_id": job.turn_id,
                                            "sentence_count": len(pieces), "queue_position": self.pending - 1},
                            to=sid)
        try:
            if self.engine.state != "ready":
                await self._wait_ready()
            # Without the lock, two sentence-mode requests would alternate sentence by sentence on the one
            # worker (and reload the model every sentence if they asked for different speakers).
            async with self.job_lock:
                for i, piece in enumerate(pieces):
                    if sid not in self.clients:   # it disconnected (a client gives up after its timeout)
                        config.LOG.info("task %s: the client disconnected; %d of %d piece%s not synthesized",
                                 job.task_id[:8], len(pieces) - i, len(pieces), "s" if len(pieces) > 1 else "")
                        return
                    r = await loop.run_in_executor(self.pool, self._render, job, piece)
                    await self._send_audio(sid, job, r, i == len(pieces) - 1)
        except Exception as e:  # noqa: BLE001
            config.LOG.warning("task %s failed: %s: %s", job.task_id[:8], type(e).__name__, e)
            if self.args.verbose:
                traceback.print_exc()
            await self.sio.emit("error", {"task_id": job.task_id, "turn_id": job.turn_id,
                                          "error": f"{type(e).__name__}: {e}"}, to=sid)
        finally:
            self.pending -= 1

    async def _wait_ready(self) -> None:
        while self.engine.state in ("starting", "loading", "warming"):
            await asyncio.sleep(0.2)
        if self.engine.state != "ready":
            raise RuntimeError(f"voice engine unavailable: {self.engine.error or self.engine.state}")

    async def _send_audio(self, sid: str, job: Job, r: dict, last_piece: bool) -> None:
        audio: bytes = r["audio"]
        chunks = [audio[i:i + config.CHUNK_BYTES] for i in range(0, len(audio), config.CHUNK_BYTES)] or [b""]
        total_ms = int((time.perf_counter() - job.received) * 1000)
        base = {"task_id": job.task_id, "turn_id": job.turn_id, "audio_format": r["audio_format"],
                "audio_duration": round(r["duration"], 3), "sample_rate": 48000 if r["audio_format"] == "opus" else r["sr"],
                "text": r["text"], "character_id": r["character_id"],
                "language": job.language, "emotions": r["emotions"], "elapsed_ms": total_ms}
        if r["fallback"]:
            base["fallback_from"] = r["fallback"]
        if r["warning"]:
            base["warning"] = r["warning"]
        for i, chunk in enumerate(chunks):
            msg = dict(base, audio=chunk, is_final=last_piece and i == len(chunks) - 1,
                       chunk_index=i, chunk_count=len(chunks))
            await self.sio.emit("audio_ready", msg, to=sid)
        rtf = r["synth_s"] / r["duration"] if r["duration"] else 0.0
        config.LOG.info("task %s %s %s lang=%s chars=%d -> %.2f s audio, synth %.2f s RTF %.2f, %s %d KB, total %.2f s%s%s",
                 job.task_id[:8], "turn" if job.turn_mode else "sentence", "+".join(r["emotions"]) or "-", r["lang"],
                 len(r["text"]), r["duration"], r["synth_s"], rtf, r["audio_format"], len(audio) // 1024,
                 total_ms / 1000.0, f" ({job.skipped} run{'s' if job.skipped > 1 else ''} without words left out)"
                 if job.skipped and last_piece else "", f" [{r['warning']}]" if r["warning"] else "")

    def characters(self) -> dict:
        cur = self.engine.speaker.id if self.engine.speaker else None
        return {"characters": {sp.id: {"name": sp.name, "language": sp.language,
                                       "emotions": sorted(sp.emotions), "default_emotion": config.DEFAULT_TAG,
                                       "no_clip": sorted(sp.no_clip), "loaded": sp.id == cur}
                               for sp in self.speakers.values()},
                "current": cur}

    def health(self) -> dict:
        e = self.engine
        return {"ok": e.state == "ready", "status": e.state, "error": e.error, "server": config.SERVER_NAME,
                "version": config.SERVER_VERSION, "fish_speech": config.FISH_TAG,
                "fish_speech_commit": fish_commit(Path(self.args.fish_dir).expanduser().resolve()),
                "checkpoint": str(e.checkpoint), "device": e.device, "gpu": e.gpu, "half": e.half,
                "sample_rate": e.sample_rate, "character": e.speaker.id if e.speaker else None,
                "load_s": round(e.load_s, 2), "warmup_s": round(e.warmup_s, 2),
                "uptime_s": round(time.time() - self.started), "requests": e.requests, "pending": self.pending,
                "ffmpeg": self.ffmpeg, "opus": self.opus_ok, "chunk_length": self.args.chunk_length,
                "max_new_tokens": self.args.max_new_tokens, "top_p": self.args.top_p,
                "temperature": self.args.temperature, "repetition_penalty": self.args.repetition_penalty,
                "trim_silence": self.args.trim_silence, "fragment_interval": self.args.fragment_interval,
                **e.notes, **e.vram()}

    def _startup(self) -> None:
        e = self.engine
        try:
            e.load(self.args.character)
            if not self.args.no_warmup:
                e.state = "warming"
                e.warmup()
                config.LOG.info("warm-up done in %.1f s", e.warmup_s)
            e.state = "ready"
            config.LOG.info("ready: %s", json.dumps({k: v for k, v in self.health().items()
                                               if k in ("device", "gpu", "half", "fish_speech", "sample_rate",
                                                        "character", "vram_allocated_mb", "vram_reserved_mb")}))
        except Exception as ex:  # noqa: BLE001
            e.state, e.error = "error", f"{type(ex).__name__}: {ex}"
            config.LOG.error("start-up failed: %s\n%s", e.error, traceback.format_exc())

    async def run(self) -> int:
        from aiohttp import web

        if not self.speakers:
            config.LOG.error("no speakers in %s (each needs character.json and references/emotions.json with its clips; "
                      "run python -m scripts.install)", self.args.speakers_dir)
            return 2
        if self.args.character and self.args.character not in self.speakers:
            config.LOG.error("--character %s not found; have %s", self.args.character, ", ".join(self.speakers))
            return 2
        self.sio = self.socket_server()
        app = web.Application()
        self.sio.attach(app)
        for route, handler in (("/ping", self.ping), ("/api/characters", self.characters_view),
                               ("/api/health", self.health_view), ("/", self.index)):
            app.router.add_get(route, handler)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.5)
        await runner.setup()
        try:
            await web.TCPSite(runner, self.args.host, self.args.port).start()
        except OSError as e:
            config.LOG.error("cannot listen on %s:%d: %s", self.args.host, self.args.port, e)
            await runner.cleanup()
            return 1
        config.LOG.info("%s %s listening on http://%s:%d (speakers: %s)", config.SERVER_NAME, config.SERVER_VERSION, self.args.host,
                 self.args.port, ", ".join(self.speakers))
        try:
            await asyncio.get_running_loop().run_in_executor(self.pool, self._startup)
            if self.engine.state != "ready":
                return 1
            while True:
                await asyncio.sleep(3600)
        finally:   # also on Ctrl-C, which cancels this coroutine
            await self._close(runner)

    def socket_server(self):
        """The Socket.IO server with its three events (connect, disconnect, a request)."""
        import socketio

        sio = socketio.AsyncServer(async_mode="aiohttp", cors_allowed_origins="*" if self.args.cors else None,
                                   max_http_buffer_size=16 * 1024 * 1024, logger=False, engineio_logger=False)

        @sio.on("connect")
        async def _on_connect(sid: str, _environ: Any, _auth: Any = None) -> None:
            self.clients.add(sid)

        @sio.on("disconnect")
        async def _on_disconnect(sid: str, *_reason: Any) -> None:
            self.clients.discard(sid)

        @sio.on("tts_request_gateway")
        async def _on_request(sid: str, data: Any) -> None:
            task = asyncio.create_task(self.handle(sid, data))
            self._tasks.add(task)               # keep a reference until it finishes
            task.add_done_callback(self._tasks.discard)
        return sio

    async def ping(self, _req: Any) -> Any:
        """GET /ping: 'ok' once ready, 503 while the model loads, 500 when it failed."""
        from aiohttp import web

        st = self.engine.state
        if st == "ready":
            return web.Response(text="ok")
        return web.Response(status=503 if st != "error" else 500,
                            text=st if st != "error" else f"error: {self.engine.error}")

    async def characters_view(self, _req: Any) -> Any:
        """GET /api/characters: the speakers of data/voice/, and which one is loaded."""
        from aiohttp import web

        return web.json_response(self.characters(), dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def health_view(self, _req: Any) -> Any:
        """GET /api/health: device, model, VRAM, queue, timings."""
        from aiohttp import web

        return web.json_response(self.health())

    async def index(self, _req: Any) -> Any:
        """GET /: what this server speaks."""
        from aiohttp import web

        return web.Response(text=f"{config.SERVER_NAME} {config.SERVER_VERSION}: GET /ping, /api/characters, /api/health; "
                                 "Socket.IO event tts_request_gateway\n")

    async def _close(self, runner: Any) -> None:
        """Disconnect the Socket.IO clients first: an open websocket (the backend keeps one) would otherwise hold
        aiohttp's shutdown for up to a minute. A synthesis in flight is not waited for (daemon worker thread)."""
        try:
            if self.sio.eio.sockets:
                await asyncio.wait_for(self.sio.eio.disconnect(), 2.0)   # every client, at the Engine.IO level
            await asyncio.wait_for(self.sio.shutdown(), 1.0)
        except Exception:  # noqa: BLE001
            pass
        await runner.cleanup()
