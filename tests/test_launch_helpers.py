"""Launcher helpers: which hearthside/__main__.py a command line runs, local-only role detection, relative
interpreter paths, what ships in settings.example.json and config/, and when the page opens. Offline."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests._shipped import shipped_bytes # noqa: E402  (what ships, not what onboarding wrote: see tests/_shipped.py)

from hearthside import config  # the modules hearthside/__main__.py is made of
from hearthside import console as hearthside_console

ROOT = Path(__file__).resolve().parents[1]



class LocalRolesTests(unittest.TestCase):
    def test_missing_tools_json_is_not_a_problem(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = config.ROOT
        config.ROOT = Path(tmp.name)
        self.addCleanup(setattr, config, "ROOT", old)
        self.assertEqual(config.load_tools(), (None, None))


class ShippedSettingsTests(unittest.TestCase):
    def test_example_uses_relative_interpreters(self):
        cfg = json.loads((ROOT / "config" / "settings.example.json").read_text("utf-8"))
        for value in (cfg["app_python"],):
            self.assertFalse(Path(value).is_absolute(), value)
            self.assertTrue(str(hearthside_console.resolve(value)).startswith(str(ROOT)))

    def test_ports_are_distinct(self):
        cfg = json.loads((ROOT / "config" / "settings.example.json").read_text("utf-8"))
        ports = [cfg["brain_port"], cfg["chat_port"], cfg["embedder"]["port"], cfg["tts"]["port"]]
        self.assertEqual(len(set(ports)), len(ports))

    def test_shipped_identity_is_neutral(self):
        cfg = json.loads(shipped_bytes("config/settings.example.json").decode("utf-8-sig"))["app"]
        self.assertEqual(cfg["user_name"], "User")
        self.assertEqual(cfg["city"], "")
        self.assertFalse(cfg["onboarded"])


class PageOpenerTests(unittest.TestCase):
    """The browser opens once, when speech answers. A first start after the setup can take longer than speech's 90 s
    start timeout (new environments spend a minute or more on their first imports): the page still opens then."""

    def test_the_page_opens_once_when_speech_answers_even_after_its_timeout(self):
        speech, opened = SimpleNamespace(state="timeout"), []
        page = hearthside_console.PageOpener("http://localhost:53000", speech, opener=opened.append)
        self.assertFalse(page.check())                       # yellow row: still starting, nothing to open yet
        speech.state = "up"
        self.assertTrue(page.check())
        self.assertFalse(page.check())
        self.assertEqual(opened, ["http://localhost:53000"])

    def test_no_browser_never_opens_it(self):
        opened = []
        page = hearthside_console.PageOpener("http://localhost:53000", SimpleNamespace(state="up"), enabled=False,
                                 opener=opened.append)
        self.assertFalse(page.check())
        self.assertEqual(opened, [])


if __name__ == "__main__":
    unittest.main()
