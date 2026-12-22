"""Every shipped language has exactly the reference's keys and keeps each of its placeholders; text in
languages without spaces (ja, zh, ko) is found by keyword search."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from content.loader import DEFAULTS_DIR, REFERENCE_LANGUAGE
from content.schemas import Language
from core.settings import Settings
from knowledge import documents as d
from knowledge.memory import MemoryStore, Op
from knowledge.store import fts_terms

DIR = DEFAULTS_DIR / "languages"
PLACEHOLDER = re.compile(r"\{\w+\}")


def strings(lang: dict) -> dict[str, str]:
    """Every translatable string, keyed by where it is."""
    return {**{f"ui.{k}": v for k, v in lang["ui"].items()},
            **{f"setup.{k}": v for k, v in lang["setup"].items()},
            **{f"speech.phrases.{k}": v for k, v in lang["speech"]["phrases"].items()},
            "speech.instructions": lang["speech"]["instructions"], "speech.style": lang["speech"]["style"]}


class Languages(unittest.TestCase):
    def setUp(self):
        self.reference = strings(json.loads((DIR / f"{REFERENCE_LANGUAGE}.json").read_text(encoding="utf-8")))

    def no_twice(self, pairs: list) -> dict:
        self.assertEqual(len(dict(pairs)), len(pairs), "a key is there twice")  # setup/say.ps1 cannot read it
        return dict(pairs)

    def test_shipped(self):
        self.assertEqual({p.stem for p in DIR.glob("*.json")}, {"en", "fr", "ru", "es", "ja", "ko", "pt", "zh"})

    def test_same_keys_and_placeholders(self):
        for path in sorted(DIR.glob("*.json")):
            with self.subTest(language=path.stem):
                raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=self.no_twice)
                Language.model_validate(raw)
                got = strings(raw)
                self.assertEqual(sorted(got.keys() - self.reference.keys()), [], "keys en.json does not have")
                self.assertEqual(sorted(self.reference.keys() - got.keys()), [], "keys missing")
                for key, text in self.reference.items():
                    self.assertEqual(sorted(PLACEHOLDER.findall(got[key])), sorted(PLACEHOLDER.findall(text)), key)
                    self.assertTrue(got[key].strip() or not text.strip(), f"{key} is empty")


class CJKSearch(unittest.IsolatedAsyncioTestCase):
    """A word inside a sentence without spaces is found, in memory and in documents; an old index is rebuilt."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def test_terms(self):
        self.assertIn("猫", fts_terms("どうして猫を飼わないの"))  # a one-character word
        self.assertIn("上海", fts_terms("我的哥哥在上海工作"))
        self.assertIn("서울", fts_terms("서울에서"))
        self.assertEqual(fts_terms("où habite ma sœur ?"), ["habite", "sœur"])  # other scripts as before

    def test_memory_finds_and_old_index_rebuilt(self):
        store = MemoryStore(self.path / "memory.db")
        texts = ["妹は大阪に住んでいて、毎週末にピアノを弾きます。", "我的哥哥在上海工作，他是一名工程师。"]
        store.apply([Op(op="add", kind="other", basis="fact", text=t, evidence=[("user", "2026-01-01T00:00:00+00:00", t)])
                     for t in texts], 0, "")
        self.assertEqual([store.get(i)["text"] for i in store.keyword("哥哥做什么工作？", 3)], [texts[1]])
        self.assertEqual([store.get(i)["text"] for i in store.keyword("ピアノ", 3)], [texts[0]])
        with store.db:  # as an older version wrote it: whole runs as one token
            store.db.execute("DELETE FROM memories_fts")
            store.db.execute("INSERT INTO memories_fts (rowid, text, quotes) SELECT id, text, '' FROM memories")
        store.db.execute("PRAGMA user_version = 0")
        self.assertEqual(store.keyword("ピアノ", 3), [])
        store.close()
        store = MemoryStore(self.path / "memory.db")
        self.assertEqual([store.get(i)["text"] for i in store.keyword("ピアノ", 3)], [texts[0]])
        store.close()

    async def test_documents_find_chinese(self):
        root = self.path / "notes"
        root.mkdir()
        (root / "a.md").write_text("这家餐厅的饺子非常好吃，价格也很便宜。", encoding="utf-8")
        for i in range(4):
            (root / f"f{i}.md").write_text(f"filler text number {i}", encoding="utf-8")
        store = d.DocumentStore(self.path / "documents.db")

        async def no_vectors(texts, timeout=None):
            return {}, ""
        settings = SimpleNamespace(value=Settings.model_validate(
            {"collections": [{"id": "c1", "name": "Notes", "folders": [str(root)]}]}))
        docs = d.Documents(store, settings, no_vectors, lambda: False)
        await docs.scan_all()
        self.assertIn("饺子", await docs.note("饺子好吃吗"))
        store.close()


if __name__ == "__main__":
    unittest.main()
