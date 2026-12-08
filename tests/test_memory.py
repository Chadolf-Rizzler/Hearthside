"""Offline live-runtime tests with invented evidence and metered-callback fakes."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from memory import method as memory_method
from memory.service import MemoryRuntime
from memory.store import DIMENSIONS
from memory.method import EvidenceMemory
from memory import store as memory_store

ROOT = Path(__file__).resolve().parents[1]


def event(ident="e1", user="I live in Alder Bay.", day=1):
    return {"id": ident, "time": f"2026-01-{day:02d}T12:00:00Z", "user": user,
            "assistant": "Thanks for telling me.", "source_kind": "conversation"}


def fact(source, ident, value="Alder Bay", replaces=False):
    return {"id": ident, "text": "User lives in " + value, "subject": "user",
            "predicate": "lives_in", "value": value, "source_ids": [source["id"]],
            "date": source["time"][:10], "source_kind": "user", "fact_type": "user_fact",
            "status": "active", "entities": [value], "supersedes": [],
            "replaces_prior": replaces,
            "quotes": [{"source_id": source["id"], "speaker": "user", "quote": source["user"]}]}


class Callbacks:
    def __init__(self):
        self.extractions = []
        self.embeddings = []
        self.fail_extract = False
        self.fail_embed = False

    def extract(self, events, chunk_id):
        self.extractions.append((copy.deepcopy(events), chunk_id))
        if self.fail_extract:
            raise TimeoutError("uncertain extraction result")
        source = events[0]
        correction = "Correction" in source["user"]
        return [fact(source, "fact-" + chunk_id, "Birch Cove" if correction else "Alder Bay", correction)]

    def embed(self, texts, task_type):
        self.embeddings.append((list(texts), task_type))
        if self.fail_embed:
            raise TimeoutError("uncertain embedding result")
        return [[1.0] + [0.0] * (DIMENSIONS - 1) for _ in texts]


class MemoryRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        # resolved: when TEMP is an 8.3 short path (a long user name), the store resolves its folder to the long name
        self.folder = Path(self.temp.name).resolve()
        self.callbacks = Callbacks()

    def tearDown(self):
        self.temp.cleanup()

    def runtime(self, **kwargs):
        return MemoryRuntime(self.folder, self.callbacks.extract, self.callbacks.embed, **kwargs)

    def test_archive_immediate_idempotent_and_public_only(self):
        memory = self.runtime()
        source = event()
        source.update(deep_raw="private thought", thought="private", context_inject="operator note")
        self.assertTrue(memory.archive(source)["queued"])
        self.assertTrue(memory.archive(source)["duplicate"])
        self.assertEqual(self.callbacks.extractions, [])
        self.assertEqual(self.callbacks.embeddings, [])
        stored = EvidenceMemory.reload(self.folder / "state.json").events[0]
        self.assertEqual(stored, event())
        self.assertNotIn("private", json.dumps(stored))
        source["user"] = "conflicting evidence"
        with self.assertRaises(ValueError):
            memory.archive(source)

    def test_flush_persistence_no_duplicate_dispatch_after_restart(self):
        memory = self.runtime()
        memory.archive(event())
        self.assertEqual(memory.flush_pending()["completed"], 1)
        self.assertEqual(len(self.callbacks.extractions), 1)
        self.assertEqual(len(self.callbacks.embeddings), 1)
        self.assertEqual(memory.status()["facts"], 1)
        restarted = self.runtime()
        self.assertEqual(restarted.flush_pending()["attempted"], 0)
        self.assertEqual(restarted.status()["facts"], 1)
        self.assertTrue(restarted.archive(event())["duplicate"])

    def test_extraction_timeout_blocked_no_automatic_retry(self):
        self.callbacks.fail_extract = True
        memory = self.runtime()
        memory.archive(event())
        self.assertEqual(memory.flush_pending()["completed"], 0)
        memory = self.runtime()
        self.callbacks.fail_extract = False
        memory.flush_pending()
        self.assertEqual(len(self.callbacks.extractions), 1)
        self.assertEqual(memory.status()["blocked"], 1)
        self.assertEqual(memory.status()["events"], 1)

    def test_embedding_timeout_preserves_extraction_response(self):
        self.callbacks.fail_embed = True
        memory = self.runtime()
        memory.archive(event())
        memory.flush_pending()
        job = json.loads(next((self.folder / "jobs").glob("*.json")).read_text())
        self.assertEqual(job["state"], "blocked")
        self.assertEqual(len(job["extraction_result"]), 1)
        self.assertEqual(len(job["facts"]), 1)
        self.runtime().flush_pending()
        self.assertEqual(len(self.callbacks.extractions), 1)
        self.assertEqual(len(self.callbacks.embeddings), 1)

    def test_query_cache_survives_restart_and_bounds_prompt(self):
        memory = self.runtime(budget_chars=1000)
        memory.archive(event())
        first = memory.retrieve("Where do I live?")
        second = self.runtime(budget_chars=1000).retrieve("Where do I live?")
        self.assertEqual(first["text"], second["text"])
        self.assertLessEqual(len(first["text"]), 1000)
        self.assertEqual(len(self.callbacks.embeddings), 1)
        self.assertEqual(self.callbacks.embeddings[0][1], "query")

    def test_failed_query_is_lexical_then_retried(self):
        """A failed query embedding degrades memory to BM25 for this process only: a restart discards the
        leftover, so the next ask embeds again instead of leaving the brain degraded for good."""
        self.callbacks.fail_embed = True
        memory = self.runtime()
        memory.archive(event())
        result = memory.retrieve("Alder Bay")
        self.assertIn("Alder Bay", result["text"])
        self.assertEqual(result["diagnostics"]["retrieval_mode"], "BM25")
        self.assertTrue(result["diagnostics"]["runtime_degraded"])
        self.assertEqual(memory.status()["query_embeddings_blocked"], 1)
        self.assertTrue(memory.status()["degraded"])
        # a restart: the unfinished entry is discarded, nothing is blocked before anyone asks
        restarted = self.runtime()
        self.assertEqual(restarted.status()["query_embeddings_blocked"], 0)
        self.assertFalse(restarted.status()["degraded"])
        # the embedder is back: the same query embeds again and memory is whole
        self.callbacks.fail_embed = False
        again = restarted.retrieve("Alder Bay")
        self.assertEqual(len(self.callbacks.embeddings), 2)
        self.assertFalse(again["diagnostics"]["runtime_degraded"])
        self.assertEqual(restarted.status()["query_embeddings_blocked"], 0)

    def test_concurrent_query_misses_dispatch_only_once(self):
        memory = self.runtime()
        memory.archive(event())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(memory.retrieve, ["Alder Bay"] * 8))
        self.assertEqual(len(self.callbacks.embeddings), 1)
        self.assertEqual(len({r["text"] for r in results}), 1)

    def test_invalid_fact_is_quarantined_and_raw_evidence_remains(self):
        def bad_extract(events, chunk_id):
            record = fact(events[0], "bad-fact")
            record["quotes"][0]["quote"] = "This quote never occurred."
            return [record]
        memory = MemoryRuntime(self.folder, bad_extract, self.callbacks.embed)
        memory.archive(event())
        self.assertEqual(memory.flush_pending()["completed"], 1)
        self.assertEqual(memory.status()["facts"], 0)
        job = json.loads(next((self.folder / "jobs" / "completed").glob("*[0-9a-f].json")).read_text())
        self.assertEqual(job["quarantined"][0]["id"], "bad-fact")
        self.assertIn("Alder Bay", memory.retrieve("Alder Bay")["text"])

    def test_isolated_parser_rejections_do_not_block_original_embeddings(self):
        def extracted_with_rejections(events, chunk_id):
            return {"facts": [fact(events[0], "good-fact")], "rejected": [
                {"id": "bad-fact", "reason": "Assistant claim is not a user fact", "index": 1,
                 "record": {"text": "Rejected raw proposal must stay outside runtime metadata"}}]}
        memory = MemoryRuntime(self.folder, extracted_with_rejections, self.callbacks.embed)
        memory.archive(event())
        self.assertEqual(memory.flush_pending()["completed"], 1)
        status = memory.status()
        self.assertEqual(status["facts"], 1)
        self.assertEqual(status["quarantined_facts"], 1)
        self.assertEqual(status["blocked"], 0)
        self.assertEqual(len(self.callbacks.embeddings), 1)
        job = json.loads(next((self.folder / "jobs" / "completed").glob("*[0-9a-f].json")).read_text())
        self.assertEqual(job["quarantined"], [{"id": "bad-fact", "reason": "Assistant claim is not a user fact", "index": 1}])
        self.assertNotIn("Rejected raw proposal", json.dumps(job))
        self.assertEqual(self.runtime().status()["quarantined_facts"], 1)

    def test_all_extracted_rows_quarantined_still_embeds_original(self):
        def rejected_only(events, chunk_id):
            return {"facts": [], "rejected": [{"id": "bad", "index": 0, "reason": "bad quote"}]}
        memory = MemoryRuntime(self.folder, rejected_only, self.callbacks.embed)
        memory.archive(event())
        self.assertEqual(memory.flush_pending()["completed"], 1)
        self.assertEqual(memory.status()["quarantined_facts"], 1)
        self.assertEqual(memory.status()["facts"], 0)
        self.assertEqual(len(self.callbacks.embeddings[0][0]), 1)

    def test_correction_survives_persistence(self):
        memory = self.runtime()
        memory.archive(event())
        memory.flush_pending()
        memory.archive(event("e2", "Correction: I live in Birch Cove now, not Alder Bay.", 2))
        memory.flush_pending()
        result = self.runtime().retrieve("Alder Bay home")
        self.assertEqual(result["diagnostics"]["correction_links"], 1)
        # (natural-language rendering): the superseded marker replaces the old
        # "superseded; not current" state label.
        self.assertIn("(later corrected; the current version follows)", result["text"])
        self.assertIn("Birch Cove", result["text"])

    def test_restart_recovers_raw_journal_and_blocks_uncertain_stage(self):
        memory = self.runtime()
        memory.archive(event())
        path = next((self.folder / "jobs").glob("*.json"))
        job = json.loads(path.read_text())
        job["state"] = "extracting"
        path.write_text(json.dumps(job))
        EvidenceMemory([], {"facts": []}).persist(self.folder / "state.json")
        restarted = self.runtime()
        self.assertEqual(restarted.status()["events"], 1)
        self.assertEqual(restarted.status()["blocked"], 1)
        restarted.flush_pending()
        self.assertEqual(self.callbacks.extractions, [])

    def test_flush_is_bounded_and_close_has_no_paid_side_effect(self):
        memory = self.runtime(max_jobs_per_flush=1)
        memory.archive(event())
        memory.archive(event("e2", day=2))
        self.assertEqual(memory.flush_pending()["completed"], 1)
        self.assertEqual(memory.status()["pending"], 1)
        memory.close()
        self.assertTrue(memory.flush_pending()["closed"])
        self.assertEqual(len(self.callbacks.extractions), 1)

    def test_received_results_resume_without_repeating_paid_stage(self):
        memory = self.runtime()
        memory.archive(event())
        path = next((self.folder / "jobs").glob("*.json"))
        job = json.loads(path.read_text())
        job.update(state="extraction_received", extraction_result=[fact(event(), "recovered-fact")])
        path.write_text(json.dumps(job))
        memory = self.runtime()
        self.assertEqual(memory.flush_pending()["completed"], 1)
        self.assertEqual(self.callbacks.extractions, [])
        self.assertEqual(len(self.callbacks.embeddings), 1)
        # Simulate the final atomic snapshot succeeding before the job's final
        # checkpoint: repeated local ingest must not duplicate facts or APIs.
        done = self.folder / "jobs" / "completed" / path.name          # finished files are archived there
        job = json.loads(done.read_text())
        job["state"] = "embedding_received"
        path.write_text(json.dumps(job))
        done.unlink()
        memory = self.runtime()
        self.assertEqual(memory.flush_pending()["completed"], 1)
        self.assertEqual(memory.status()["facts"], 1)
        self.assertEqual(len(self.callbacks.embeddings), 1)

    def test_operator_interruption_empty_and_invalid_date_rejected(self):
        memory = self.runtime()
        for changes in ({"source_kind": "operator_cue"}, {"interrupted": True},
                        {"user": "", "assistant": ""}, {"time": "not a date"}):
            source = event()
            source.update(changes)
            with self.assertRaises(ValueError):
                memory.archive(source)
        self.assertEqual(memory.status()["events"], 0)

    # scaling: archived job files, batched snapshot writes, vector sidecar
    def finished_job(self, name=None):
        done = self.folder / "jobs" / "completed"
        return next(p for p in done.glob("*.json") if p.name != "totals.json" and (name is None or p.name == name))

    def test_finished_job_files_are_archived_and_their_counts_survive_restart(self):
        memory = self.runtime()
        memory.archive(event())
        memory.archive(event("e2", day=2))
        self.assertEqual(memory.flush_pending()["completed"], 2)
        jobs = self.folder / "jobs"
        self.assertEqual(list(jobs.glob("*.json")), [])                        # nothing finished stays in the live folder
        self.assertEqual(len(list((jobs / "completed").glob("*.json"))), 3)   # two receipts + totals.json
        status = memory.status()
        self.assertEqual((status["job_states"], status["pending"], status["unsettled"]), ({"complete": 2}, 0, 0))
        restarted = self.runtime()
        self.assertEqual(restarted.status()["job_states"], {"complete": 2})
        self.assertEqual(restarted.flush_pending()["attempted"], 0)
        (jobs / "completed" / "totals.json").unlink()                         # lost counts are rebuilt once
        self.assertEqual(self.runtime().status()["job_states"], {"complete": 2})
        self.assertTrue((jobs / "completed" / "totals.json").exists())

    def test_snapshot_is_written_once_per_batch_after_the_turn_in_flight(self):
        memory = self.runtime()
        talking = [True]
        memory.persist_gate = lambda: not talking[0]
        real, writes = EvidenceMemory.persist, []

        def counting(model, path):
            writes.append(Path(path).name)
            return real(model, path)
        with patch.object(EvidenceMemory, "persist", counting):
            memory.archive(event())
            memory.archive(event("e2", day=2))
            self.assertEqual(writes, [])                                       # deferred: a turn is in flight
            result = memory.flush_pending()
            self.assertEqual((result["completed"], result["settled"]), (2, False))
            self.assertEqual((memory.status()["facts"], memory.status()["unsettled"]), (2, 2))   # in memory already
            self.assertEqual(EvidenceMemory.reload(self.folder / "state.json").events, [])          # not on disk yet
            self.assertEqual(sorted(json.loads(p.read_text())["state"] for p in (self.folder / "jobs").glob("*.json")),
                             ["vectors_ready", "vectors_ready"])
            self.assertEqual(memory.status()["job_states"], {"ingested": 2})
            self.assertEqual(memory.flush_pending()["attempted"], 0)           # not dispatched twice
            self.assertFalse(memory.settle())
            talking[0] = False                                                 # the turn ended
            self.assertTrue(memory.settle())
            self.assertEqual(writes, ["state.json"])                           # one write for the whole batch
        self.assertEqual(len(EvidenceMemory.reload(self.folder / "state.json").facts), 2)
        self.assertEqual(list((self.folder / "jobs").glob("*.json")), [])
        self.assertEqual(memory.status()["job_states"], {"complete": 2})

    def test_crash_before_the_batched_write_loses_nothing_and_repeats_no_api_call(self):
        memory = self.runtime()
        memory.persist_gate = lambda: False
        memory.archive(event())
        memory.flush_pending()
        self.assertEqual(memory.status()["unsettled"], 1)
        calls = (len(self.callbacks.extractions), len(self.callbacks.embeddings))
        revived = self.runtime()                                               # the process died before settle
        self.assertEqual(revived.status()["events"], 1)                        # the journal restored the event
        self.assertEqual(revived.flush_pending()["completed"], 1)              # resumed from the stored vectors
        self.assertEqual((revived.status()["facts"], revived.status()["unsettled"]), (1, 0))
        self.assertEqual(calls, (len(self.callbacks.extractions), len(self.callbacks.embeddings)))

    def test_deferred_snapshot_write_is_forced_after_the_cap(self):
        clock = [1000.0]
        memory = self.runtime(clock=lambda: clock[0], persist_delay_s=120)
        memory.persist_gate = lambda: False                                    # never a quiet moment
        memory.archive(event())
        memory.flush_pending()
        self.assertFalse(memory.settle())
        self.assertEqual(memory.status()["persist_due_in_s"], 120.0)
        clock[0] += 119
        self.assertFalse(memory.settle())
        clock[0] += 1
        self.assertTrue(memory.settle())
        self.assertIsNone(memory.status()["persist_due_in_s"])
        self.assertEqual(len(EvidenceMemory.reload(self.folder / "state.json").facts), 1)

    def test_vectors_sit_in_a_binary_sidecar_and_round_trip(self):
        values = [0.1 * (i % 7) + 0.01 for i in range(DIMENSIONS)]             # not float32-exact on purpose
        norm = sum(v * v for v in values) ** 0.5
        unit = [v / norm for v in values]
        memory = MemoryRuntime(self.folder, self.callbacks.extract, lambda texts, task_type: [list(unit) for _ in texts])
        memory.archive(event())
        memory.flush_pending()
        state = json.loads((self.folder / "state.json").read_text("utf-8"))
        self.assertNotIn("documents", state["vectors"])
        sidecar = self.folder / state["vectors"]["sidecar"]["file"]
        self.assertEqual(memory_store.sidecar_files(self.folder / "state.json"), [sidecar])
        self.assertEqual(sidecar.stat().st_size, 2 * DIMENSIONS * 4)           # event + fact, float32 rows
        self.assertEqual(state["vectors"]["sidecar"]["count"], 2)
        reloaded = EvidenceMemory.reload(self.folder / "state.json")
        stored = reloaded._vector_payload(reloaded.vectors)["documents"]
        self.assertEqual(len(stored), 2)
        self.assertLess(max(abs(a - b) for a, b in zip(stored["e1"], unit, strict=False)), 1e-6)
        self.assertIn("Alder Bay", memory.retrieve("Alder Bay")["text"])
        # unchanged vectors: a further write touches the JSON only
        with patch.object(memory_method, "_replace_file", wraps=memory_store._replace_file) as replaced:
            memory.model.persist(self.folder / "state.json")
        self.assertEqual([Path(call.args[0]).name for call in replaced.call_args_list], ["state.json"])
        # the float32 round trip is not a conflict when a job's final checkpoint is repeated after a crash
        done = self.finished_job()
        job = json.loads(done.read_text())
        job["state"] = "embedding_received"
        (self.folder / "jobs" / done.name).write_text(json.dumps(job))
        done.unlink()
        revived = MemoryRuntime(self.folder, self.callbacks.extract, lambda texts, task_type: [list(unit) for _ in texts])
        self.assertEqual((revived.flush_pending()["completed"], revived.status()["blocked"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
