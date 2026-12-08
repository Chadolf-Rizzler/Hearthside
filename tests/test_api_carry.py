"""Regression tests for the STT carry lifecycle in voice/dialog.py, the dialog classes lifted out of the
gateway sources by AST so the speech stack (torch, faster-whisper, FastAPI) is never imported."""
import ast
import asyncio
import base64
import logging
import re
import time
import unittest
import uuid
from collections import deque
from datetime import datetime
from typing import List, Optional, Tuple

import numpy as np

from voice import sentences as stt_carry # noqa: E402
from tests._gateway_sources import SOURCE

SRC = SOURCE.read_text(encoding="utf-8")
_TREE = ast.parse(SRC)
_MIXINS = {"BrainClient", "TTSClient", "DialogState", "DialogAudio", "DialogCommit", "DialogBrain",
           "DialogTts", "DialogInterrupt", "DialogControls"}
_CHUNKS = []
for node in _TREE.body:
    if isinstance(node, ast.ClassDef) and node.name in _MIXINS:
        _CHUNKS.append(ast.get_source_segment(SRC, node))
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {"_now_ms", "_is_trivial_utterance"}:
        _CHUNKS.append(ast.get_source_segment(SRC, node))
    elif isinstance(node, ast.Assign) and any(getattr(t, "id", None) in ("_WORD_RE", "_SFX_QUEUE") for t in node.targets):
        _CHUNKS.append(ast.get_source_segment(SRC, node))
# DialogSession last: its bases are the mixins collected above
_CHUNKS.append(next(ast.get_source_segment(SRC, node) for node in _TREE.body
                    if isinstance(node, ast.ClassDef) and node.name == "DialogSession"))


class _NoGrad:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Torch:
    @staticmethod
    def no_grad():
        return _NoGrad()

    @staticmethod
    def from_numpy(x):
        return x


class _Prob:
    def __init__(self, v):
        self.v = v

    def item(self):
        return self.v


class _Vad:
    prob = 0.0

    def __call__(self, x, sr):
        return _Prob(self.prob)

    def reset_states(self):
        pass


VAD = _Vad()
ASR_CALLS = []


async def _asr_async(audio):
    n = len(audio) // 512
    ASR_CALLS.append(n)
    await asyncio.sleep(0)
    return f"spoken words across {n} frames", f"<|en|>spoken words across {n} frames"


class _Sio:
    def __init__(self, *a, **k):
        self.emitted = []
        self.call_impl = None

    def on(self, *a, **k):
        if len(a) >= 2:
            return None
        return lambda f: f

    def event(self, f):
        return f

    async def emit(self, evt, payload=None):
        self.emitted.append((evt, payload))

    async def call(self, evt, payload=None, timeout=None):
        self.emitted.append((evt, payload))
        if self.call_impl:
            return await self.call_impl()
        return {"ok": True}

    async def connect(self, *a, **k):
        pass

    async def disconnect(self):
        pass


class _SocketIO:
    AsyncClient = _Sio


class _Extractor:
    current_emotion_key = None

    def reset(self):
        pass

    def feed(self, t):
        return []

    def flush(self):
        return []


class _Splitter:
    def reset(self):
        pass

    def flush(self):
        return []

    def feed(self, t):
        return []


class _WS:
    client = None

    def __init__(self):
        self.sent = []

    async def send_json(self, o):
        self.sent.append(o)


NS = dict(asyncio=asyncio, time=time, uuid=uuid, base64=base64, re=re, np=np, deque=deque, datetime=datetime,
          List=List, Optional=Optional, Tuple=Tuple, torch=_Torch, vad_model=VAD, _asr_async=_asr_async,
          socketio=_SocketIO, SurfaceSpeechExtractor=_Extractor, DeepSpeechExtractor=_Extractor,
          StreamingSplitter=_Splitter, stt_carry=stt_carry,
          logger=logging.getLogger("test_api_carry"), WebSocket=object, BRAIN_URL="x", TTS_URL="y",
          TTS_CHARACTER_ID="c", TTS_AUDIO_FORMAT="wav", prefix_emotion=lambda *a, **k: "",
          parse_sfx_delta=lambda *a, **k: None, resolve_sfx=lambda *a, **k: None, pause_after=lambda *a, **k: 0.0)
exec(compile("\n\n".join(_CHUNKS), "api_extract", "exec"), NS)
DialogSession = NS["DialogSession"]
FRAME = np.zeros(512, dtype=np.float32)


def new_session():
    s = DialogSession(_WS())
    s.brain._connected = True
    s.tts._connected = False
    return s


async def frames(s, n, prob):
    VAD.prob = prob
    for _ in range(n):
        await s._on_frame(FRAME)
        await asyncio.sleep(0)


def msgs(s):
    return [(e, p.get("text"), p.get("turn_id")) for e, p in s.brain.sio.emitted if e in ("message", "inject")]


async def force_commit(s, n=938):
    await frames(s, n, 0.9)
    return s._committed_turn_id


def run(coro):
    return asyncio.run(coro)


