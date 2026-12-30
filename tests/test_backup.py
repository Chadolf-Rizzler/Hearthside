"""Export and restore: no secret leaves, a restore replaces everything or nothing even when cut at any step, and a
hostile zip or memory file is refused before anything is written."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

import httpx

from content.loader import Content
from core import archive
from core.access import COOKIE, access_code
from core.archive import MANIFEST, STAGE
from knowledge.memory import Op
from routes import create_app
from routes.backup import check

AT = "2026-01-01T00:00:00+00:00"
SECRETS = ("sk-SECRET-MODEL", "sk-SECRET-VOICE", "SECRET-ENV", "123456:SECRETSECRETSECRETSECRETSECRET1234", "sk-SECRET-HERMES",
           "SECRET-PEM", "push.example/SECRET", "SECRET-MODEL-WEIGHTS", "SECRET-HOME")


class Cut(BaseException):
    """The power goes out: nothing after it runs, no handler either."""


class Backup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.data, self.user = self.path / "data", self.path / "user-content"
        self.start()
        self.chat.settings.update({
            "roles": {"fast": {"key": SECRETS[0]}}, "tts": {"key": SECRETS[1]},
            "tools": [{"id": "a", "name": "a", "command": ["x"], "env": {"K": SECRETS[2]}, "enabled": False}],
            "telegram": {"token": SECRETS[3]}, "hermes": {"key": SECRETS[4]}, "home": {"token": SECRETS[8]}})
        (self.data / "push.json").write_text(json.dumps({"private_pem": SECRETS[5], "subscriptions": [
            {"endpoint": f"https://{SECRETS[6]}", "keys": {"p256dh": "a", "auth": "b"}}]}))
        (self.data / "models").mkdir()
        (self.data / "models" / "m.bin").write_text(SECRETS[7])
        self.fill("before")

    def start(self):
        self.content = Content(self.user)
        app = create_app(self.content, 4228, self.data)
        self.chat = app.state.chat
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:4228",
                                      cookies={COOKIE: access_code(self.data)})

    async def asyncTearDown(self):
        await self.stop()

    async def stop(self):
        await self.http.aclose()
        await self.chat.memory.close()
        self.chat.documents.store.close()

    def fill(self, word: str):
        """One recognizable thing of each kind."""
        self.chat._add("user", f"{word} message")
        self.remember(f"{word} memory")
        for kind in ("reminder", "task"):
            self.chat.reminders.store.add(f"{word} {kind}", datetime(2020, 1, 1), None, kind, f"{word} quote")
        self.chat.muse.journal.seen = f"{word} seen"
        self.chat.muse._save()
        (self.data / "background.png").write_text(f"{word} background")
        (self.user / "personalities" / f"{word}.md").write_text(f"{word} persona")
        self.content.reload()

    def remember(self, text: str) -> int:
        store = self.chat.memory.store
        store.apply([Op(op="add", kind="other", basis="fact", text=text, evidence=[("user", AT, text)])], 0, "")
        return store.latest(1)[0]

    def state(self) -> dict:
        """What the app holds, and the files that a restore replaces."""
        store = self.chat.reminders.store
        return {"history": [m.content for m in self.chat.history], "memories": [m["text"] for m in self.chat.memory.store.all()],
                "found": len(self.chat.memory.store.keyword("before after memory", 9)),
                "reminders": [r.text for r in store.upcoming()], "seen": self.chat.muse.journal.seen,
                "background": [p.read_text() for p in sorted(self.data.glob("background.*"))],
                "personas": sorted(p.name for p in (self.user / "personalities").iterdir()),
                "settings": (self.data / "settings.json").read_text(), "push": (self.data / "push.json").read_text()}

    async def export(self) -> bytes:
        r = await self.http.get("/api/backup")
        self.assertEqual(r.status_code, 200, r.text[:200])
        return r.content

    async def restore(self, data: bytes) -> httpx.Response:
        return await self.http.post("/api/backup", content=data)

    def rezip(self, data: bytes, change: dict[str, bytes | None], twice: str = "") -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
            for name, blob in ({n: old.read(n) for n in old.namelist()} | change).items():
                if blob is not None:
                    new.writestr(name, blob)
            if twice:
                new.writestr(twice, b"[]")
        return out.getvalue()

    def assertClean(self):
        self.assertEqual([p.name for root in (self.data, self.user) for p in root.iterdir() if p.name.startswith((STAGE, ".export"))], [])

    # --- export ---
    async def test_export_has_everything_and_no_secret(self):
        with zipfile.ZipFile(io.BytesIO(await self.export())) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
        self.assertLessEqual({MANIFEST, "data/history.json", "data/memory.db", "data/reminders.json", "data/muse.json",
                              "data/background.png", "user-content/personalities/before.md", "user-content/voices/default.json"},
                             files.keys())
        self.assertEqual([n for n in files if not archive.allowed(n)], [MANIFEST])
        self.assertIn(b"before message", files["data/history.json"])
        settings, push = (self.data / "settings.json").read_text(), (self.data / "push.json").read_text()
        for secret in SECRETS:
            self.assertTrue(secret in settings + push + SECRETS[7], secret)  # it is there to leak
            for name, blob in files.items():
                self.assertNotIn(secret.encode(), blob, name)
        self.assertClean()

    async def test_an_older_export_with_an_emotion_set(self):
        old = self.rezip(await self.export(), {"user-content/emotions/default.json": b'{"emotions": [{"id": "bliss"}]}'})
        path = self.path / "old.zip"
        path.write_bytes(old)
        archive.unpack(path, self.data, self.user)
        self.assertIn(b"bliss", (self.user / STAGE / "new" / "emotions" / "default.json").read_bytes())
        self.assertTrue((self.user / STAGE / "new" / "voices" / "default.json").is_file())
        archive.recover(self.data, self.user)
        self.assertClean()

    async def test_export_does_not_carry_forgotten_memories(self):
        mid = self.remember("xylophone " * 50)
        for i in range(20):
            self.remember(f"filler {i}")
        self.chat.memory.store.forget(mid)
        with zipfile.ZipFile(io.BytesIO(await self.export())) as zf:
            blob = zf.read("data/memory.db")
        self.assertNotIn(b"xylophone", blob)
        self.assertIn(b"filler 19", blob)

    # --- restore ---
    async def test_restore_replaces_everything_and_keeps_a_backup(self):
        before, saved = self.state(), await self.export()
        self.fill("after")
        self.assertNotEqual(self.state(), before)
        r = await self.restore(saved)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.state(), before)
        old = self.path / r.json()["backup"]
        self.assertIn("after message", (old / "data" / "history.json").read_text())
        self.assertTrue((old / "user-content" / "personalities" / "after.md").is_file())
        self.assertClean()
        # The restored files are the live ones: a restart reads the same, and what is added now is kept.
        self.remember("after memory")
        await self.stop()
        self.start()
        self.assertEqual(self.state()["memories"], ["after memory", "before memory"])

    async def test_restored_tasks_wait_for_the_person(self):
        self.assertEqual((await self.restore(await self.export())).status_code, 200)
        self.assertEqual({r.kind: r.paused for r in self.chat.reminders.store.upcoming()}, {"reminder": False, "task": True})

    async def test_restore_cut_at_every_step_changes_nothing(self):
        saved = await self.export()
        self.fill("after")
        (self.data / "background.png").rename(self.data / "background.webp")  # one to remove, one to add
        before, real, steps = self.state(), archive.os.rename, 0
        while True:
            calls = 0

            def rename(a, b):
                nonlocal calls
                calls += 1
                if calls > steps:
                    raise Cut
                real(a, b)
            with mock.patch.object(archive.os, "rename", rename), mock.patch.object(archive, "recover") as recover, \
                    contextlib.suppress(Cut):
                change = self.unpack(saved)
                recover.side_effect = Cut  # dead: it cannot clean up after itself
                await self.chat.replace(change)
            await self.stop()
            if (self.data / archive.DONE).exists():  # the cut came after the end: the restore holds
                break
            self.start()  # the next start puts everything back
            self.assertEqual(self.state(), before, f"cut after {steps} renames")
            self.assertClean()
            steps += 1
        self.assertGreater(steps, 12)
        self.start()
        self.assertEqual(self.state()["history"], ["before message"])
        self.assertClean()

    def unpack(self, data: bytes):
        (self.data / STAGE).mkdir()
        (self.data / STAGE / "given.zip").write_bytes(data)
        archive.unpack(self.data / STAGE / "given.zip", self.data, self.user)
        check(self.data)
        return lambda: archive.swap(self.data, self.user)

    async def test_disk_error_during_the_swap_changes_nothing(self):
        saved = await self.export()
        self.fill("after")
        before, real, calls = self.state(), archive.os.rename, 0

        def rename(a, b):
            nonlocal calls
            calls += 1
            if calls == 7:
                raise OSError(28, "No space left on device")
            real(a, b)
        with mock.patch.object(archive.os, "rename", rename):
            r = await self.restore(saved)
        self.assertEqual((r.status_code, r.json()["code"]), (500, "failed"))
        self.assertEqual(self.state(), before)
        self.assertClean()

    async def test_no_backup_no_restore(self):
        saved = await self.export()
        self.fill("after")
        before = self.state()
        (self.path / "backups").write_text("a file where the folder should be")
        self.assertEqual((await self.restore(saved)).status_code, 500)
        self.assertEqual(self.state(), before)

    async def refused(self, data: bytes, code: str, why: str = ""):
        before = self.state()
        r = await self.restore(data)
        self.assertEqual((r.status_code, r.json().get("code")), (422, code), why)
        self.assertEqual(self.state(), before, why)
        self.assertFalse((self.path / "backups").exists(), why)
        self.assertClean()

    async def test_unsafe_names_refused(self):
        saved = await self.export()
        for name in ("../evil.txt", "/etc/evil", "data/../settings.json", "data/settings.json", "data/push.json", "data/models/m.bin",
                     "data/tools/made.json", "user-content/../../evil.md", "user-content/voices/../../../evil.json",
                     "user-content/languages/fr.json", "user-content/voices/a\\..\\b.json", "user-content/C:/x.json",
                     "user-content/voices/default/run.sh", "evil.txt"):
            await self.refused(self.rezip(saved, {name: b"x"}), "unsafe", name)
        with self.assertWarns(UserWarning):
            twice = self.rezip(saved, {}, twice="data/history.json")
        await self.refused(twice, "unsafe", "the same name twice")
        await self.refused(self.rezip(saved, {"user-content/voices/a.json/b.json": b"x", "user-content/voices/a.json": b"x"}),
                           "invalid", "a file used as a folder")

    async def test_giant_zips_refused(self):
        saved = await self.export()
        big = self.rezip(saved, {"user-content/voices/default/a.wav": bytes(3_000_000)})
        self.assertLess(len(big), len(saved) + 100_000)
        with mock.patch.object(archive, "MAX_FILE", 2_000_000):
            await self.refused(big, "too_large", "one file")
        with mock.patch.object(archive, "MAX_TOTAL", 2_000_000):
            await self.refused(big, "too_large", "all files")
        with mock.patch.object(archive, "MAX_FILES", 3):
            await self.refused(saved, "too_large", "too many files")
        with mock.patch.object(archive, "MAX_TOTAL", 100):
            await self.refused(saved, "too_large", "the upload")
        with mock.patch.object(archive, "MAX_DIRECTORY", 100):
            await self.refused(saved, "too_large", "the list of files")
        # The size the zip claims is not believed: 3 MB said to be 10 bytes.
        lying = bytearray(big)
        for at in (lying.rfind(b"PK\1\2", 0, lying.rfind(b"a.wav")) + 24, lying.find(b"PK\3\4", lying.find(b"a.wav") - 80) + 22):
            lying[at:at + 4] = (10).to_bytes(4, "little")
        await self.refused(bytes(lying), "invalid", "a false size")

    async def test_damaged_or_foreign_files_refused(self):
        saved = await self.export()
        await self.refused(b"not a zip", "not_archive")
        await self.refused(self.rezip(saved, {MANIFEST: None}), "not_archive")
        await self.refused(self.rezip(saved, {MANIFEST: b'{"app": "hearthside", "format": 99}'}), "not_archive")
        await self.refused(saved[:len(saved) // 2], "not_archive")
        for name in archive.DATA:
            await self.refused(self.rezip(saved, {f"data/{name}": None}), "invalid", name)
            await self.refused(self.rezip(saved, {f"data/{name}": b'{"x": 1}'}), "invalid", name)
        await self.refused(self.rezip(saved, {"data/history.json": b'[{"role": "user", "content": "x", "at": "never"}]'}), "invalid")

    async def test_hostile_memory_file_refused_or_disarmed(self):
        saved = await self.export()
        with zipfile.ZipFile(io.BytesIO(saved)) as zf:
            good = zf.read("data/memory.db")

        def edited(sql: str) -> bytes:
            path = self.path / "edit.db"
            path.write_bytes(good)
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.executescript(sql)
            return self.rezip(saved, {"data/memory.db": path.read_bytes()})
        for sql in ("UPDATE memories SET supersedes = id, superseded_by = id", "UPDATE memories SET created_at = 'never'",
                    "UPDATE memories SET event = 'soon'", "UPDATE memories SET text = x'00'", "DROP TABLE quotes",
                    "INSERT INTO embeddings VALUES (1, 'm', x'00')",
                    "ALTER TABLE memories RENAME TO m; CREATE VIEW memories AS SELECT * FROM m"):
            await self.refused(edited(sql), "invalid", sql)
        r = await self.restore(edited("CREATE TRIGGER t AFTER INSERT ON memories BEGIN DELETE FROM quotes; END"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.chat.memory.store.db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'trigger'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
