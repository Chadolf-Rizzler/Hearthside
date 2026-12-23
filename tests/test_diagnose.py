"""./hearthside.sh diagnose: false secrets, conversations and names planted everywhere the app keeps them, and in the
logs. None may be in the zip."""

import io
import json
import re
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from knowledge.memory import MemoryStore, Op
from setup import diagnose as dg
from setup import launch
from setup.messages import Messages

PROJECT = Path(__file__).resolve().parents[1]
SAID = "Mon psy Balthazar dit que je dors mal"
PLANTED = {
    "key": "sk-FAUXSECRET111", "tts_key": "ttsFAUX222", "env": "ghpFAUX333", "bot": "987654:FAUXBOT444", "hermes": "hermesFAUX555",
    "person": "Zébulonne", "city": "Trifouillis", "account": "1122334455", "tool": "OutilDeZeb", "folder": "/home/zebuser/Impots",
    "collection": "Dossier fiscal", "phone": "monpc.queue-secrete.ts.net", "persona": "Marguerite", "voice": "voixdemamie",
    "said": SAID, "memory": "Sa soeur habite Ouagadougou", "document": "IBAN FR7612345", "push": "pushFAUX666", "host": "serveur-prive.lan",
    "access": "ABCD-EFGH-IJKL-2345", "home_token": "homeFAUX777", "device": "Lampedezeb",
}


