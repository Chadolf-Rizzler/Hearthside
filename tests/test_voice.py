"""The voice loop: what the page does with the microphone and the reply (voice.mjs, run with node), a dropped
transcription that stops early, what was heard before a cut-in, and the times kept without any text."""

import asyncio
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
import uvicorn

from channels.voice import Recognizer
from content.loader import DEFAULTS_DIR, Content
from content.schemas import EmotionSet
from conversation.expression import ReplyParser, cut_to_heard
from core.access import COOKIE, access_code
from routes import create_app

EMOTIONS = EmotionSet.model_validate(json.loads(next((DEFAULTS_DIR / "emotions").glob("*.json")).read_text(encoding="utf-8")))


class Page(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_page(self):
        r = subprocess.run(["node", "--test", str(Path(__file__).with_name("voice.mjs"))], capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Emotions(unittest.TestCase):
    def events(self, *chunks):
        parser = ReplyParser(EMOTIONS, [])
        out = [e for c in chunks for e in parser.feed(c)] + parser.feed("", final=True)
        return parser, [e["emotion"] for e in out if e["type"] == "emotion"]

    def test_first_tag_told_then_changes_only(self):
        parser, told = self.events("[neu", "tral] Hi. [joy] Oh! [joy] Yes. [sadness] No.")
        self.assertEqual(told, ["neutral", "joy", "sadness"])  # neutral too: the avatar may still show the last reply's
        self.assertEqual((" ".join(parser.text.split()), parser.emotion), ("Hi. Oh! Yes. No.", "sadness"))
        parser, told = self.events("Hi.")
        self.assertEqual((told, parser.emotion), ([], "neutral"))

    def test_other_names_and_sounds(self):
        for tag, expected in (("pride", "joy"), ("amusement", "teasing"), ("emotion: Angry", "worry"), ("suprise", "surprise"),
                              ("xyzzy", "neutral")):
            self.assertEqual(self.events(f"[{tag}] Hi.")[1], [expected], tag)
        self.assertEqual(self.events("Ha {laugh} yes.")[0].text, "Ha  yes.")  # never read out
        parser = ReplyParser(EMOTIONS.model_copy(update={"sounds": {"laugh": "laugh.wav", "sigh": ""}}), [])
        out = parser.feed("Ha {laughs} yes. {sigh} {tool}", final=True)
        self.assertEqual([e["sound"] for e in out if e["type"] == "sound"], ["laugh"])  # only those that can be heard
        self.assertEqual(parser.text.split(), ["Ha", "yes."])


class Heard(unittest.TestCase):
    def cut(self, raw, *said):
        return cut_to_heard(raw, " ".join(said), EMOTIONS)  # joined with spaces, as speech.js does

    def test_cut_at_the_first_comma(self):
        raw = "Je suis contente, on pourrait parler. Raconte-moi."
        self.assertEqual(self.cut(raw, "Je suis contente,"), "Je suis contente,")
        self.assertEqual(self.cut(raw, "Je suis contente,", "on pourrait parler."), "Je suis contente, on pourrait parler.")
        self.assertEqual(self.cut(raw, "Je suis contente,", "on pourrait parler.", "Raconte-moi."), raw)

    def test_no_space_between_pieces(self):
        raw = "今日は天気がいいですね、散歩に行きませんか。はい。"
        self.assertEqual(self.cut(raw, "今日は天気がいいですね、", "散歩に行きませんか。"), "今日は天気がいいですね、散歩に行きませんか。")

    def test_another_message(self):
        self.assertIsNone(self.cut("Bonjour toi.", "Autre chose."))
        self.assertIsNone(self.cut("Bonjour toi.", ""))


class FakeWhisper:
    """faster-whisper's shape: transcribe() is lazy, each segment is one encode then one decode."""
    encoding = threading.Event()  # an encode has begun
    go = threading.Event()  # lets it end
    decoded = 0
    sure = (0.0, -0.2)  # no_speech_prob, avg_logprob

    def __init__(self, *_a, **_k): pass

    def encode(self, _features):
        FakeWhisper.encoding.set()
        FakeWhisper.go.wait(5)

    def generate_with_fallback(self):
        FakeWhisper.decoded += 1

    def transcribe(self, *_a, **_k):
        def segments():
            self.encode(None)
            self.generate_with_fallback()
            yield SimpleNamespace(text=" bonjour ", no_speech_prob=self.sure[0], avg_logprob=self.sure[1])
        return segments(), None


class Dropped(unittest.TestCase):
    def setUp(self):
        fake = SimpleNamespace(WhisperModel=FakeWhisper)
        patch = mock.patch.dict(sys.modules, {"faster_whisper": fake, "faster_whisper.tokenizer": SimpleNamespace(_LANGUAGE_CODES=["fr"]),
                                              "numpy": mock.MagicMock()})
        patch.start()
        self.addCleanup(patch.stop)
        FakeWhisper.encoding.clear()
        FakeWhisper.go.clear()
        FakeWhisper.decoded = 0
        self.recognizer = Recognizer()

    def start(self, gone):
        out = []
        thread = threading.Thread(target=lambda: out.append(self.recognizer.transcribe(b"\0\0", "fr", "m", "cpu", gone)))
        thread.start()
        self.addCleanup(thread.join, 5)
        return thread, out

    def test_dropped_stops_before_decoding_and_the_next_runs(self):
        gone = threading.Event()
        first, out = self.start(gone)
        self.assertTrue(FakeWhisper.encoding.wait(5))
        gone.set()
        waiting, never = self.start(gone)  # dropped while it waited: never starts
        second, text = self.start(threading.Event())
        FakeWhisper.go.set()
        for t in (first, waiting, second):
            t.join(5)
        self.assertEqual((out, never, text), ([""], [""], ["bonjour"]))
        self.assertEqual(FakeWhisper.decoded, 1)

    def test_only_unsure_text_is_dropped_as_noise(self):
        FakeWhisper.go.set()
        # Measured with the medium model: a sentence with a pause in it, then "Thanks for watching!" over white noise.
        for sure, text in (((0.66, -0.23), "bonjour"), ((0.92, -0.61), ""), ((0.3, -0.77), "bonjour")):
            with self.subTest(sure), mock.patch.object(FakeWhisper, "sure", sure):
                self.assertEqual(self.recognizer.transcribe(b"\0\0", "fr", "m", "cpu", threading.Event()), text)

    def test_cuda_libraries_installed_by_pip_are_loaded_first(self):
        FakeWhisper.go.set()
        packages = {"nvidia.cublas.lib": SimpleNamespace(__path__=["/site"]), "nvidia.cudnn.lib": None}  # None: not installed
        for device, loaded in (("cpu", []), ("cuda", ["/site/libcublas.so.12"])):
            with self.subTest(device), mock.patch.dict(sys.modules, packages), mock.patch("ctypes.CDLL") as load:
                self.assertEqual(Recognizer().transcribe(b"\0\0", "fr", "m", device, threading.Event()), "bonjour")
                self.assertEqual([c.args[0] for c in load.call_args_list], loaded)

    def test_quick_only_when_a_dropped_one_would_not_delay_the_next(self):
        self.assertFalse(self.recognizer.quick)  # not measured yet
        FakeWhisper.go.set()
        self.recognizer.transcribe(b"\0\0", "fr", "m", "cpu", threading.Event())
        self.assertTrue(self.recognizer.quick)
        with mock.patch("channels.voice.QUICK", 0.0):
            self.recognizer.transcribe(b"\0\0", "fr", "m", "cpu", threading.Event())
        self.assertFalse(self.recognizer.quick)


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.app = create_app(Content(self.path / "content"), port, self.path)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=port, log_level="error"))
        self.task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.01)
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", cookies={COOKIE: access_code(self.path)})

    async def asyncTearDown(self):
        await self.http.aclose()
        self.server.should_exit = True
        await self.task

    async def test_a_closed_request_tells_the_recognizer(self):
        seen, begun = [], threading.Event()

        def transcribe(_self, _pcm, _language, _model, _device, gone):
            begun.set()
            seen.append(gone.wait(3))
            return ""
        with mock.patch.object(Recognizer, "transcribe", transcribe):
            request = asyncio.create_task(self.http.post("/api/voice/listen", content=b"\0" * 640))
            await asyncio.to_thread(begun.wait, 3)
            request.cancel()
            for _ in range(200):
                if seen:
                    break
                await asyncio.sleep(0.01)
        self.assertEqual(seen, [True])

    async def test_an_open_request_is_not_dropped(self):
        with mock.patch.object(Recognizer, "transcribe", lambda *a: "" if a[-1].wait(0.5) else "bonjour"):
            r = await self.http.post("/api/voice/listen", content=b"\0" * 640)
        self.assertEqual(r.json(), {"text": "bonjour", "quick": False})

    async def test_times_kept_without_text(self):
        times = {"ended": 0.8, "transcribed": 0.7, "first_word": 1.2, "first_sound": 3.1}
        self.assertEqual((await self.http.post("/api/voice/timing", json=times)).status_code, 200)
        [row] = (await self.http.get("/api/timings")).json()
        self.assertEqual(set(row), {"at", "role", "model", "status", *times})
        self.assertEqual({k: row[k] for k in times} | {"role": row["role"]}, times | {"role": "voice"})
        self.assertEqual(json.loads((self.path / "timings.json").read_text()), [row])
        for bad in ({**times, "text": "secret"}, {**times, "ended": -1}, {**times, "ended": "secret"}):
            self.assertEqual((await self.http.post("/api/voice/timing", json=bad)).status_code, 422)
        self.assertEqual(len((await self.http.get("/api/timings")).json()), 1)

    async def test_old_rows_still_load(self):
        old = {"at": "2026-01-01T00:00:00+00:00", "role": "fast", "model": "m", "first_token": 0.4, "total": 1.0, "status": "done"}
        (self.path / "old").mkdir()
        (self.path / "old" / "timings.json").write_text(json.dumps([old]))
        app = create_app(Content(self.path / "content"), 1, self.path / "old")
        self.assertEqual(list(app.state.chat.timings), [old])


if __name__ == "__main__":
    unittest.main()
