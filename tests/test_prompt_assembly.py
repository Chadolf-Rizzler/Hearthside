"""Prompt assembly through the real brain code: the builders are AST-extracted from the brain's prompt
modules and run offline against the real templates, a fixture history and memory, and a frozen clock."""
import inspect
import re
import unittest

from tests._po_support import extract_webui, pending_on, prepare_prompt_namespace
from contract import emotions, markers, parsing, templates

CURRENT_USER = "Do you remember what I said about the Glass Orchard draft?"
INTERRUPT_BODY = 'I was saying "Then take me along" when he said "Wait, hold on, one thing first."'
BLURT = "Hmm, the draft…"
PENDING = "Why he suddenly asked about that draft"
ROUND_CONTEXT = "CTX-MARKER: the stream title changed to 'Late night chat'."
MEM_A = '[memory A] three months ago in the morning, Alex said: "I finally finished the Glass Orchard draft."'
MEM_B = '[memory B] two weeks ago in the night, I replied: "Take me to the café by the river."'
DEEP_REQUEST = "He asks whether I remember that draft; I am not sure I should bring up his deadline."
INSTRUCTION_END = "and include your thoughts and actions."
REFLECTION_CLOSING_START = "Output in the format agreed above"
DEEP_HISTORY_HEADER = "[Earlier conversation]"
SURFACE_HISTORY_HEADER = "[Recent conversation]"


def _t(n, user, deep_raw, surface="", mode="think", **extra):
    turn = {"turn_id": f"t{n}", "turn_num": n, "ts": f"2026-09-25 20:{10 + 3 * n:02d}:00", "user": user,
            "f_user_text": user, "surface_reply": surface, "f_surface_mode": mode, "deep_raw": deep_raw,
            "reply_lang": "en", "reply_lang_reason": "detected"}
    turn.update(extra)
    return turn


TURNS = [
    _t(1, "Hey Companion, are you there?", '[casual_happy]"Yeah, I\'m here. Long day?"\n[[THINK]] THINK-1 he came early today.'),
    _t(2, "I finally finished the Glass Orchard draft.",
       '[casual_surprise]"You actually finished it?"[casual_playful]"Took you long enough."\n[[THINK]] THINK-2 he finished it at last.',
       surface="Wait, really?", mode="say+think"),
    _t(3, "Mm.", '[casual_neutral]"So what now?"\n[[THINK]] THINK-3 he seems to have more to say.'),
    _t(4, "", '[casual_smile]"Oh, by the way, did you ever try that café by the river?"\n[[THINK]] THINK-4 I suddenly remembered.',
       open_cue="(she remembers the café by the river he mentioned, and speaks first)", mode=""),
    _t(5, "Not yet, maybe this weekend.", '[casual_happy]"Then take me along, at least in a photo."\n[[THINK]] THINK-5 a little hopeful.'),
]
SPEECH = {t["turn_id"]: [s["text"] for s in parsing.extract_deep(t["deep_raw"])["segments"]] for t in TURNS}


def fixture_turns(done=5, interrupt=False):
    turns = [dict(t) for t in TURNS[:done]]
    user = "&" + INTERRUPT_BODY if interrupt else CURRENT_USER
    turns.append({"turn_id": "now", "turn_num": done + 1, "ts": "2026-09-25 21:30:00", "user": user,
                  "f_user_text": INTERRUPT_BODY if interrupt else CURRENT_USER})
    return turns


def non_empty_lines(text):
    return [ln for ln in (text or "").splitlines() if ln.strip()]


def turns_in(text):
    """Fixture turn ids whose first spoken segment appears in `text`."""
    return [tid for tid, segs in SPEECH.items() if segs and segs[0] in text]


def line_end(text, pos):
    nl = text.find("\n", pos)
    return len(text) if nl == -1 else nl