class Diagnose(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data, self.content = self.root / "data", self.root / "user-content"
        (self.data / "logs").mkdir(parents=True)
        for code in dg.CODE:  # its log texts are read from the source
            (self.root / code).symlink_to(PROJECT / code, target_is_directory=True)
        (self.root / "pyproject.toml").write_bytes((PROJECT / "pyproject.toml").read_bytes())
        patches = [mock.patch.object(launch, "http_ok", return_value=False), mock.patch.object(dg, "gpu", return_value=("", 0))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def plant(self):
        p = PLANTED
        role = {"url": f"http://{p['host']}/v1", "key": p["key"], "model": f"ft:gpt:{p['persona']}::1"}
        (self.data / "settings.json").write_text(json.dumps({
            "welcomed": True, "roles": {"fast": role, "muse": {**role, "model": p["key"]}, "memory": {**role, "model": "llama3.2"},
                                        "considered": {**role, "model": f"/home/zebuser/{p['person']}.gguf"}},
            "user_name": p["person"], "city": p["city"], "timezone": "Europe/Paris", "voice": p["voice"], "personality": "marguerite",
            "tts": {"url": f"http://{p['host']}:8080", "key": p["tts_key"]}, "remote": [p["phone"]],
            "collections": [{"id": "c1", "name": p["collection"], "folders": [p["folder"]]}],
            "tools": [{"id": "t1", "name": p["tool"], "command": ["npx", p["env"]], "env": {"TOKEN": p["env"]}}],
            "telegram": {"enabled": True, "token": p["bot"], "allowed": [int(p["account"])]},
            "hermes": {"enabled": True, "url": f"http://{p['host']}", "key": p["hermes"]},
            "home": {"enabled": True, "url": f"http://{p['host']}:8123", "token": p["home_token"],
                     "entities": [{"id": "light.lampedezeb", "name": p["device"], "mode": "auto"}]}}), encoding="utf-8")
        (self.data / "launcher.json").write_text(json.dumps({"services": [
            {"name": "tts", "command": ["/nowhere/python"], "cwd": "/home/zebuser/fish", "optional": True},
            {"name": "zebservice", "command": [p["folder"]], "env": {"K": p["env"]}, "optional": True}]}))
        (self.data / "access.key").write_text(p["access"])
        (self.data / "history.json").write_text(json.dumps([{"role": "user", "content": SAID, "at": "2026-01-01T00:00:00+00:00"}]))
        for name in ("reminders", "muse", "telegram", "hermes", "timings"):
            (self.data / f"{name}.json").write_text(json.dumps({"x": [SAID, p["account"]]}))
        (self.data / "push.json").write_text(p["push"])
        store = MemoryStore(self.data / "memory.db")
        store.apply([Op(op="add", kind="other", basis="fact", text=p["memory"],
                        evidence=[("user", "2026-01-01T00:00:00+00:00", p["memory"])])], 0, "")
        store.close()
        with sqlite3.connect(self.data / "documents.db") as db:
            db.execute("CREATE TABLE t (x)")
            db.execute("INSERT INTO t VALUES (?)", (p["document"],))
        db.close()
        for folder, name, text in (("personalities", "marguerite.md", f"---\nname: {p['persona']}\n---\n{SAID}"),
                                   ("voices", f"{p['voice']}.json", json.dumps({"name": p["voice"], "broken": SAID}))):
            (self.content / folder).mkdir(parents=True, exist_ok=True)
            (self.content / folder / name).write_text(text, encoding="utf-8")
        everything = " ".join(PLANTED.values())
        (self.data / "logs" / "zebservice.log").write_text(everything)
        (self.data / "logs" / "hearthside.log").write_text("\n".join([
            "INFO:     Started server process [42]",
            f'INFO:     127.0.0.1:5 - "GET /api/voices/{p["voice"]}?q={p["key"]} HTTP/1.1" 200 OK',
            f'INFO:     127.0.0.1:5 - "GET /{p["person"]} HTTP/1.1" 404 Not Found',
            'INFO:     127.0.0.1:5 - "GET /health HTTP/1.1" 200 OK',
            "WARNING conversation.llm: model role fast: 503, attempt 2 of 3 in 0.5s",
            "WARNING conversation.muse: muse failed: http HTTP 401",
            f"WARNING actions.tools: tool server {p['tool']} did not start: tool_start {p['env']} {SAID}",
            f"ERROR content.loader: /home/zebuser/{p['voice']}.json: name: {SAID}",
            f"INFO {p['person']}: {SAID}",
            f"ERROR conversation.chat: {everything}",
            "ERROR conversation.chat: reply failed",
            "Traceback (most recent call last):",
            f'  File "{self.root}/conversation/chat.py", line 12, in _fast',
            f'    raise ValueError("{p["key"]}")',
            f'  File "/home/zebuser/{p["person"]}.py", line 3, in main',
            '  File "/home/zebuser/x/.venv/lib/python3.14/site-packages/httpx/_client.py", line 7, in send',
            f"ValueError: {SAID}",
            f"{p['person']}Error: {SAID}",
            SAID, everything, *PLANTED.values()]), encoding="utf-8")
        (self.data / "logs" / "tts.log").write_text("\n".join([
            "2025-12-20 22:27:21.123 +0100 | INFO     | fish_speech.models.text2semantic.inference:generate_long:789 - "
            f"Encoded text: {SAID}",
            f"torch.cuda.OutOfMemoryError: {SAID}",
            f'INFO:     127.0.0.1:5 - "GET /tts?text={SAID.replace(" ", "+")} HTTP/1.1" 500 Internal Server Error',
            everything]), encoding="utf-8")

    def run_it(self) -> tuple[dict[str, str], str, bytes]:
        lines: list[str] = []
        with mock.patch.object(dg.getpass, "getuser", return_value="zebuser"):
            self.assertEqual(dg.diagnose(self.root, self.data, self.content, Messages("en"), lines.append), 0)
        [path] = self.root.glob("hearthside-diagnostic-*.zip")
        with zipfile.ZipFile(path) as zf:
            return {n: zf.read(n).decode() for n in zf.namelist()}, "\n".join(lines), path.read_bytes()

    def test_nothing_private(self):
        self.plant()
        before = {f: f.read_bytes() for f in self.data.rglob("*") if f.is_file()}
        files, said, _ = self.run_it()
        text = "\n".join([*files, *files.values()]).lower()
        words = {w for v in PLANTED.values() for w in re.findall(r"\w{5,}", v)} | set(PLANTED.values())
        words |= {"zebuser", "zebservice", "Paris", str(self.root)}
        for word in sorted(words):
            self.assertNotIn(word.lower(), text, word)
        self.assertEqual({f: f.read_bytes() for f in before}, before)  # it only reads
        self.assertEqual(set(files), {"system.json", "check.txt", "settings.json", "logs/hearthside.log", "logs/tts.log"})
        for name in files:  # each file is told to the person
            self.assertIn(f"  {name} (", said)

    def test_still_useful(self):
        self.plant()
        files, _, _ = self.run_it()
        log = files["logs/hearthside.log"].splitlines()
        for line in ("INFO Started server process", "GET /api/voices/… 200", "GET /… 404",
                     "WARNING conversation.llm: model role fast: 503, attempt 2 of 3 in 0.5s",
                     "WARNING conversation.muse: muse failed: http HTTP 401",
                     "WARNING actions.tools: tool server … did not start: tool_start … …",
                     "ERROR conversation.chat: reply failed", "Traceback (most recent call last):",
                     "  conversation/chat.py:12 _fast", "  …:3 main", "  httpx/_client.py:7 send", "ValueError"):
            self.assertIn(line, log)
        self.assertNotIn("health", "".join(log[1:]))
        self.assertIn("generate_long:789", files["logs/tts.log"])
        self.assertIn("torch.cuda.OutOfMemoryError", files["logs/tts.log"])
        self.assertIn("GET /tts 500", files["logs/tts.log"])
        settings = json.loads(files["settings.json"])
        self.assertEqual(settings["roles"]["memory"]["model"], "llama3.2")
        self.assertEqual((settings["roles"]["fast"]["has_key"], settings["telegram"]["allowed"], settings["voice"]), (True, 1, "custom"))
        self.assertEqual(settings["home"], {"enabled": True, "server": "another computer", "has_token": True, "devices": 1, "automatic": 1})
        system = json.loads(files["system.json"])
        self.assertTrue(system["hearthside"] and system["packages"]["fastapi"])
        self.assertIn("The model server (fast) does not answer", files["check.txt"])

    def test_empty_and_broken_data(self):
        files, _, _ = self.run_it()  # nothing there yet
        self.assertEqual(set(files), {"system.json", "check.txt", "settings.json"})
        next(self.root.glob("hearthside-diagnostic-*.zip")).unlink()
        for name in ("settings.json", "launcher.json"):
            (self.data / name).write_text('{"user_name": "Zébulonne", "oops": ' + PLANTED["key"], encoding="utf-8")
        files, _, _ = self.run_it()
        self.assertIn("unreadable", files["settings.json"])
        self.assertIn("mistake in data/launcher.json", files["check.txt"])
        self.assertNotIn("FAUX", "".join(files.values()))
        self.assertTrue((self.data / "settings.json").is_file())  # not set aside

    def test_the_two_commands_know_it(self):
        self.assertIn("|diagnose|", (PROJECT / "hearthside.sh").read_text())
        self.assertIn(" diagnose ", (PROJECT / "hearthside.bat").read_text())
        with mock.patch.object(dg, "diagnose", return_value=0) as run, mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(launch.main(["diagnose"]), 0)
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
