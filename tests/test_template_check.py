"""Template anchor self-check on the real prompt files: `contract.templates.check_template_dir()` reports no
problem, and the layout rules it does not cover are asserted here."""
import re
import unittest

from tests._po_support import PROMPTS, pending_on
from contract import emotions, templates

FILES = {"deep": "deep.txt", "surface": "surface.txt", "thinking": "thinking.txt"}
# Anything shaped like a template placeholder ({name}); JSON-ish braces in prose are ignored.
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
REFLECTION_CLOSING_START = "Output in the format agreed above"
SFX_BAD_EXAMPLE = '[casual_happy]"Haha[[SFX:Name]]"'


def is_reflection_closing(line):
    line = line.strip()
    return (line.startswith(REFLECTION_CLOSING_START) and "guidance first" in line
            and "[ANALYSIS]" in line and line.rfind("last") > line.find("[ANALYSIS]"))


def read(name):
    return (PROMPTS / name).read_bytes().decode("utf-8")


def non_empty_lines(text):
    return [ln for ln in text.splitlines() if ln.strip()]


@pending_on("templates")
class TemplateCheckTests(unittest.TestCase):
    def test_check_template_dir_reports_no_problems(self):
        result = templates.check_template_dir(PROMPTS)
        self.assertEqual(set(result), set(FILES.values()))
        problems = {name: p for name, p in result.items() if p}
        self.assertEqual(problems, {}, "contract --check-templates problems:\n" + "\n".join(
            f"{name}: {p}" for name, ps in problems.items() for p in ps))

    def test_the_memory_time_rule_forbids_inventing_a_morning(self):
        """The perceived phrases are relative; the prompt must forbid turning one into a day or a time of day."""
        text = read("deep.txt")
        self.assertIn('I never turn "a few hours ago" into "this morning"', text)
        self.assertIn("if no line says when, I say I don't remember when", text)

    def test_each_placeholder_appears_once(self):
        for kind, name in FILES.items():
            text = read(name)
            counts = {}
            for n in PLACEHOLDER_RE.findall(text):
                counts[n] = counts.get(n, 0) + 1
            # identity tokens ({user_name}, {city}) are prose, and may be used as often as the story needs
            repeated = {n: c for n, c in counts.items() if c > 1 and n not in templates.IDENTITY_PLACEHOLDERS}
            self.assertEqual(repeated, {}, f"{name}: placeholders repeated")
            required = {"deep": templates.DEEP_REQUIRED, "surface": templates.SURFACE_REQUIRED, "thinking": templates.THINKING_REQUIRED}[kind]
            self.assertEqual([n for n in required if counts.get(n) != 1], [], f"{name}: required placeholders not exactly once")

    def test_tsundere_example_kept_verbatim(self):
        self.assertIn(templates.TSUNDERE_EXAMPLE, read(FILES["deep"]))

    def test_surface_has_no_recall(self):
        text = read(FILES["surface"])
        hits = [ln.strip() for ln in text.splitlines() if re.search(r"recall", ln, re.I)]
        self.assertEqual(hits, [], "surface.txt still mentions recall")

    def test_static_region_has_only_identity_placeholders(self):
        for name in FILES.values():
            text = templates.expand_fragments(read(name), PROMPTS)
            static, _ = templates.split_static(text)
            # identity tokens ({user_name}, {city}, {persona_name}) are prose and belong to the static prefix too
            found = set(PLACEHOLDER_RE.findall(static)) - set(templates.IDENTITY_PLACEHOLDERS)
            self.assertEqual(found, set(), f"{name}: per-turn placeholders before {templates.DYNAMIC_START}")
            self.assertNotIn("{daily_context}", text, f"{name}: removed scene split point still present")
            self.assertNotIn("{current_scene}", text, f"{name}: removed scene placeholder still present")


@pending_on("templates")
class TemplateLayoutTests(unittest.TestCase):
    """Template details that check_template() does not look at."""

    def test_deep_language_line_is_last(self):
        self.assertEqual(non_empty_lines(read(FILES["deep"]))[-1].strip(), "{language_line}")

    def test_dynamic_order(self):
        """After the static region: time line, history, memory block, then the per-turn tail."""
        orders = {
            "deep": ["current_time", "conversation_history", "memories_block", "pending_mind",
                     "blurt_block", "say_marker", "deep_instruction", "language_line"],
            "surface": ["current_time", "conversation_history", "memories_block", "detected_lang"],
            "thinking": ["current_time", "thinking_history", "memories_block", "deep_request"],
        }
        for kind, order in orders.items():
            text = read(FILES[kind])
            pos = [text.find("{" + n + "}") for n in order]
            self.assertEqual([n for n, p in zip(order, pos, strict=False) if p == -1], [], f"{FILES[kind]}: missing placeholders")
            self.assertEqual(pos, sorted(pos), f"{FILES[kind]}: dynamic placeholders out of the expected order")

    def test_deep_has_no_template_literal_or_action_ban(self):
        text = read(FILES["deep"])
        self.assertNotIn("[TEMPLATE]", text)
        # actions are allowed after [[THINK]]; the old ban sentence must be gone.
        self.assertIn("Actions and surroundings go only after [[THINK]]", text)

    def test_sfx_placeholder_only_in_the_single_bad_example(self):
        deep = read(FILES["deep"])
        self.assertEqual(deep.count(SFX_BAD_EXAMPLE), 1, "deep.txt: the one ❌ SFX example")
        for name in (FILES["deep"], FILES["surface"]):
            for ln in read(name).splitlines():
                if "[[SFX:Name]]" in ln:
                    self.assertIn("❌", ln, f"{name}: [[SFX:Name]] outside a ❌ example: {ln.strip}")

    def test_surface_closing_is_short(self):
        lines = non_empty_lines(read(FILES["surface"]))
        idx = next(i for i, ln in enumerate(lines) if "{detected_lang}" in ln)
        self.assertIn("The other person's language is {detected_lang}", lines[idx])
        self.assertLessEqual(len(lines) - idx - 1, 2, "surface.txt: at most a two-line reminder after the language line")

    def test_reflection_closing_line(self):
        text = read(FILES["thinking"])
        last = non_empty_lines(text)[-1]
        self.assertTrue(is_reflection_closing(last), f"thinking.txt last line is not the closing line: {last!r}")
        self.assertEqual(text.count(REFLECTION_CLOSING_START), 1, "the closing line appears once")
        self.assertLess(text.find("{deep_request}"), text.find(REFLECTION_CLOSING_START))

    def test_example_tags_are_real_keys(self):
        """Examples advertise only the 69 real keys (❌ counter-examples and the
        `[register_emotion]` format placeholder excepted)."""
        for name in (FILES["deep"], FILES["surface"]):
            bad = []
            for ln in read(name).splitlines():
                if "❌" in ln:
                    continue
                tags = re.findall(r"\[([a-z]+_[a-z_]+)\]", ln) + re.findall(r"^\s*tone\s*[:：]\s*([a-z_]+)", ln)
                bad += [t for t in tags if t not in emotions.VALID_EMOTIONS and t != "register_emotion"]
            self.assertEqual(bad, [], f"{name}: example tags that are not real TTS keys")

    def test_no_bom(self):
        for name in FILES.values():
            self.assertFalse((PROMPTS / name).read_bytes().startswith(b"\xef\xbb\xbf"), name)


if __name__ == "__main__":
    unittest.main()
