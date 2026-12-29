"""The memory page: a correction by hand is a new version without quotes, forgetting erases every version,
and the keyword and vector indexes follow both."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from content.loader import Content
from core.access import COOKIE, access_code
from knowledge import memory
from knowledge.memory import MemoryStore, Op
from routes import create_app

AT = "2026-01-01T00:00:00+00:00"
EVERY_TABLE = ("SELECT count(*) FROM memories", "SELECT count(*) FROM quotes", "SELECT count(*) FROM embeddings",
               "SELECT count(*) FROM memories_fts")


def add(store: MemoryStore, text: str) -> int:
    store.apply([Op(op="add", kind="relation", basis="fact", text=text, evidence=[("user", AT, text)])], 0, "")
    return store.latest(1)[0]


class MemoryPage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        app = create_app(Content(self.path / "content"), 4228, self.path)
        self.memory, self.store = app.state.chat.memory, app.state.chat.memory.store
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:4228",
                                      cookies={COOKIE: access_code(self.path)})
        self.addAsyncCleanup(self.http.aclose)
        self.addAsyncCleanup(self.memory.close)
        app.state.chat.settings.update({"roles": {"embeddings": {"local": True, "model": "a"}}})
        self.embedded = []

        def embed(_model, texts):
            self.embedded += texts
            return [[float(len(t)), 1.0] for t in texts]
        patch = mock.patch.object(memory, "embed_local", embed)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_correction_is_a_new_version_marked_and_without_quotes(self):
        old = add(self.store, "Sa sœur habite à Lyon")
        r = await self.http.put(f"/api/memories/{old}", json={"text": "  Sa sœur habite à Nantes ", "basis": "hypothesis"})
        self.assertEqual(r.status_code, 200)
        [m] = (await self.http.get("/api/memories")).json()
        self.assertEqual((m["id"], m["text"], m["kind"], m["basis"], m["manual"], m["quotes"], m["supersedes"]),
                         (r.json()["id"], "Sa sœur habite à Nantes", "relation", "hypothesis", 1, [], old))
        self.assertEqual([(e["id"], e["manual"], len(e["quotes"])) for e in m["earlier"]], [(old, 0, 1)])

    async def test_correction_reaches_both_indexes(self):
        old = add(self.store, "Sa sœur habite à Lyon")
        await self.http.put(f"/api/memories/{old}", json={"text": "Sa sœur habite à Nantes"})
        new = self.store.latest(1)[0]
        self.assertEqual(self.store.keyword("nantes", 3), [new])
        self.assertEqual(self.store.keyword("lyon", 3), [new])  # the earlier version leads to the current one
        self.assertIn("Sa sœur habite à Nantes", self.embedded)
        self.assertEqual(self.store.db.execute("SELECT model FROM embeddings WHERE memory_id = ?", (new,)).fetchone()[0], "local:a")

    async def test_correction_without_embeddings_is_saved_and_left_to_the_backfill(self):
        old = add(self.store, "Sa sœur habite à Lyon")
        with mock.patch.object(memory, "embed_local", side_effect=RuntimeError), mock.patch.object(self.memory, "kick") as kick:
            r = await self.http.put(f"/api/memories/{old}", json={"text": "Sa sœur habite à Nantes"})
        self.assertEqual(r.status_code, 200)
        kick.assert_called_once()
        self.assertIn(r.json()["id"], [i for i, _ in self.store.unembedded("local:a", 9)])

    async def test_correction_refused(self):
        old = add(self.store, "Sa sœur habite à Lyon")
        self.assertEqual((await self.http.put("/api/memories/99", json={"text": "x"})).status_code, 404)
        for body in ({"text": "  "}, {"text": "x", "kind": "secret"}, {"text": "x", "quotes": ["made up"]}, {"text": "x" * 2001}):
            self.assertEqual((await self.http.put(f"/api/memories/{old}", json=body)).status_code, 422, body)
        await self.http.put(f"/api/memories/{old}", json={"text": "Sa sœur habite à Nantes"})
        # An earlier version (a page left open) is not corrected twice: the chain would fork.
        self.assertEqual((await self.http.put(f"/api/memories/{old}", json={"text": "Paris"})).status_code, 404)
        self.assertEqual(len(self.store.all()[0]["earlier"]), 1)

    async def test_correction_to_the_same_adds_nothing(self):
        old = add(self.store, "Sa sœur habite à Lyon")
        r = await self.http.put(f"/api/memories/{old}", json={"text": "Sa sœur habite à Lyon", "kind": "relation"})
        self.assertEqual((r.json()["id"], self.store.all()[0]["earlier"]), (old, []))

    async def test_forgetting_leaves_nothing_in_any_table(self):
        old = add(self.store, "Sa sœur habite à Lyon")
        await self.http.put(f"/api/memories/{old}", json={"text": "Sa sœur habite à Nantes"})
        await self.memory._backfill()
        r = await self.http.delete(f"/api/memories/{old}")  # from an earlier version: the whole chain goes
        self.assertEqual(r.json(), {"forgotten": True})
        self.assertEqual([self.store.db.execute(q).fetchone()[0] for q in EVERY_TABLE], [0, 0, 0, 0])
        self.assertEqual(self.store.keyword("lyon nantes", 3), [])

    async def test_forgotten_while_its_vector_is_computed(self):
        mid = add(self.store, "Sa sœur habite à Lyon")

        def slow(_model, texts):
            self.store.forget(mid)
            self.assertEqual(add(self.store, "Il apprend le piano"), mid)  # SQLite gives the id again
            return [[1.0, 0.0] for _ in texts]
        with mock.patch.object(memory, "embed_local", slow), mock.patch.object(memory, "BATCH_EMBED", 1), \
                mock.patch.object(self.memory, "busy", side_effect=[False, True]):
            await self.memory._backfill()
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM embeddings").fetchone()[0], 0)

    async def test_page_is_served(self):
        self.assertIn("memory-list", (await self.http.get("/settings")).text)
        self.assertEqual((await self.http.get("/memory")).headers["location"], "/settings#memoire")


class OlderFile(unittest.TestCase):
    def test_database_without_the_added_columns_still_opens(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "memory.db"
            store = MemoryStore(path)
            add(store, "Sa sœur habite à Lyon")
            store.close()
            db = sqlite3.connect(path)
            for column in ("manual", "event", "followed"):
                db.execute(f"ALTER TABLE memories DROP COLUMN {column}")
            db.close()
            store = MemoryStore(path)
            self.assertEqual([(m["text"], m["manual"], m["event"]) for m in store.all()], [("Sa sœur habite à Lyon", 0, None)])
            store.close()
            self.assertEqual([p.name for p in Path(folder).glob("*.corrupt-*")], [])


if __name__ == "__main__":
    unittest.main()
