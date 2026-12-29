"""The rules a regression would break silently: run with `uv run --no-sync python -m unittest discover tests`."""

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from actions.reminders import next_after
from content.avatar import describe
from content.loader import OLD_DEFAULTS, Content
from content.packs import PackError, _check_name, import_pack
from core.access import COOKIE, access_code
from core.settings import SettingsStore
from knowledge.quotes import quoted, turn_words
from routes import create_app

REMOTE = "phone.example.ts.net"


class Rules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def app(self) -> TestClient:
        (self.tmp / "data").mkdir(exist_ok=True)
        (self.tmp / "data" / "settings.json").write_text(json.dumps({"remote": [REMOTE]}))
        app = create_app(Content(self.tmp / "content"), 4228, self.tmp / "data")
        return TestClient(app, base_url="http://127.0.0.1:4228",  # no `with`: the background loops stay off
                          cookies={COOKIE: access_code(self.tmp / "data")})

    def test_quote_must_come_from_this_turn(self):
        said = [("user", "remind me to call Ana"), ("assistant", "done"), ("user", "thanks")]
        words = turn_words(said)
        self.assertEqual(words, ["thanks"])
        self.assertFalse(quoted("call Ana", words))  # an earlier, handled request grounds nothing
        self.assertTrue(quoted("thanks", words))
        self.assertFalse(quoted("th", words))  # too short to mean anything

    def test_pack_paths(self):
        for bad in ("avatars/../x.json", "/avatars/x.json", "avatars\\x.json", "avatars/.hidden.json", "nope/x.json"):
            self.assertIsNotNone(_check_name(bad), bad)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../evil.json", "{}")
        with self.assertRaises(PackError) as e:
            import_pack(Content(self.tmp / "content"), buf.getvalue())
        self.assertEqual(e.exception.status, 422)
        self.assertFalse((self.tmp / "evil.json").exists())

    def test_older_packs_and_voices_still_load(self):
        content = Content(self.tmp / "content")
        voice = {"name": "Lea", "per_emotion": {"joy": {"audio": "joy.wav", "text": "Oh !"}}}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("emotions/default.json", json.dumps({"emotions": [{"id": "bliss", "sound": "laugh"}], "sounds": {"laugh": ""}}))
            zf.writestr("voices/lea.json", json.dumps(voice))
        self.assertEqual(import_pack(content, buf.getvalue())["imported"], ["voices/lea.json"])
        self.assertFalse((self.tmp / "content" / "emotions").exists())
        self.assertEqual((content.get("voices", "lea").name, content.issues), ("Lea", []))
        avatar = self.tmp / "content" / "avatars" / "default.json"
        avatar.write_text(json.dumps({**json.loads(avatar.read_text()), "expressions": {"pride": "happy", "joy": "relaxed"}}))
        content.reload()  # a correction for an emotion that is gone: ignored, not a problem to report
        self.assertEqual(content.issues, [])
        self.assertEqual(describe(content, "default")["mapping"]["expressions"]["joy"], {"name": "relaxed", "from": "manual"})

    def test_monthly_on_the_31st(self):
        anchor = datetime(2027, 1, 31, 9, 0)
        self.assertEqual(next_after(anchor, "monthly", datetime(2027, 2, 1)), datetime(2027, 2, 28, 9, 0))
        self.assertEqual(next_after(anchor, "monthly", datetime(2027, 3, 1)), datetime(2027, 3, 31, 9, 0))

    def test_settings_never_show_secrets(self):
        store = SettingsStore(self.tmp / "settings.json")
        store.update({"roles": {"fast": {"url": "http://x/v1", "key": "sk-fast-secret"}},
                      "telegram": {"token": "123456:telegram-secret"}, "hermes": {"key": "hermes-secret"}, "home": {"token": "home-secret"},
                      "tools": [{"id": "a", "name": "a", "command": ["x"], "env": {"API": "tool-secret"}}]})
        shown = json.dumps(store.public())
        for secret in ("sk-fast-secret", "telegram-secret", "hermes-secret", "home-secret", "tool-secret"):
            self.assertNotIn(secret, shown)

    def test_welcome_survives_the_installer(self):
        client = self.app()  # writes settings.json first, as the installer does
        self.assertEqual(client.get("/", follow_redirects=False).headers.get("location"), "/welcome")
        self.assertEqual(client.put("/api/settings", json={"welcomed": False, "user_name": "A"}).status_code, 200)  # one of its steps
        self.assertEqual(client.get("/", follow_redirects=False).headers.get("location"), "/welcome")
        self.assertEqual(client.put("/api/settings", json={}).status_code, 200)  # any other save
        self.assertNotIn("location", client.get("/", follow_redirects=False).headers)

    def test_old_role_fields_load_and_city_saves(self):
        client = self.app()
        old = {"roles": {"fast": {"url": "http://x/v1", "key": "sk-old", "model": "m", "timeout": 30}}}
        (self.tmp / "data" / "settings.json").write_text(json.dumps(old))
        store = SettingsStore(self.tmp / "data" / "settings.json")
        self.assertEqual((store.value.roles.fast.key, store.value.roles.fast.timeout), ("sk-old", 30))
        store.update({"roles": {"fast": {"url": "http://x/v1", "model": "n"}}})  # the page no longer sends key, timeout
        self.assertEqual(store.value.roles.fast.key, "sk-old")
        store.update({"roles": {"muse": {"same_as_fast": True, "model": "small"}}})
        store.update({"roles": {"fast": {"url": "http://y/v1", "key": "sk-new"}}})  # follows a later fast change
        self.assertEqual((store.value.roles.muse.url, store.value.roles.muse.key), ("http://y/v1", "sk-new"))
        self.assertEqual(client.put("/api/settings", json={"city": "Lyon"}).json()["city"], "Lyon")
        self.assertEqual(json.loads((self.tmp / "data" / "settings.json").read_text())["city"], "Lyon")

    def test_persona_editing(self):
        client = self.app()
        r = client.post("/api/personalities", json={"name": "Ana Bell", "gender": "female", "text": "You are Ana."}).json()
        self.assertEqual(r["id"], "ana-bell")
        client.put("/api/settings", json={"personality": "ana-bell", "user_gender": "male"})
        system = client.app.state.chat.prompt()[0]["content"]
        self.assertIn("You are Ana.", system)
        self.assertIn("You are a woman.", system)
        self.assertIn("The person is a man.", system)
        self.assertEqual(client.put("/api/personalities/ana-bell", json={"name": "Ana", "text": "You are Ana, still."}).status_code, 200)
        self.assertEqual(client.delete("/api/personalities/default").status_code, 400)  # the fallback stays
        self.assertEqual(client.delete("/api/personalities/ana-bell").status_code, 200)
        self.assertEqual(client.get("/api/settings").json()["personality"], "default")  # it was the one in use

    def test_default_avatar_ships_and_stays(self):
        client = self.app()
        shown = client.get("/api/avatar").json()
        self.assertEqual((shown["id"], shown["type"], shown["issues"]), ("default", "vrm", []))
        self.assertEqual(client.get(shown["model"]).content[:4], b"glTF")
        self.assertFalse(client.delete("/api/avatars/default").json()["removed"])
        client.put("/api/settings", json={"avatar": "none"})
        self.assertEqual(client.get("/api/avatar").json()["model"], "")  # the scene can still be left empty
        client.delete("/api/avatars/none")
        self.assertEqual(client.get("/api/settings").json()["avatar"], "default")

    def test_untouched_old_defaults_get_the_current_ones(self):
        user = self.tmp / "content"
        for kind, old in (("avatars", {"name": "No avatar", "type": "live2d"}), ("voices", OLD_DEFAULTS["voices"][1])):
            (user / kind).mkdir(parents=True)
            (user / kind / "default.json").write_text(json.dumps(old))
        (user / "personalities").mkdir()
        persona = user / "personalities" / "default.md"
        persona.write_bytes(b"old\r\ntext\r\n")  # as git writes it on Windows
        self.enterContext(mock.patch.dict(OLD_DEFAULTS, personalities=(hashlib.sha256(b"old\ntext\n").hexdigest(),)))
        (user / "avatars" / "none.json").write_text('{"name": "Mine", "type": "live2d"}')
        content = Content(user)
        self.assertEqual(content.issues, [])
        self.assertTrue(content.asset("avatars", "default", content.get("avatars").model))
        self.assertEqual({content.get(c).name for c in ("avatars", "voices", "personalities")}, {"Vita"})  # one character
        persona.write_text("---\nname: Zoe\n---\nMine.")
        self.assertEqual(Content(user).get("personalities").name, "Zoe")
        self.assertEqual(content.get("avatars", "none").name, "Mine")  # the person's own file is kept
        edited = {"name": "My own", "type": "live2d"}
        (user / "avatars" / "default.json").write_text(json.dumps(edited))
        self.assertEqual(Content(user).get("avatars").name, "My own")

    def test_gpt_sovits_request(self):
        import asyncio, httpx, wave
        from channels.voice import synthesize
        from conversation.llm import Role
        content = Content(self.tmp / "content")
        folder = self.tmp / "content" / "voices" / "v"
        folder.mkdir(parents=True)
        with wave.open(str(folder / "ref.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 16000 * 4)
        (self.tmp / "content" / "voices" / "v.json").write_text(json.dumps({"name": "V", "reference": {"audio": "ref.wav", "text": "Bonjour."}}))
        content.reload()
        seen = {}

        def answer(request):
            seen.update(url=str(request.url), body=json.loads(request.content))
            return httpx.Response(200, content=b"RIFF....WAVE")
        http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        audio = asyncio.run(synthesize(http, Role(url="http://127.0.0.1:9880"), content, "v", "Salut", "gpt-sovits", "fr"))
        self.assertTrue(audio.startswith(b"RIFF"))
        self.assertEqual(seen["url"], "http://127.0.0.1:9880/tts")
        self.assertEqual((seen["body"]["text_lang"], seen["body"]["prompt_text"]), ("auto", "Bonjour."))  # French: not GPT-SoVITS's
        self.assertEqual(seen["body"]["ref_audio_path"], str((folder / "ref.wav").resolve()))

    def test_cross_origin_refused(self):
        r = self.app().post("/api/chat/stop", headers={"origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_programs_changed_from_this_machine_only(self):
        client = self.app()
        for method, path in (("POST", "/api/tools"), ("PUT", "/api/tools/abcd"),
                             ("PUT", "/api/hermes"), ("PUT", "/api/telegram")):
            self.assertEqual(client.request(method, path, json={}, headers={"host": REMOTE}).status_code, 403, path)
        self.assertEqual(client.post("/api/tools", json={}).status_code, 422)  # local: reaches the route

    def test_installer_choices_and_engine_switch(self):
        from setup.install import Installer
        asked = []

        def make(**kw):
            return Installer(self.tmp, self.tmp / "data", self.tmp / "fish-speech", ["voice", "tts"], False, False, True,
                             out=lambda line: None, pick=lambda q, options, default: asked.append(q) or default, **kw)
        i = make()
        i.choices("whisper-medium")  # nothing given: asked, the recommendation kept
        self.assertEqual((i.whisper, i.engine, len(asked)), ("whisper-medium", "fish-speech", 2))
        i = make(whisper="whisper-small", engine="gpt-sovits")
        i.choices("whisper-medium")  # the flags: not asked
        self.assertEqual((i.whisper, i.engine, len(asked)), ("whisper-small", "gpt-sovits", 2))
        i.settings({"tts": {"url": "http://127.0.0.1:8080"}, "tts_engine": "fish-speech"}, only_if_default=True)
        i.settings({"tts": {"url": "http://127.0.0.1:9880"}, "tts_engine": "gpt-sovits"}, only_if_default=True)
        saved = SettingsStore(self.tmp / "data" / "settings.json").value  # the installer's own server is replaced
        self.assertEqual((saved.tts.url, saved.tts_engine), ("http://127.0.0.1:9880", "gpt-sovits"))
        SettingsStore(self.tmp / "data" / "settings.json").update({"tts": {"url": "http://box:1234"}})
        i.settings({"tts": {"url": "http://127.0.0.1:8080"}, "tts_engine": "fish-speech"}, only_if_default=True)
        saved = SettingsStore(self.tmp / "data" / "settings.json").value  # one the person chose is kept
        self.assertEqual((saved.tts.url, saved.tts_engine), ("http://box:1234", "gpt-sovits"))


if __name__ == "__main__":
    unittest.main()
