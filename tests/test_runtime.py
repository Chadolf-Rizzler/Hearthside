"""Offline integration tests: the real runtime and meter, with fake app and providers."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from brain import runtime
from memory.method import EvidenceMemory
from tests._context_support import fake_context
from hearthside import config as app_config

PAYLOAD = Path(__file__).resolve().parents[1] / "brain" / "persona"


class FakeApp:
    def __init__(self):
        self.view_functions = {}

    def route(self, path, **kwargs):
        def register(fn):
            self.view_functions[path] = fn
            return fn
        return register


class FakeSocket:
    def __init__(self):
        self.handlers = {}
        self.emits = []

    def emit(self, name, payload, **kwargs):
        self.emits.append((name, payload, kwargs))

    def on_event(self, name, fn):
        self.handlers[name] = fn


class Response:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return copy.deepcopy(self.data)

    def close(self):
        pass


class FakeHTTP:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        body = kwargs["json"]
        self.calls.append((url, copy.deepcopy(body)))
        if url.endswith("/embed"):
            return Response({"embeddings": [[1.0] + [0.0] * 767 for _ in body["texts"]]})
        sources = json.loads(body["messages"][0]["content"])
        source = sources[0]
        record = {"id": "f1", "text": "The user lives in Alder Bay.", "subject": "user",
                  "predicate": "lives_in", "value": "Alder Bay", "source_ids": [source["source_id"]],
                  "date": source["date"][:10], "source_kind": "user", "fact_type": "user_fact",
                  "status": "active", "entities": ["Alder Bay"], "supersedes": [],
                  "replaces_prior": False, "valid_from": None, "valid_to": None,
                  "quotes": [{"source_id": source["source_id"], "speaker": "user",
                              "quote": source["speakers"]["user"]}]}
        return Response({"choices": [{"message": {"content": json.dumps({"facts": [record]})},
                                      "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 100, "completion_tokens": 80}})


class InlineThread:
    def __init__(self, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        (self.root / "brain").mkdir()
        config = {"memory_budget_chars": 8000, "recent_turns": 12, "recent_chars": 16000}
        app_config.write_section("app", config, self.root)
        self.history = []
        self.http = FakeHTTP()
        self.socket = FakeSocket()
        self.captured = []
        self.ctx = fake_context(
            self.root, app=FakeApp(), socketio=self.socket, http=self.http, jsonify=lambda value: value,
            history=self.history, history_lock=threading.RLock(), active_lock=threading.RLock())
        self.ctx.save_history = lambda: None
        self.ctx.parsed_deep = lambda raw: (raw.split("PRIVATE")[0], "")
        self.ctx.find_turn = lambda tid: next((t for t in self.history if t["turn_id"] == tid), None)
        self.ctx.discard_turn = lambda tid: self.history.__setitem__(
            slice(None), [t for t in self.history if t["turn_id"] != tid])

        def fill(template, memories_override=None, **kwargs):
            return template.replace("{memories_block}", memories_override if memories_override is not None else "LEGACY")
        self.ctx.fill_deep_defaults = fill
        for name in ("build_surface_messages", "build_messages", "build_thinking_messages"):
            setattr(self.ctx, name,
                    lambda *a, **k: {"system": self.ctx.fill_deep_defaults("MEMORY: {memories_block}"),
                                     "user_content": "hello"})
        self.ctx.run_reflection = lambda *a: self.ctx.build_thinking_messages()

        def run(*args):
            self.captured.extend([self.ctx.build_surface_messages("hello"), self.ctx.build_messages("hello")])
            return "done"
        self.ctx.run_generation = run

        def protect():
            if not self.history:
                return False
            self.history[-1]["protected"] = True
            return True
        self.ctx.protect_latest = protect
        self.ctx.pending_seq = 0

        def reset_pending_state():
            self.ctx.pending_think = None
            self.ctx.pending_seq += 1
        self.ctx.reset_pending_state = reset_pending_state

    def tearDown(self):
        self.temp.cleanup()

    def install(self, seeded=False):
        if seeded:
            source = {"id": "seed-e1", "time": "2026-01-01T12:00:00Z", "user": "I live in Alder Bay.",
                      "assistant": "Thank you.", "source_kind": "conversation"}
            EvidenceMemory([source], {"facts": []}, {"documents": {"seed-e1": [1.0] + [0.0] * 767}}).persist(
                self.root / "data/memory/live/state.json")
        runtime.register(self.ctx)

    def turn(self, **overrides):
        value = {"turn_id": "live-test-1", "ts": "2026-01-02 12:00:00", "user": "I live in Alder Bay.",
                 "f_user_text": "I live in Alder Bay.", "surface_reply": "Oh?", "deep_raw": "I see.PRIVATE internal",
                 "f_surface_mode": "say+think", "protected": True, "f_generation_complete": True,
                 "f_speech_done": True}
        value.update(overrides)
        self.history.append(value)
        return value

    def test_install_and_status_are_offline(self):
        self.install(seeded=True)
        result = self.ctx.app.view_functions["/api/status"]()
        self.assertEqual(result["memory"]["events"], 1)
        self.assertEqual(self.http.calls, [])

    def test_completed_public_turn_archives_and_waits_for_a_model(self):
        # Without config/settings.json → llm there is no memory writer: the turn is archived and the write waits, it is not
        # silently dropped or invented.
        self.install()
        turn = self.turn()
        with patch.object(runtime.threading, "Thread", InlineThread):
            self.ctx.archive_turn(turn["turn_id"])
            self.ctx.archive_turn(turn["turn_id"])
        memory = self.ctx.memory
        self.assertEqual(memory.status()["events"], 1)
        self.assertEqual(memory.status()["facts"], 0)
        self.assertEqual(memory.status()["pending"], 0)
        stored = memory.model.events[0]
        self.assertEqual(stored["source_kind"], "conversation")
        self.assertEqual(stored["assistant"], "Oh?\nI see.")
        self.assertNotIn("PRIVATE", json.dumps(stored))
        self.assertEqual(self.http.calls, [])      # no model server: nothing is sent

    def test_interrupted_operator_and_unplayed_turns_are_not_archived(self):
        self.install()
        for i, extra in enumerate(({"interrupted": True}, {"inject_cue": "operator"},
                                   {"f_generation_complete": False}, {"f_speech_done": False})):
            turn = self.turn(turn_id=f"turn-{i}", **extra)
            self.ctx.archive_turn(turn["turn_id"])
        self.assertEqual(self.ctx.memory.status()["events"], 0)
        self.assertEqual(self.http.calls, [])

    def test_retrieved_memory_reaches_surface_deep_and_reflection(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        result = self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        self.assertEqual(result, "done")
        reflected = self.ctx.run_reflection("check", target_turn_id=turn["turn_id"])
        for parts in [*self.captured, reflected]:
            self.assertIn("Alder Bay", parts["system"])
            self.assertNotIn("LEGACY", parts["system"])
        self.assertEqual({p["_f_phase"] for p in self.captured}, {"surface", "deep"})
        self.assertEqual(reflected["_f_phase"], "reflection")
        self.assertNotIn(turn["turn_id"], self.ctx.active)

    def test_memory_block_carries_heading_only_when_evidence_exists(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        by_phase = {p["_f_phase"]: p for p in self.captured}
        self.assertEqual(set(by_phase), {"surface", "deep"})
        # Deep and reflection get the heading above the evidence; the surface gets the bare block.
        heading = "[Memory records]"
        self.assertIn(heading, by_phase["deep"]["system"])
        self.assertLess(by_phase["deep"]["system"].index(heading), by_phase["deep"]["system"].index("Alder Bay"))
        self.assertEqual(by_phase["deep"]["system"].count(heading), 1)
        self.assertNotIn(heading, by_phase["surface"]["system"])
        self.assertIn("Alder Bay", by_phase["surface"]["system"])
        reflected = self.ctx.run_reflection("check", target_turn_id=turn["turn_id"])
        self.assertIn(heading, reflected["system"])
        # The stored evidence text stays raw; the heading is added only at prompt time.
        self.assertNotIn(heading, turn["f_memory_text"])
        self.assertFalse(hasattr(runtime, "_local_role_leak"))
        # No evidence, no heading: outside a retrieval scope the block is empty.
        self.assertEqual(self.ctx.memory_block(), "")
        self.assertEqual(self.ctx.fill_deep_defaults("MEMORY: {memories_block}"), "MEMORY: ")
        self.assertEqual(self.ctx.fill_deep_defaults("MEMORY: {memories_block}", memories_override=""), "MEMORY: ")

    def _query_texts(self):
        return [text for url, body in self.http.calls if url.endswith("/embed") and body.get("task_type") == "query"
                for text in body["texts"]]

    def test_short_follow_up_anchors_on_last_substantive_user_turn(self):
        self.install(seeded=True)
        substantive = "My batteries came from an agriculture drone project and they cost four thousand dollars each."
        self.turn(turn_id="t-long", f_user_text=substantive)
        self.turn(turn_id="t-short-1", f_user_text="OkayOkay.")
        self.turn(turn_id="t-short-2", f_user_text="Yeah, I told you.")
        turn = self.turn(turn_id="t-now", f_user_text="Do you not remember?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertIn(substantive, query)
        self.assertIn("Yeah, I told you.", query)
        self.assertIn("Do you not remember?", query)
        self.assertNotIn("OkayOkay.", query)

    def test_heading_can_be_switched_off_by_config(self):
        config = app_config.read_section("app", self.root)
        config["memory_block_header"] = ""
        app_config.write_section("app", config, self.root)
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        for parts in self.captured:
            self.assertNotIn("[Memory records]", parts["system"])
            self.assertIn("Alder Bay", parts["system"])

    def test_short_input_without_recall_cue_keeps_one_turn_rule(self):
        self.install(seeded=True)
        self.turn(turn_id="t-long", f_user_text="My batteries came from an agriculture drone project and they cost four thousand dollars each.")
        self.turn(turn_id="t-short", f_user_text="Haha, yeah.")
        turn = self.turn(turn_id="t-now", f_user_text="Where did my sister move?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertEqual(query, "Haha, yeah.\nWhere did my sister move?")

    def test_long_input_is_its_own_query_and_lookback_is_bounded(self):
        self.install(seeded=True)
        self.turn(turn_id="t-old", f_user_text="An old substantive topic about the museum trip with my cousin on Sunday afternoon.")
        for i in range(7):
            self.turn(turn_id=f"t-s{i}", f_user_text="Mm.")
        turn = self.turn(turn_id="t-now", f_user_text="Really?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertNotIn("museum", query)  # beyond the six-turn lookback
        self.assertEqual(query.count("Mm."), 1)
        self.history.clear()
        self.captured.clear()
        long_input = ("I bought a DC to AC inverter and connected it to four drone batteries to run an induction stove "
                      "for noodles at home, and each battery can put out sixteen kilowatts so the four together reach sixty-four.")
        self.turn(turn_id="t-prev", f_user_text="Something short.")
        turn = self.turn(turn_id="t-now2", f_user_text=long_input, f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.ctx.active[turn["turn_id"]] = entry
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        self.assertEqual(self._query_texts()[-1], long_input)

    def test_local_embeddings_are_recorded_as_local(self):
        self.install(seeded=True)
        self.ctx.memory.retrieve("Alder Bay")
        # The local embedder answers through its own /embed endpoint, never the model server, and the
        # call is settled (no request left in flight).
        self.assertTrue(any(url.endswith("/embed") for url, _ in self.http.calls))
        self.assertFalse(any("/chat/completions" in url for url, _ in self.http.calls))
        self.assertEqual(self.ctx.meter.summary()["active_requests"], 0)

    def test_cancelled_turn_does_not_start_query_or_generation(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        cancel = threading.Event()
        cancel.set()
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", {"cancel": cancel})
        self.assertEqual(self.http.calls, [])
        self.assertEqual(self.captured, [])

    def test_cancel_during_query_stops_before_generation(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        cancel = threading.Event()
        original_post = self.http.post
        def cancel_after_post(*args, **kwargs):
            response = original_post(*args, **kwargs)
            cancel.set()
            return response
        self.http.post = cancel_after_post
        self.ctx.run_generation("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", {"cancel": cancel})
        self.assertEqual(len(self.http.calls), 1)
        self.assertEqual(self.captured, [])

    def test_recent_history_bound_and_reflection_endpoint(self):
        self.install()
        for number in range(20):
            self.turn(turn_id=f"turn-{number}")
        # The reflected target should see its own bounded historical prefix,
        # excluding user messages that arrived while reflection was queued.
        self.ctx.build_thinking_messages = lambda: {"ids": [t["turn_id"] for t in self.ctx.unconsolidated_turns()]}
        result = self.ctx.run_reflection("check", target_turn_id="turn-15")
        # telemetry_history/cache_p1p2 updates: reflection sees the full unconsolidated
        # prefix up to its target turn; the window bound now applies at prompt build.
        self.assertEqual(result["ids"], [f"turn-{n}" for n in range(16)])
        self.assertEqual(result["ids"][-1], "turn-15")
        self.assertNotIn("turn-16", result["ids"])


if __name__ == "__main__":
    unittest.main()
