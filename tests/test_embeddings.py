"""Local embeddings in memory search: keywords alone without fastembed, vectors of two models never
compared, and the vectors recomputed in the background after a model change."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.settings import Settings
from knowledge import embeddings, memory, store
from knowledge.memory import Memory, MemoryStore, Op

TEXTS = ["Adam aime les pommes vertes", "Sa sœur habite à Lyon", "Il apprend le piano depuis mars"]


def fake_embed(model, texts):
    """A vector that names its model: [1, 0] for model a, [0, 1] for b, whatever the text."""
    return [[1.0, 0.0] if model == "a" else [0.0, 1.0] for _ in texts]


class LocalEmbeddings(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.dir.name) / "memory.db")
        ops = [Op(op="add", kind="other", basis="fact", text=t, evidence=[("user", "2026-01-01T00:00:00+00:00", t)])
               for t in TEXTS]
        self.store.apply(ops, 0, "")
        self.memory = Memory(self.store, SimpleNamespace(value=None), None, None, list, lambda: False)
        self.use("a")

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def use(self, model: str) -> None:
        self.memory.settings.value = Settings.model_validate({"roles": {"embeddings": {"local": True, "model": model}}})

    def models(self) -> list[str]:
        return [r[0] for r in self.store.db.execute("SELECT model FROM embeddings ORDER BY memory_id")]

    async def test_keywords_only_without_fastembed(self):
        embeddings._encoders.clear()
        with mock.patch.dict(sys.modules, {"fastembed": None}):  # import fastembed raises ImportError
            self.assertEqual(await self.memory.vectors(["pommes"]), ({}, "local:a"))
            ids = await self.memory.search("pommes", 3)
        self.assertEqual([self.store.get(i)["text"] for i in ids], [TEXTS[0]])

    async def test_backfill_after_model_change_never_mixes(self):
        with mock.patch.object(memory, "embed_local", fake_embed):
            await self.memory._backfill()
            self.assertEqual(self.models(), ["local:a"] * 3)
            self.use("b")
            self.assertEqual(len(self.store.unembedded("local:b", 64)), 3)  # a's vectors do not count for b
            self.assertEqual(await self.store.nearest([0.0, 1.0], "local:b", 3), [])  # nor are they searched
            await self.memory._backfill()
        self.assertEqual(self.models(), ["local:b"] * 3)
        self.assertEqual(self.store.unembedded("local:b", 64), [])
        self.assertEqual(len(await self.store.nearest([0.0, 1.0], "local:b", 3)), 3)
        self.assertEqual(await self.store.nearest([1.0, 0.0], "local:a", 3), [])

    async def test_model_changed_during_backfill_keeps_vectors_with_their_model(self):
        def switch(model, texts):
            self.use("b")  # the person picks another model while a batch is computed
            return fake_embed(model, texts)
        with mock.patch.object(memory, "BATCH_EMBED", 1), mock.patch.object(memory, "embed_local", switch):
            await self.memory._backfill()  # batch 1 computed by a, batch 2 would be by b: not stored as a
        rows = self.store.db.execute("SELECT model, vec FROM embeddings").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][0], await self.store.nearest([1.0, 0.0], "local:a", 3) != []), ("local:a", True))

    def test_cosine_same_with_and_without_numpy(self):
        import array
        blob = lambda v: array.array("f", v).tobytes()
        rows = [(1, blob([1, 0])), (2, blob([0.6, 0.8])), (3, blob([0, 0])), (4, blob([1, 0, 0])), (5, blob([-1, 0]))]
        fast = store.cosine([2.0, 0.0], rows)
        with mock.patch.object(store, "numpy", None):
            slow = store.cosine([2.0, 0.0], rows)
        self.assertEqual([r for _, r in fast], [1, 2, 3, 5])  # 4: another dimension, left out
        for (a, _), (b, _) in zip(fast, slow):
            self.assertAlmostEqual(a, b, places=5)

    def test_local_key_never_equals_a_server_model(self):
        roles = Settings.model_validate({"roles": {"embeddings": {"url": "http://x.test/v1", "model": "m"}}}).roles
        self.assertEqual(embeddings.model_key(roles.embeddings), "m")
        self.assertEqual(embeddings.model_key(roles.embeddings.model_copy(update={"local": True})), "local:m")
        self.assertEqual(embeddings.model_key(Settings().roles.embeddings), "")


if __name__ == "__main__":
    unittest.main()
