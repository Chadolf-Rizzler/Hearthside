"""The rules a regression would break silently: run with `uv run --no-sync python -m unittest discover tests`."""

import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from actions.reminders import next_after
from content.loader import Content
from content.packs import PackError, _check_name, import_pack
from core.settings import SettingsStore
from knowledge.quotes import quoted, turn_words
from routes import create_app

REMOTE = "phone.example.ts.net"


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def app(self) -> TestClient:
        (self.tmp / "data").mkdir(exist_ok=True)
        (self.tmp / "data" / "settings.json").write_text(json.dumps({"remote": [REMOTE]}))
        app = create_app(Content(self.tmp / "content"), 4228, self.tmp / "data")
        return TestClient(app, base_url="http://127.0.0.1:4228")  # no `with`: the background loops stay off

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

    def test_monthly_on_the_31st(self):
        anchor = datetime(2027, 1, 31, 9, 0)
        self.assertEqual(next_after(anchor, "monthly", datetime(2027, 2, 1)), datetime(2027, 2, 28, 9, 0))
        self.assertEqual(next_after(anchor, "monthly", datetime(2027, 3, 1)), datetime(2027, 3, 31, 9, 0))

    def test_settings_never_show_secrets(self):
        store = SettingsStore(self.tmp / "settings.json")
        store.update({"roles": {"fast": {"url": "http://x/v1", "key": "sk-fast-secret"}},
                      "telegram": {"token": "123456:telegram-secret"}, "hermes": {"key": "hermes-secret"},
                      "tools": [{"id": "a", "name": "a", "command": ["x"], "env": {"API": "tool-secret"}}]})
        shown = json.dumps(store.public())
        for secret in ("sk-fast-secret", "telegram-secret", "hermes-secret", "tool-secret"):
            self.assertNotIn(secret, shown)

    def test_welcome_survives_the_installer(self):
        client = self.app()  # writes settings.json first, as the installer does
        self.assertEqual(client.get("/", follow_redirects=False).headers.get("location"), "/welcome")
        self.assertEqual(client.put("/api/settings", json={}).status_code, 200)  # the welcome's Start or Skip
        self.assertNotIn("location", client.get("/", follow_redirects=False).headers)

    def test_cross_origin_refused(self):
        r = self.app().post("/api/chat/stop", headers={"origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_programs_changed_from_this_machine_only(self):
        client = self.app()
        for method, path in (("POST", "/api/tools"), ("PUT", "/api/tools/abcd"),
                             ("PUT", "/api/hermes"), ("PUT", "/api/telegram")):
            self.assertEqual(client.request(method, path, json={}, headers={"host": REMOTE}).status_code, 403, path)
        self.assertEqual(client.post("/api/tools", json={}).status_code, 422)  # local: reaches the route


if __name__ == "__main__":
    unittest.main()
