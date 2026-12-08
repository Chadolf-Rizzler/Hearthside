"""E (2026-10): numpy recall ranks exactly like the per-item Python cosine, and the recall indexes extend
across ingest instead of being rebuilt."""
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memory import base as memory_method_base
from memory.store import DIMENSIONS
from memory.method import EvidenceMemory
from memory import store as memory_store


def unit(seed):
    rng = random.Random(seed)
    vector = [rng.uniform(-1, 1) for _ in range(DIMENSIONS)]
    norm = sum(x * x for x in vector) ** 0.5
    return [x / norm for x in vector]


def event(i):
    return {"id": f"e{i}", "time": f"2026-01-{1 + i % 28:02d}T12:00:00Z", "user": f"I said thing {i} about topic {i % 9}.",
            "assistant": "Noted.", "source_kind": "conversation"}


def fact(i):
    source = event(i)
    return {"id": f"f{i}", "text": f"User likes thing {i} of topic {i % 9}", "subject": "user", "predicate": f"likes_{i % 5}",
            "value": f"thing {i}", "source_ids": [source["id"]], "date": source["time"][:10], "source_kind": "user",
            "fact_type": "user_fact", "status": "active", "entities": [f"topic {i % 9}"], "supersedes": [],
            "replaces_prior": False, "quotes": [{"source_id": source["id"], "speaker": "user", "quote": source["user"]}]}


def build(n=120):
    events, facts = [event(i) for i in range(n)], [fact(i) for i in range(n)]
    documents = {e["id"]: unit(i) for i, e in enumerate(events)}
    documents.update({f["id"]: unit(10_000 + i) for i, f in enumerate(facts)})
    return EvidenceMemory(events, {"facts": facts}, {"documents": documents, "queries": {}})


KW = dict(budget_chars=3000, fact_packets=4, event_candidates=5, lang="en")


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(memory_store._np, "numpy is part of the brain environment")
        self.np = memory_method_base._np

    def tearDown(self):
        memory_method_base._np = self.np

    def both(self, model, query):
        out = {}
        for backend in ("python", "numpy"):
            memory_method_base._np = None if backend == "python" else self.np
            result = model.retrieve(query, **KW)
            self.assertEqual(result["diagnostics"]["semantic_backend"], backend)
            ranks = ([i["id"] for i, _ in model._rank(model.fact_items, query, hybrid=True)],
                     [i["id"] for i, _ in model._rank(model.event_items, query, hybrid=True)])
            out[backend] = (result["source_ids"], result["text"], ranks)
        return out

    def test_numpy_recall_ranks_exactly_like_the_python_cosine(self):
        model = build()
        for i in range(25):
            query = f"thing {i * 3 % 120} topic {i % 9}"
            model.vectors["queries"][query] = unit(1000 + i)
            out = self.both(model, query)
            self.assertEqual(out["numpy"], out["python"], query)
        self.assertEqual(model._vector_index.count, 240)
        # without a query vector the ranking is lexical and no backend is involved
        memory_method_base._np = self.np
        self.assertIsNone(model.retrieve("no vector for this one", **KW)["diagnostics"]["semantic_backend"])

    def test_indexes_extend_across_ingest_instead_of_rebuilding(self):
        model = build(60)
        query = "thing 5 topic 5"
        model.vectors["queries"][query] = unit(5)
        memory_method_base._np = self.np
        model.retrieve(query, **KW)
        index = model._vector_index
        self.assertEqual(index.count, 120)
        probe = unit(99)
        new = {"id": "e-new", "time": "2026-02-01T12:00:00Z", "user": "something about tea", "assistant": "ok",
               "source_kind": "conversation"}
        calls, real = [], memory_method_base.tokenize

        def counting(text):
            calls.append(text)
            return real(text)
        with patch.object(memory_method_base, "tokenize", counting):
            model.ingest([new], {"facts": []}, {"documents": {"e-new": probe}, "queries": {}})
            model.vectors["queries"]["tea?"] = probe
            model.retrieve("tea?", **KW)
            first = model._rank(model.event_items, "tea?", hybrid=True)[0][0]["id"]
        self.assertIs(model._vector_index, index)                       # extended, not rebuilt
        self.assertEqual(index.count, 121)
        self.assertEqual(first, "e-new")                                # its vector is the query vector
        tokenized = [text for text in calls if text != "tea?"]
        self.assertEqual(len(tokenized), 1)                             # only the new item; 120 counters reused
        self.assertIn("tea", tokenized[0])

    def test_index_is_seeded_from_the_sidecar_after_reload(self):
        model = build(40)
        query = "thing 7 topic 7"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            model.persist(path)
            reloaded = EvidenceMemory.reload(path)
            reloaded.vectors["queries"][query] = model.vectors["queries"][query] = unit(7)
            out = self.both(reloaded, query)
            self.assertEqual(out["numpy"], out["python"])
            self.assertEqual(reloaded._vector_index.count, 80)
            memory_method_base._np = self.np
            self.assertEqual(model.retrieve(query, **KW)["source_ids"], reloaded.retrieve(query, **KW)["source_ids"])


if __name__ == "__main__":
    unittest.main()