@pending_on("brain")
class PromptAssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ns = prepare_prompt_namespace(extract_webui())
        cls.ns = ns
        cls.state = {"memory": MEM_A, "turns": fixture_turns()}
        cls.interrupt_marker = ns.get("INTERRUPT_MARKER", "&")
        orig_fill = ns.get("_fill_deep_defaults")

        def fill(template, *args, **kw):
            if kw.get("memories_override") is None:
                kw["memories_override"] = cls.state["memory"]
            try:
                params = inspect.signature(orig_fill).parameters
            except (TypeError, ValueError):
                params = {}
            if kw.get("context_hour") is None and "context_hour" in params:
                kw["context_hour"] = 21
            return orig_fill(template, *args, **kw)
        if orig_fill is not None:
            ns["_fill_deep_defaults"] = fill
        ns["build_memories_block"] = lambda *a, **k: cls.state["memory"]
        ns["_unconsolidated_turns"] = lambda *a, **k: list(cls.state["turns"])
        ns["THINKING_LOG"].extend([
            {"id": "think-1", "after_turn_num": 2, "deep_request": "He finished the draft; how do I pick it up?",
             "analysis": "Catch it lightly.", "channels": ["hint"], "hint": "Praise him, then tease him.", "plan": "", "speak": ""},
        ])

    def setUp(self):
        self._set()

    # ------------------------------------------------------------------ helpers
    def _set(self, memory=MEM_A, done=5, interrupt=False, pending=None):
        self.state["memory"] = memory
        self.state["turns"] = fixture_turns(done=done, interrupt=interrupt)
        self.ns["CONVERSATION_HISTORY"][:] = self.state["turns"]
        self.ns["_pending_think"] = pending

    def _lang_kwargs(self, lang="en", reason="detected"):
        params = inspect.signature(self.ns["build_messages"]).parameters
        if "reply_lang" in params:
            kw = {"reply_lang": lang}
            if "reply_lang_reason" in params:
                kw["reply_lang_reason"] = reason
            return kw
        if "lang_line" in params:
            return {"lang_line": emotions.language_line(lang, reason)}
        return {}

    def test_the_language_line_follows_his_message(self):
        """The assembled prompt's [Language] line names the language of his message, with the setting as fallback."""
        cases = (("fr", "Tu es là ?", "French"), ("fr", "こんにちは", "Japanese"),
                 ("fr", "안녕하세요", "Korean"), ("fr", "Are you there?", "English"),
                 ("fr", "Salut", "French"))
        for setting, text, name in cases:
            lang, reason = emotions.reply_lang(setting, message=text)
            parts = self.ns["build_messages"](text, **self._lang_kwargs(lang, reason))
            lines = [ln.strip() for ln in parts["system"].splitlines() if ln.strip().startswith("[Language]")]
            self.assertTrue(lines, text)
            self.assertIn(f"He speaks {name}", lines[-1], text)

    def deep(self, memory=MEM_A, blurt=None, interrupt=False, done=5, pending=None):
        self._set(memory, done, interrupt, pending)
        user = self.interrupt_marker + INTERRUPT_BODY if interrupt else CURRENT_USER
        return self.ns["build_messages"](user, blurted_reply=blurt, **self._lang_kwargs())

    def surface(self, memory=MEM_A, done=5):
        self._set(memory, done)
        return self.ns["build_surface_messages"](CURRENT_USER)

    def reflection(self, memory=MEM_A, done=5):
        self._set(memory, done)
        return self.ns["build_thinking_messages"](DEEP_REQUEST)

    def variants(self):
        return {"normal": self.deep(), "blurt": self.deep(blurt=BLURT), "interrupt": self.deep(interrupt=True),
                "interrupt+blurt": self.deep(blurt=BLURT, interrupt=True), "pending-mind": self.deep(pending=PENDING)}

    def history_region(self, system, memory, current=CURRENT_USER):
        """History block text: the history — ending with the current user line — comes BEFORE the memory
        block; the region starts after the time line and stops at the current line."""
        end = system.index(memory)
        starts = [system.index(c) + len(c) for c in self._time_lines() if c and c in system[:end]]
        start = max(starts) if starts else 0
        return system[start:line_end(system, system.rindex(current, 0, end))]

    # -------------------------------------------------------------------- tests
    def test_extraction_found_the_builders(self):
        for name in ("build_messages", "build_surface_messages", "build_thinking_messages", "_fill_deep_defaults",
                     "build_deep_history", "build_surface_history", "_with_round_context"):
            self.assertIn(name, self.ns, f"{name} not extracted from brain/server.py")

    def test_no_leftover_placeholders(self):
        prompts = dict(self.variants())
        prompts["surface"] = self.surface()
        prompts["reflection"] = self.reflection()
        for label, parts in prompts.items():
            self.assertEqual(templates.leftover_placeholders(parts["system"]), [], f"{label}: system has leftovers")
            self.assertEqual(templates.leftover_placeholders(parts.get("user_content", "")), [], f"{label}: user_content")

    def test_parts_split_for_all_roles(self):
        for label, parts in (("deep", self.deep()), ("surface", self.surface()), ("reflection", self.reflection())):
            for key in ("system_static", "system_dynamic", "system", "user_content"):
                self.assertIn(key, parts, f"{label}: parts[{key!r}] missing (CONTRACT §3.2)")
            self.assertEqual(parts["system"], parts["system_static"] + parts["system_dynamic"], label)
            self.assertNotIn(MEM_A, parts["system_static"], f"{label}: memory inside the static prefix")
            self.assertIn(MEM_A, parts["system_dynamic"], f"{label}: fixture memory not in the prompt")

    def test_static_prefix_identical_across_turns(self):
        pairs = {
            "deep": (self.deep(memory=MEM_A, done=5), self.deep(memory=MEM_B, done=2)),
            "surface": (self.surface(memory=MEM_A, done=5), self.surface(memory=MEM_B, done=2)),
            "reflection": (self.reflection(memory=MEM_A, done=5), self.reflection(memory=MEM_B, done=2)),
        }
        for label, (a, b) in pairs.items():
            self.assertIn(MEM_A, a["system"], label)
            self.assertIn(MEM_B, b["system"], label)
            self.assertNotEqual(a["system_dynamic"], b["system_dynamic"], label)
            self.assertEqual(a["system_static"], b["system_static"], f"{label}: static prefix changed between turns")
            for marker in ("THINK-", "Glass Orchard", "[memory", "Long day?"):
                self.assertNotIn(marker, a["system_static"], f"{label}: per-turn text {marker!r} in the static prefix")

    def test_dynamic_order_time_memory_history(self):
        for label, parts in (("deep", self.deep()), ("surface", self.surface()), ("reflection", self.reflection())):
            system = parts["system"]
            time_candidates = [c for c in self._time_lines() if c and c in system]
            self.assertTrue(time_candidates, f"{label}: no time line found")
            t_pos = system.index(time_candidates[0])
            m_pos = system.index(MEM_A)
            self.assertLess(t_pos, m_pos, f"{label}: the time line must precede the memory block")
            if label != "reflection":
                first_turn = system.index(SPEECH["t5"][0])
                self.assertLess(first_turn, m_pos,
                                f"{label}: history must precede the memory block (cache_p1p2 layout)")
            self.assertGreaterEqual(t_pos, len(parts.get("system_static", "")), f"{label}: time line in the static prefix")

    def _time_lines(self):
        out = []
        if "_local_time_str" in self.ns:
            out.append(self.ns["_local_time_str"]())
        if "_deep_time" in self.ns:
            out.append(self.ns["_deep_time"](21)["time_str"])
        return out

    def test_five_deep_variants_differ_only_after_history(self):
        v = self.variants()
        ends = {}
        for label, parts in v.items():
            system = parts["system"]
            current = INTERRUPT_BODY if "interrupt" in label else CURRENT_USER
            cur_pos = system.rindex(current)
            line_start = system.rfind("\n", 0, cur_pos) + 1
            ends[label] = (line_start, line_end(system, cur_pos))
        normal = v["normal"]["system"]
        base_hist = normal[:ends["normal"][1]]
        base_before_current = normal[:ends["normal"][0]]
        for label in ("blurt", "pending-mind"):
            system = v[label]["system"]
            self.assertEqual(system[:ends[label][1]], base_hist,
                             f"{label}: differs from normal before the end of {{conversation_history}}")
        for label in ("interrupt", "interrupt+blurt"):
            system = v[label]["system"]
            self.assertEqual(system[:ends[label][0]], base_before_current,
                             f"{label}: differs from normal before the current (interrupt) line")
        self.assertEqual(v["interrupt"]["system"][:ends["interrupt"][1]],
                         v["interrupt+blurt"]["system"][:ends["interrupt+blurt"][1]],
                         "interrupt variants differ inside {conversation_history}")
        suffixes = {label: parts["system"][ends[label][1]:] for label, parts in v.items()}
        labels = list(suffixes)
        for i, a in enumerate(labels):
            for b in labels[i + 1:]:
                if {a, b} == {"normal", "interrupt"} or {a, b} == {"blurt", "interrupt+blurt"}:
                    self.assertNotEqual(v[a]["system"], v[b]["system"], f"variants {a} and {b} are identical")
                    continue
                self.assertNotEqual(suffixes[a], suffixes[b], f"variants {a} and {b} have the same tail")
        for label in ("blurt", "interrupt+blurt"):
            self.assertIn(BLURT, suffixes[label], f"{label}: blurt paragraph missing")
            self.assertIn(f"{markers.SAY_CONTINUE_TAG}\n{markers.THINK_TAG}", suffixes[label], label)
        for label in ("normal", "interrupt", "pending-mind"):
            self.assertIn(f"{markers.SAY_TAG}\n{markers.THINK_TAG}", suffixes[label], label)
            self.assertNotIn(f"{markers.SAY_CONTINUE_TAG}\n{markers.THINK_TAG}", suffixes[label], label)
            self.assertNotIn(BLURT, suffixes[label], label)
        self.assertIn(PENDING, suffixes["pending-mind"])
        self.assertNotIn(PENDING, suffixes["normal"])

    def test_instruction_lines(self):
        v = self.variants()
        instr = {}
        for label in ("normal", "blurt", "interrupt", "interrupt+blurt"):
            system = v[label]["system"]
            self.assertNotIn("[TEMPLATE]", system, label)
            lines = non_empty_lines(system)
            # {deep_instruction} is the line right before {language_line}
            self.assertTrue(lines[-2].strip().endswith(INSTRUCTION_END), f"{label}: instruction line {lines[-2]!r}")
            instr[label] = lines[-2].strip()
        self.assertEqual(len(set(instr.values())), 4, f"the four instruction variants are not distinct: {instr}")

    def test_user_content_has_no_language_clause(self):
        for label, parts in self.variants().items():
            self.assertNotIn("[Language]", parts["user_content"], label)

    def test_language_line_is_last(self):
        want = emotions.language_line("en", "detected")
        for label, parts in self.variants().items():
            self.assertEqual(non_empty_lines(parts["system"])[-1].strip(), want, f"{label}: last line is not the language line")
            self.assertEqual(parts["system"].count(want), 1, label)

    def test_round_context_sits_before_pending_mind(self):
        want = emotions.language_line("en", "detected")
        wrap = self.ns["_with_round_context"]
        for label, parts, anchor in (("pending-mind", self.deep(pending=PENDING), PENDING),
                                     ("blurt", self.deep(blurt=BLURT), BLURT),
                                     ("normal", self.deep(), f"{markers.SAY_TAG}\n{markers.THINK_TAG}")):
            out = wrap(parts, ROUND_CONTEXT)
            system = out["system"]
            self.assertIn("[Context supplied for this turn]", system, label)
            self.assertIn(ROUND_CONTEXT, system, label)
            ctx = system.index("[Context supplied for this turn]")
            self.assertLess(ctx, system.rindex(anchor), f"{label}: round context after the per-turn tail")
            self.assertGreater(ctx, system.rindex(CURRENT_USER), f"{label}: round context before the current line")
            self.assertEqual(non_empty_lines(system)[-1].strip(), want, f"{label}: language line no longer last")
            if "system_dynamic" in out:
                self.assertEqual(system, out["system_static"] + out["system_dynamic"], label)
                self.assertEqual(out["system_static"], parts["system_static"], label)
        plain = self.deep()
        self.assertNotIn("[Context supplied for this turn]", wrap(plain, "")["system"], "empty context adds a block")

    def test_deep_history_tags_and_recent_thoughts(self):
        parts = self.deep()
        system = parts["system"]
        region = self.history_region(system, MEM_A)
        completed = [t["turn_id"] for t in TURNS]
        self.assertEqual(turns_in(region), completed, "every finished turn in the history block, in order")
        for t in TURNS:
            for seg in parsing.extract_deep(t["deep_raw"])["segments"]:
                # history speech renders as the spoken text only, without
                # per-segment tone tags (the tag rules live in the static prefix).
                self.assertIn(seg["text"], region, f"{t['turn_id']}: speech missing from the history")
        shown = [tid for tid in completed if f"THINK-{tid[1:]}" in region]
        self.assertNotIn("t1", shown, "the deep thought of an old turn (t1) rendered")
        self.assertNotIn("t2", shown, "the deep thought of an old turn (t2) rendered")
        self.assertIn("t5", shown, "the deep thought of the most recent turn missing")
        self.assertIn(len(shown), (2, 3), f"deep thought shown for {shown}")
        self.assertEqual(shown, completed[-len(shown):], "deep thought only on the last turns")
        self.assertLessEqual(region.count(markers.THINK_TAG), 3)
        self.assertIn(CURRENT_USER, region.splitlines()[-1], "the history ends with the current line")
        self.assertEqual(system.count(DEEP_HISTORY_HEADER), 1, "deep history header once")
        self.assertNotRegex(region, r"(?m)^[^：\n]+：[ \t]*$", "the open-cue turn rendered an empty user line")

    def test_surface_prompt(self):
        parts = self.surface()
        blob = parts["system"] + "\n" + parts.get("user_content", "")
        self.assertIsNone(re.search(r"recall", blob, re.I), "surface prompt mentions recall")
        self.assertIn("The other person's language is ENGLISH", parts["system"])
        self.assertIn(MEM_A, parts["system"])

    def test_surface_history_has_no_tags_or_thoughts(self):
        system = self.surface()["system"]
        self.assertNotIn("THINK-", system)
        for t in TURNS:
            for seg in parsing.extract_deep(t["deep_raw"])["segments"]:
                self.assertNotIn(f"[{seg['tone']}]\"{seg['text']}", system)
                self.assertNotIn(f"[{seg['tone']}]“{seg['text']}", system)
        region = self.history_region(system, MEM_A)
        self.assertEqual(turns_in(region), [t["turn_id"] for t in TURNS], "surface history lost her speech")
        self.assertEqual(system.count(SURFACE_HISTORY_HEADER), 1, "surface history header once")

    def test_reflection_prompt_ends_with_closing_line(self):
        parts = self.reflection()
        last = non_empty_lines(parts["system"])[-1].strip()
        self.assertTrue(last.startswith(REFLECTION_CLOSING_START) and "[ANALYSIS]" in last, f"last line {last!r}")
        self.assertEqual(parts["system"].count(REFLECTION_CLOSING_START), 1)
        self.assertIn(DEEP_REQUEST, parts["system"])
        self.assertLess(parts["system"].index(DEEP_REQUEST), parts["system"].rindex(REFLECTION_CLOSING_START))


if __name__ == "__main__":
    unittest.main()