class CarryLifecycleTests(unittest.TestCase):
    def setUp(self):
        ASR_CALLS.clear()

    def test_speaking_force_commit_runs_fresh_asr_over_all_frames(self):
        async def main():
            s = new_session()
            await frames(s, 625, 0.9)
            await frames(s, 1, 0.1)      # short pause -> partial over 626 frames
            await asyncio.sleep(0.01)
            self.assertEqual(s._state, "SHORT_PAUSE")
            await frames(s, 320, 0.9)    # resume; cross the 30 s cap while SPEAKING
            self.assertEqual(ASR_CALLS[-1], 938)
            sent = msgs(s)
            self.assertTrue(sent[-1][1].endswith("spoken words across 938 frames"))
            self.assertEqual(s._carry_text, "spoken words across 938 frames")
            self.assertIn(sent[-1][2], s._carry_turn_ids)
            # the continuation carries the text once
            await frames(s, 94, 0.9)
            await frames(s, 1, 0.1)
            await asyncio.sleep(0.01)
            last = msgs(s)[-1][1]
            self.assertTrue(last.startswith("spoken words across 938 frames spoken words across "), last)
            self.assertEqual(last.count("spoken words across 938 frames"), 1)
        run(main())

    def test_protect_of_carry_turn_clears_and_snapshots(self):
        async def main():
            s = new_session()
            x = await force_commit(s)
            self.assertTrue(s._carry_text)
            await s._protect_after_first_audio(x, delay=0)
            self.assertEqual(s._carry_text, "")
            self.assertEqual(s._carry_turn_ids, set())
            self.assertEqual(s._carry_snapshot[0], x)
            self.assertTrue(s._protected)
            await s._on_ai_event("end", {"turn_id": x})
            self.assertIsNone(s._carry_snapshot)
        run(main())

    def test_protect_not_acknowledged_keeps_carry(self):
        async def timeout():
            raise asyncio.TimeoutError("ack timeout")

        async def main():
            for label, setup in (("timeout", lambda s: setattr(s.brain.sio, "call_impl", timeout)),
                                 ("disconnected", lambda s: setattr(s.brain, "_connected", False)),
                                 ("nack", lambda s: setattr(s.brain.sio, "call_impl", (lambda: asyncio.sleep(0, result={"ok": False}))))):
                s = new_session()
                x = await force_commit(s)
                text = s._carry_text
                setup(s)
                await s._protect_after_first_audio(x, delay=0)
                self.assertEqual(s._carry_text, text, label)
                self.assertIn(x, s._carry_turn_ids, label)
                s.brain.sio.call_impl = None
                s.brain._connected = True
                await frames(s, 40, 0.9)
                await frames(s, 1, 0.1)
                await asyncio.sleep(0.01)
                self.assertTrue(msgs(s)[-1][1].startswith(text), label)
        run(main())

    def test_error_before_protect_keeps_carry(self):
        async def main():
            s = new_session()
            x = await force_commit(s)
            await s._on_ai_event("error", {"turn_id": x})
            await s._on_ai_event("end", {"turn_id": x})
            self.assertTrue(s._carry_text)
            self.assertIn(x, s._carry_error_turns)
        run(main())

    def test_error_after_protect_restores_snapshot(self):
        async def main():
            s = new_session()
            x = await force_commit(s)
            text = s._carry_text
            await s._protect_after_first_audio(x, delay=0)
            self.assertEqual(s._carry_text, "")
            await s._on_ai_event("error", {"turn_id": x})
            self.assertEqual(s._carry_text, text)
            self.assertIsNone(s._carry_snapshot)
        run(main())

    def test_typed_text_carries_and_inject_does_not(self):
        async def main():
            s = new_session()
            await force_commit(s)
            text = s._carry_text
            await s.on_text({"type": "inject", "text": "(operator note)"})
            self.assertEqual(msgs(s)[-1][1], "(operator note)")
            await s.on_text({"type": "text", "text": "typed follow-up"})
            self.assertEqual(msgs(s)[-1][1], text + " typed follow-up")
            t = s._committed_turn_id
            self.assertIn(t, s._carry_turn_ids)
            await s._protect_after_first_audio(t, delay=0)
            self.assertEqual(s._carry_text, "")
        run(main())

    def test_offline_force_commit_is_not_carried(self):
        async def main():
            s = new_session()
            s.brain._connected = False
            await force_commit(s)
            self.assertEqual(s._carry_text, "")
            self.assertEqual(s._carry_turn_ids, set())
        run(main())

    def test_force_commit_during_inflight_protect_is_not_recarried(self):
        async def main():
            s = new_session()
            await frames(s, 900, 0.9)
            await frames(s, 1, 0.1)
            await asyncio.sleep(0.01)
            # long pause commits X (POST_COMMIT); protect of X starts and stalls
            s.LONG_PAUSE_MS = 32
            await frames(s, 3, 0.1)
            await asyncio.sleep(0.01)
            x = s._committed_turn_id
            self.assertEqual(s._state, "POST_COMMIT")
            gate = asyncio.Event()

            async def slow():
                await gate.wait()
                return {"ok": True}
            s.brain.sio.call_impl = slow
            task = asyncio.create_task(s._protect_after_first_audio(x, delay=0))
            await asyncio.sleep(0.01)
            self.assertEqual(s._protect_inflight, x)
            await frames(s, 60, 0.1)     # silence pushes the utterance past the cap while protect is in flight
            self.assertEqual(s._carry_text, "")
            gate.set()
            await task
            self.assertTrue(s._protected)
            self.assertEqual(s._carry_text, "")
        run(main())

    def test_wipe_clears_carry_state(self):
        async def main():
            s = new_session()
            await force_commit(s)
            s._carry_snapshot = ("t", "x")
            s._reset_utterance()
            self.assertTrue(s._carry_text)  # utterance reset alone keeps the carry
            s._carry_text = ""
            s._carry_turn_ids.clear()
            s._carry_error_turns.clear()
            s._carry_snapshot = None
            self.assertEqual(s._carry_text, "")
        run(main())


if __name__ == "__main__":
    unittest.main()
