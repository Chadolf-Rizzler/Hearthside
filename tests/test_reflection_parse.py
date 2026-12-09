"""Reflection output parsing on the archived corpus and its tolerance cases: `parse_thinking_response`
(AST-extracted from brain/prompts.py) returns every guidance channel with real content in the raw text.
The archive predates this branch, so only its rows written in the current marker spelling are used."""
import re
import unittest

from tests._po_support import extract_webui, load_corpus, pending_on, prepare_prompt_namespace, short

CHANNELS = ("HINT", "PLAN", "SPEAK")
KEYS = {"HINT": "hint", "PLAN": "plan", "SPEAK": "speak"}
PLACEHOLDERS = {"", "(none)", "none", "n/a", "-", "—", "……", "..."}
_BRACKETS = str.maketrans({"＜": "<", "〈": "<", "《": "<", "＞": ">", "〉": ">", "》": ">", "／": "/",
                           "［": "[", "］": "]", "【": "[", "】": "]"})
SECTION_RE = r"\[(?:ANALYSIS|GUIDANCE_MODE|GUIDANCE)\]"
CANONICAL_RE = re.compile(r"<\s*(?:HINT|PLAN|SPEAK)\s*>|" + SECTION_RE, re.I)


def raw_tag_content(raw, tag):
    text = (raw or "").translate(_BRACKETS)
    others = "|".join(t for t in CHANNELS if t != tag)
    m = re.search(rf"<\s*{tag}\s*>(.*?)(?:<\s*/\s*{tag}\s*>|<\s*/?\s*(?:{others})\s*>|{SECTION_RE}|\Z)",
                  text, re.S)
    return m.group(1).strip() if m else ""


@pending_on("brain")
class ReflectionParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ns = prepare_prompt_namespace(extract_webui())
        cls.parse = staticmethod(ns["parse_thinking_response"])
        rows = load_corpus("reflection")
        # The archive predates this branch: keep the rows written in the current marker spelling.
        cls.rows = [row for row in rows if CANONICAL_RE.search(row["raw"])]
        if not cls.rows:
            raise unittest.SkipTest("the reflection corpus has no rows in the current (English) marker format")

    def test_corpus_present(self):
        self.assertGreater(len(self.rows), 150)

    def test_corpus_guidance_and_analysis_recovered(self):
        bad = []
        for row in self.rows:
            raw = row["raw"]
            r = self.parse(raw)
            declared = re.search(r"Channel\s*[:：]\s*(.+)", raw.translate(_BRACKETS), re.I)
            for tag in CHANNELS:
                want = raw_tag_content(raw, tag)
                if want.lower() not in PLACEHOLDERS:
                    if not r[KEYS[tag]].strip():
                        bad.append(f"{row['src']}:{row['id']}: <{tag}> content lost | {short(raw, 400)}")
                    elif not declared and KEYS[tag] not in r["channels"]:
                        # no Channel line: channels are inferred from the tags present
                        bad.append(f"{row['src']}:{row['id']}: channel {tag} not inferred | {short(raw, 400)}")
            if declared:
                # a declared Channel line stays authoritative (Hearthside behaviour)
                self.assertEqual(r["channels"],
                                 [KEYS[t] for t in CHANNELS if t in declared.group(1).upper()], row["id"])
            tail = raw.translate(_BRACKETS)
            idx = tail.upper().rfind("[ANALYSIS]")
            if idx != -1 and tail[idx + len("[ANALYSIS]"):].strip():
                if not r["analysis"].strip():
                    bad.append(f"{row['src']}:{row['id']}: [ANALYSIS] lost | {short(raw, 400)}")
                elif re.search(r"<\s*/?\s*(?:HINT|PLAN|SPEAK)\s*>", r["analysis"], re.I):
                    bad.append(f"{row['src']}:{row['id']}: guidance tag inside the analysis | {short(raw, 400)}")
            self.assertTrue(set(r["channels"]) <= {KEYS[t] for t in CHANNELS}, r["channels"])
        self.assertEqual(bad, [], f"{len(bad)} problems in {len(self.rows)} outputs:\n" + "\n".join(bad[:5]))

    def test_tolerance_cases(self):
        # missing Channel line: inferred from the tags present
        r = self.parse("[GUIDANCE_MODE]\n\n[GUIDANCE]\n<PLAN>Ask where he lives first.</PLAN>\n\n[ANALYSIS]\nHis story does not add up.")
        self.assertEqual(r["channels"], ["plan"])
        self.assertEqual(r["plan"], "Ask where he lives first.")
        self.assertEqual(r["analysis"], "His story does not add up.")
        # unclosed tag: taken up to the next tag / section or the end
        r = self.parse("[GUIDANCE_MODE] Channel: HINT\n[GUIDANCE]\n<HINT>Keep it light, tease him a little.\n\n[ANALYSIS]\nThe mood is good.")
        self.assertEqual(r["hint"], "Keep it light, tease him a little.")
        self.assertEqual(r["analysis"], "The mood is good.")
        r = self.parse("[GUIDANCE_MODE] Channel: SPEAK\n<SPEAK>Ask whether he wants to go to the river this weekend")
        self.assertEqual(r["speak"], "Ask whether he wants to go to the river this weekend")
        self.assertIn("speak", r["channels"])
        # [ANALYSIS] before the guidance: the last occurrence wins, guidance still parsed
        r = self.parse("First a note: I will write [ANALYSIS].\n[ANALYSIS]\nAn earlier note.\n"
                       "[GUIDANCE_MODE] Channel: HINT\n<HINT>Do not push it.</HINT>\n[ANALYSIS]\nFinal analysis.")
        self.assertEqual(r["analysis"], "Final analysis.")
        self.assertEqual(r["hint"], "Do not push it.")
        # fullwidth brackets
        r = self.parse("［GUIDANCE_MODE］ Channel：PLAN\n＜PLAN＞Mention the café next time.＜／PLAN＞\n"
                       "【ANALYSIS】\nThe plan holds.")
        self.assertEqual(r["plan"], "Mention the café next time.")
        self.assertEqual(r["channels"], ["plan"])
        self.assertEqual(r["analysis"], "The plan holds.")


if __name__ == "__main__":
    unittest.main()
