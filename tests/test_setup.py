"""The installer and the launcher: the same messages from both, a command under each failure, and the next free
port when 4228 is taken."""

import contextlib
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
from fastapi.testclient import TestClient

from core import hearthside, ports
from core.access import COOKIE, access_code
from core.settings import SettingsStore
from knowledge.embeddings import rerank_ready
from setup import install, launch
from setup.messages import LANGUAGES, Messages, language, require_python

PROJECT = Path(__file__).resolve().parents[1]


def busy() -> socket.socket:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))  # held, and refusing connections: nothing to wait for
    return s


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.data.mkdir()
        self.content = Path(tmp.name) / "content"  # filled with the defaults when read: never the project's
        self.lines: list[str] = []


class Port(Base):
    def setUp(self):
        super().setUp()
        self.other = busy()
        self.addCleanup(self.other.close)
        self.taken = self.other.getsockname()[1]
        with busy() as s:
            self.free = s.getsockname()[1]
        (self.data / "settings.json").write_text(json.dumps({"port": self.taken}))

    def range(self, first: int, last: int):
        return mock.patch.multiple(ports, PORT=first, LAST_PORT=last)

    def test_app_takes_the_next_one_and_its_origins_follow(self):
        apps = []
        real = hearthside.create_app
        with (self.range(self.free, self.free), mock.patch.multiple(hearthside, DATA_DIR=self.data, CONTENT_DIR=self.content),
              mock.patch.object(hearthside, "loopback_sockets", lambda port: []),
              mock.patch.object(hearthside.uvicorn, "Server"),
              mock.patch.object(hearthside, "create_app", lambda *a: apps.append(real(*a)) or apps[0])):
            hearthside.main()
        self.assertEqual(json.loads((self.data / "settings.json").read_text())["port"], self.free)
        client = TestClient(apps[0], base_url=f"http://127.0.0.1:{self.free}", cookies={COOKIE: access_code(self.data)})
        for port, status in ((self.free, 200), (self.taken, 403)):
            r = client.post("/api/chat/stop", headers={"origin": f"http://127.0.0.1:{port}"})
            self.assertEqual(r.status_code, status, port)

    def test_launcher_writes_it_and_opens_it(self):
        launcher = mock.Mock(**{"return_value.start_all.return_value": True})
        with (self.range(self.free, self.free), mock.patch.multiple(launch, DATA_DIR=self.data, CONTENT_DIR=self.content),
              mock.patch.object(launch, "Launcher", launcher), mock.patch.object(launch.webbrowser, "open") as browser,
              mock.patch.object(launch.signal, "signal"), contextlib.redirect_stdout(io.StringIO()) as out):
            self.assertEqual(launch.main(["check"]), 0)
            self.assertEqual(SettingsStore(self.data / "settings.json").value.port, self.taken)  # check changes nothing
            self.assertEqual(launch.main(["start"]), 0)
        self.assertEqual(SettingsStore(self.data / "settings.json").value.port, self.free)
        browser.assert_called_once_with(f"http://127.0.0.1:{self.free}/unlock#{access_code(self.data)}")
        self.assertIn(f"Hearthside: http://127.0.0.1:{self.free}", out.getvalue())
        self.assertNotIn(access_code(self.data), out.getvalue())  # not a terminal: the output may be a log

    def test_page_opens_before_the_optional_services(self):
        def service(name, **more):
            return {"name": name, "command": [sys.executable], **more}
        (self.data / "launcher.json").write_text(json.dumps({"services": [
            service("tts", optional=True), service("needed", optional=True), service("model", needs=["needed"])]}))
        events = []
        with (self.range(self.free, self.free), mock.patch.multiple(launch, DATA_DIR=self.data, CONTENT_DIR=self.content),
              mock.patch.object(launch.Launcher, "start", lambda _, s: events.append(s.name) or True),
              mock.patch.object(launch.Launcher, "watch"), mock.patch.object(launch.signal, "signal"),
              mock.patch.object(launch.webbrowser, "open", lambda url: events.append("page")),
              contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(launch.main(["start"]), 0)
        self.assertEqual(events, ["needed", "model", "hearthside", "page", "tts"])

    def test_none_free_and_already_running(self):
        with self.range(self.taken, self.taken):
            self.assertEqual(ports.find_port(self.taken), 0)
        with mock.patch.object(ports.httpx, "get", return_value=httpx.Response(200, json={"app": "hearthside"})):
            self.assertEqual(ports.find_port(self.taken), self.taken)  # not a second one on the same data


class Texts(Base):
    def test_every_key_used_exists(self):
        """In English; test_languages.py holds the other languages to the same keys."""
        used = set()
        for path in (PROJECT / "setup").glob("*.py"):
            used |= set(re.findall(r'\bsay\("([a-z_.]+)"', path.read_text(encoding="utf-8")))
        for path in (PROJECT / "setup" / "install.sh", PROJECT / "hearthside.sh"):
            used |= set(re.findall(r'\b(?:say|problem) ([a-z_]+)', path.read_text(encoding="utf-8")))
        for path in (PROJECT / "setup" / "install.bat", PROJECT / "hearthside.bat"):
            used |= set(re.findall(r'say\.ps1"? ([a-z_]+)', path.read_text(encoding="utf-8")))
        used.discard("key")  # messages.py's own docstring
        self.assertGreater(len(used), 30)
        self.assertEqual(used - Messages("en").texts.keys(), set())

    @unittest.skipIf(os.name == "nt", "a POSIX shell script")
    def test_shell_reads_the_same_texts(self):
        keys = ["blocking", "then", "not_installed", "python_none", "sync_failed", "uv_missing", "uv_ask"]
        for path in LANGUAGES.glob("*.json"):
            r = subprocess.run(["sh", "-c", '. ./setup/say.sh; hs_lang=$0; for k; do say "$k"; done', path.stem, *keys],
                               cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", check=True)
            self.assertEqual(r.stdout.splitlines(), [Messages(path.stem)(k) for k in keys], path.stem)

    def test_language(self):
        settings = self.data / "settings.json"
        with mock.patch("setup.messages.system_language", return_value="fr"):
            self.assertEqual(language(self.data), "fr")
            settings.write_text('{"speech_language": "en"}')  # the installer's default, chosen by nobody
            self.assertEqual(language(self.data), "fr")
            settings.write_text('{"speech_language": "ja", "welcomed": true}')
            self.assertEqual(language(self.data), "ja")
        self.assertEqual(Messages("xx").texts, Messages("en").texts)

    def test_old_python(self):
        with self.assertRaises(SystemExit):
            require_python("./setup/install.sh", (3, 11, 4), self.lines.append)
        self.assertIn("3.11.4", self.lines[0])
        self.assertIn("uv python install 3.12", self.lines[1])
        self.assertIn("./setup/install.sh", self.lines[2])


class SpeechLog(Base):
    def test_sentences_said_stay_out_of_the_log(self):
        program = ("import os, sys; print('Bonjour Ana'); "
                   "print(os.environ.get('LOGURU_LEVEL'), os.environ.get('LOGURU_DIAGNOSE'), file=sys.stderr)")
        logs = {}
        for name in ("tts", "other"):
            service = launch.Service(name=name, command=[sys.executable, "-c", program])
            launch.Launcher([service], self.data, self.lines.append).spawn(service).wait(20)
            logs[name] = (self.data / "logs" / f"{name}.log").read_text()
        self.assertEqual(logs["tts"].strip(), "WARNING NO")  # its errors are still written
        self.assertIn("Bonjour Ana", logs["other"])


class Install(Base):
    def test_check_and_installer_say_the_same(self):
        say = Messages("fr")
        dirs = (self.data / "fish", self.data / "sovits")
        with mock.patch.object(install, "default_fish_dir", lambda name="fish-speech": dirs[name == "gpt-sovits"]):
            review = launch.preflight([], self.data, self.content, 1, running=True, say=say)
            installer = install.Installer(PROJECT, self.data, dirs[0], list(install.COMPONENTS), True, True, True,
                                          out=self.lines.append, sovits_dir=dirs[1], say=say)
            installer.go()
        wanted: list[str] = []
        for check in review[1:1 + len(install.COMPONENTS)]:
            say.show(check, wanted.append)
        self.assertGreaterEqual(len(wanted), len(install.COMPONENTS))
        end = len(self.lines) - 1
        self.assertEqual(self.lines[end - len(wanted):end], wanted)
        self.assertEqual(self.lines[-1], f"\nProchaine étape : {install.LAUNCH}")

    def test_reranker_comes_with_the_installer(self):
        with mock.patch.object(install, "has_module", return_value=True):
            check = install.components(Messages("en"), self.data, ["embeddings"])[0]
            self.assertEqual(check.level, "warn")
            self.assertIn("0.6 GB", check.what)
            folder = install.models_folder("reranker", self.data, self.data, self.data)
            for name, (size, _) in install.MODELS["reranker"]["files"].items():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                with (folder / name).open("wb") as f:
                    f.truncate(size)  # sparse: takes no room
            self.assertEqual(install.components(Messages("en"), self.data, ["embeddings"])[0].level, "ok")
            with mock.patch("knowledge.embeddings.DATA_DIR", self.data):
                self.assertTrue(rerank_ready())  # the app looks where the installer puts it

    def test_download_cut_then_resumed(self):
        body, dest = b"0123456789", self.data / "model.bin"
        digest = hashlib.sha256(body).hexdigest()
        asked = []

        def server(request):
            asked.append(request.headers.get("range"))
            return httpx.Response(206, content=body[4:]) if asked[-1] else httpx.Response(200, content=body[:4])
        with httpx.Client(transport=httpx.MockTransport(server)) as http:
            with self.assertRaises(install.InstallError) as cut:
                install.download(http, "http://x/model.bin", dest, len(body), digest, say=Messages("en"))
            self.assertIn("resumes where it stopped", cut.exception.check.what)
            self.assertEqual(cut.exception.check.again, install.INSTALL)
            install.download(http, "http://x/model.bin", dest, len(body), digest, say=Messages("en"))
        self.assertEqual((asked, dest.read_bytes()), ([None, "bytes=4-"], body))

    def test_disk_full_before_the_download(self):
        installer = install.Installer(PROJECT, self.data, self.data / "fish", [], True, True, True, say=Messages("en"))
        with (mock.patch.object(install.shutil, "disk_usage", return_value=SimpleNamespace(free=10**9)),
              self.assertRaises(install.InstallError) as full):
            installer.room(self.data / "not" / "there", 5 * 10**9)
        self.assertRegex(full.exception.check.what, r"5\.\d GB needed, 1\.0 GB free")
        self.assertEqual(full.exception.check.fix, "uv cache clean")


if __name__ == "__main__":
    unittest.main()
