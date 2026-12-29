"""Voices made on the page: what the server refuses (not a WAV, too long, a path for a name), what it never
overwrites without a yes, and what it leaves behind (nothing, after a trial)."""

import base64
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import httpx

from content import voices
from content.loader import Content
from core.access import COOKIE, access_code
from routes import create_app

SPEECH_SERVER = "http://127.0.0.1:9999"


def wav(seconds: float = 5, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\1\0" * int(seconds * rate))
    return out.getvalue()


class Voices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.voices = self.path / "content" / "voices"
        self.temp = self.path / "temp"  # where a trial puts its clip
        self.temp.mkdir()
        patch = mock.patch("tempfile.tempdir", str(self.temp))
        patch.start()
        self.addCleanup(patch.stop)
        self.sent, self.answer = [], httpx.Response(200, content=wav(1))

        def speech_server(request):
            body = json.loads(request.content)
            clip = body.get("ref_audio_path")
            self.sent.append({**body, "existed": bool(clip) and Path(clip).is_file()})
            return self.answer
        self.content = Content(self.path / "content")
        self.app = create_app(self.content, 4228, self.path,
                              httpx.AsyncClient(transport=httpx.MockTransport(speech_server)))
        self.settings = self.path / "settings.json"
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(self.app), base_url="http://127.0.0.1:4228",
                                      cookies={COOKIE: access_code(self.path)})
        self.addAsyncCleanup(self.http.aclose)
        await self.put_settings(tts={"url": SPEECH_SERVER})
        self.before = self.files()

    async def put_settings(self, **patch):
        self.assertEqual((await self.http.put("/api/settings", json=patch)).status_code, 200)

    def files(self) -> set[str]:
        return {p.relative_to(self.voices).as_posix() for p in self.voices.rglob("*") if p.is_file()}

    async def save(self, name="Léa", audio=None, **more):
        body = {"name": name, "text": "Bonjour à tous.", "audio": base64.b64encode(wav() if audio is None else audio).decode(),
                "consent": True, **more}
        return await self.http.post("/api/voices", json=body)

    async def attempt(self, **more):
        body = {"text": "Bonjour à tous.", "audio": base64.b64encode(wav()).decode(), "consent": True, "say": "Un essai.", **more}
        return await self.http.post("/api/voices/try", json=body)

    async def test_saved_and_in_use(self):
        r = await self.save()
        self.assertEqual((r.status_code, r.json()["id"], r.json()["voice"]), (200, "lea", "lea"))
        self.assertEqual(json.loads(self.settings.read_text())["voice"], "lea")
        voice = json.loads((self.voices / "lea.json").read_text(encoding="utf-8"))
        self.assertEqual((voice["name"], voice["reference"]["text"]), ("Léa", "Bonjour à tous."))
        self.assertTrue((self.voices / "lea" / voice["reference"]["audio"]).is_file())
        self.assertEqual([i for i in self.content.issue_list() if "lea" in i["file"]], [])
        self.assertTrue((await self.http.get("/api/voice")).json()["voice"])

    async def test_invalid_files(self):
        lying = bytearray(wav(1))
        lying[40:44] = (16000 * 2 * 5).to_bytes(4, "little")  # the header says 5 s, there is 1 s
        for name, audio, code in (("empty", b"", "clip_format"), ("text", b"not a recording", "clip_format"),
                                  ("header only", wav()[:20], "clip_format"), ("float", wav().replace(b"\x10\0\0\0\1\0", b"\x10\0\0\0\3\0", 1), "clip_format"),
                                  ("telephone", wav(5, 8000), "clip_format"), ("short", wav(2), "clip_length"),
                                  ("long", wav(31), "clip_length"), ("lying header", bytes(lying), "clip_length")):
            with self.subTest(name):
                r = await self.save(audio=audio)
                self.assertEqual((r.status_code, r.json()["code"]), (422, code))
        r = await self.http.post("/api/voices", json={"name": "a", "text": "b", "audio": "é", "consent": True})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.files(), self.before)

    async def test_too_big(self):
        with mock.patch.object(voices, "MAX_CLIP", 1000):
            r = await self.save()
        self.assertEqual((r.status_code, r.json()["code"]), (413, "clip_size"))
        self.assertEqual(self.files(), self.before)

    async def test_what_the_wav_carries_besides_sound_is_dropped(self):
        clip = wav()
        note = b"LIST" + (12).to_bytes(4, "little") + b"INFOsecret! "
        self.assertEqual(voices.check_clip(clip + note, (3, 30)), clip)

    async def test_longest_for_the_speech_server(self):
        await self.put_settings(tts_engine="gpt-sovits")
        self.assertEqual((await self.http.get("/api/voice")).json()["seconds"], [3, 10])
        self.assertEqual((await self.attempt(audio=base64.b64encode(wav(12)).decode())).json()["code"], "clip_length")
        self.assertEqual((await self.save(audio=wav(12))).json()["code"], "clip_length")
        self.assertEqual(self.sent, [])
        await self.put_settings(tts_engine="fish-speech")
        self.assertEqual((await self.save(audio=wav(12))).status_code, 200)

    async def test_names_never_lead_out(self):
        for name, expected in (("../../evil", "evil"), ("/etc/passwd", "etc-passwd"), ("C:\\x", "c-x"), ("..", "voice")):
            with self.subTest(name):
                self.assertEqual((await self.save(name)).json()["id"], expected)
        self.assertEqual({p.name for p in self.path.iterdir()} & {"evil.json", "evil", "etc"}, set())
        for vid in ("..%2f..%2fsettings", "%2e%2e", "..%5csettings", "unknown"):
            with self.subTest(vid):
                self.assertIn((await self.http.delete(f"/api/voices/{vid}")).status_code, (404, 405))
                self.assertIn((await self.http.put(f"/api/voices/{vid}", json={"name": "x"})).status_code, (404, 405))
        self.assertTrue(self.settings.is_file())
        self.assertEqual((await self.save("two\nlines")).status_code, 422)

    async def test_other_scripts_do_not_collide(self):
        ids = [(await self.save(n)).json()["id"] for n in ("美咲", "健太", "Lea", "Léa")]
        self.assertEqual(ids, ["voice", "voice-2", "lea", "lea-2"])
        self.assertEqual([self.content.get("voices", i).name for i in ids], ["美咲", "健太", "Lea", "Léa"])

    async def test_same_name_asks_first(self):
        await self.save()
        item = self.voices / "lea.json"
        old = json.loads(item.read_text(encoding="utf-8"))
        item.write_text(json.dumps({**old, "per_emotion": {"joy": {"audio": "joy.wav", "text": "Oh !"}}}), encoding="utf-8")
        (self.voices / "lea" / "joy.wav").write_bytes(wav())
        self.content.reload()
        kept = {p: (self.voices / p).read_bytes() for p in self.files()}
        r = await self.save("LÉA", wav(6))
        self.assertEqual((r.status_code, r.json()["code"]), (409, "name_taken"))
        self.assertEqual({p: (self.voices / p).read_bytes() for p in self.files()}, kept)
        r = await self.save("LÉA", wav(6), replace=True)
        self.assertEqual((r.status_code, r.json()["id"]), (200, "lea"))
        new = json.loads(item.read_text(encoding="utf-8"))
        self.assertNotIn("per_emotion", new)  # another person's
        # A new file name: GPT-SoVITS keeps what it read under the old one.
        self.assertNotEqual(new["reference"]["audio"], old["reference"]["audio"])
        self.assertEqual([p.name for p in (self.voices / "lea").iterdir()], [new["reference"]["audio"]])

    async def test_a_broken_item_is_not_overwritten(self):
        (self.voices / "lea.json").write_text("{broken")
        self.content.reload()
        self.assertEqual((await self.save()).json()["id"], "lea-2")
        self.assertEqual((self.voices / "lea.json").read_text(), "{broken")

    async def test_failed_write_leaves_nothing(self):
        real = voices.atomic_write

        def full(path, data):
            if Path(path).suffix == ".json":
                raise OSError("disk full")
            real(path, data)
        with mock.patch.object(voices, "atomic_write", full):
            self.assertEqual((await self.save()).status_code, 500)
        self.assertEqual(self.files(), self.before)
        self.assertFalse((self.voices / "lea").exists())

    async def test_trial_leaves_nothing(self):
        r = await self.attempt()
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "audio/wav"))
        self.assertEqual((self.sent[0]["text"], self.sent[0]["references"][0]["text"]), ("Un essai.", "Bonjour à tous."))
        await self.put_settings(tts_engine="gpt-sovits")
        self.assertEqual((await self.attempt()).status_code, 200)
        self.assertTrue(self.sent[1]["existed"])  # it reads the clip from the disk
        self.answer = httpx.Response(500)
        self.assertEqual((await self.attempt()).json()["code"], "tts_failed")
        self.assertEqual(list(self.temp.iterdir()), [])
        self.assertEqual(self.files(), self.before)

    async def test_consent(self):
        for more in ({"consent": False}, {"consent": None}):
            self.assertEqual((await self.save(**more)).status_code, 422)
            self.assertEqual((await self.attempt(**more)).status_code, 422)
        self.assertEqual((self.sent, self.files()), ([], self.before))

    async def test_rename(self):
        await self.save()
        await self.save("Max")
        r = await self.http.put("/api/voices/lea", json={"name": "Léa du soir"})
        self.assertEqual((r.status_code, r.json()["voices"]["lea"], r.json()["voice"]), (200, "Léa du soir", "max"))
        self.assertTrue(self.content.get("voices", "lea").reference)
        self.assertEqual((await self.http.put("/api/voices/lea", json={"name": "max"})).json()["code"], "name_taken")
        self.assertEqual((await self.http.put("/api/voices/lea", json={"name": "LÉA DU SOIR"})).status_code, 200)
        self.assertEqual((await self.http.put("/api/voices/default", json={"name": "x"})).status_code, 404)

    async def test_removing_the_active_voice_goes_back_to_the_default(self):
        await self.save("Max")
        await self.save()
        r = await self.http.delete("/api/voices/max")  # not the active one
        self.assertEqual((r.status_code, r.json()["voice"]), (200, "lea"))
        r = await self.http.delete("/api/voices/lea")
        self.assertEqual((r.status_code, r.json()["voice"]), (200, "default"))
        self.assertEqual(json.loads(self.settings.read_text())["voice"], "default")
        self.assertEqual(self.files(), self.before)
        self.assertFalse((self.voices / "lea").exists())
        self.assertTrue((await self.http.get("/api/voice")).json()["voice"])  # the default one speaks
        self.assertEqual((await self.http.delete("/api/voices/default")).status_code, 404)


if __name__ == "__main__":
    unittest.main()
