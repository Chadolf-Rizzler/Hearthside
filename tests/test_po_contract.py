"""Contract module tests (shared by brain and speech layer)."""
import unittest
from contract import emotions, parsing, templates


class EmotionTests(unittest.TestCase):
    def test_69_real_keys(self):
        self.assertEqual(len(emotions.VALID_EMOTIONS), 69)
        self.assertIn("whisper_sleepy", emotions.VALID_EMOTIONS)

    def test_resolution(self):
        cases = {
            "casual_happy": "casual_happy", "[casual_happy]": "casual_happy",
            "casual-happy": "casual_happy", "Casual Happy": "casual_happy",
            "casual_shy 0.4": "casual_shy", "casual_very_shy": "casual_shy",
            "whisper_playful": "whisper_smile", "serious_caring": "serious_protective",
            "casual_curious": "casual_smile", "happy": "casual_happy", "excited": "casual_very_happy",
            "totally_made_up": "casual_neutral", "": "casual_neutral", None: "casual_neutral",
            "casual_embarassed": "casual_embarrassed", "intimate_angry": "intimate_mumbling",
            "casual_shy,firm": "casual_shy", "formal_happy": "polite_happy", "whisper": "whisper_neutral",
        }
        for tag, want in cases.items():
            self.assertEqual(emotions.resolve_emotion(tag), want, tag)

    def test_every_register_suffix_combination_stays_in_register(self):
        suffixes = {e for es in emotions.EMOTION_SETS.values() for e in es}
        for r in emotions.REGISTERS:
            for e in suffixes:
                res = emotions.resolve_emotion(f"{r}_{e}")
                self.assertIn(res, emotions.VALID_EMOTIONS)
                self.assertTrue(res.startswith(r + "_"), (r, e, res))
        for r, m in emotions.REGISTER_FALLBACK.items():
            for src, dst in m.items():
                self.assertIn(dst, emotions.EMOTION_SETS[r], (r, src, dst))

    def test_vocab_lines_roundtrip(self):
        text = "\n".join(emotions.emotion_vocab_lines())
        found = {m.group(1): set(m.group(2).split()) for m in templates._VOCAB_LINE_RE.finditer(text)}
        for r in emotions.REGISTERS:
            self.assertEqual(found[r], set(emotions.EMOTION_SETS[r]))


class SfxTests(unittest.TestCase):
    def test_canonical(self):
        self.assertEqual(emotions.canonical_sfx("laugh"), "Laugh")
        self.assertEqual(emotions.canonical_sfx("Can_t_help_laughing"), "Can_t_help_laughing")
        self.assertEqual(emotions.canonical_sfx("throat clear"), "Throat_clear")
        self.assertIsNone(emotions.canonical_sfx("声效名"))
        self.assertIsNone(emotions.canonical_sfx("register_emotion"))
        self.assertIsNone(emotions.canonical_sfx("explosion"))

    def test_strip(self):
        self.assertEqual(emotions.strip_sfx("哈哈[[SFX:Laugh]]不行了[[SFX:Name]]").strip(), "哈哈 不行了")
        self.assertEqual(emotions.strip_sfx("想一下[[THINK_MORE]]"), "想一下[[THINK_MORE]]")
        self.assertEqual(emotions.strip_controls("想一下[[THINK_MORE]]"), "想一下")


class DeepExtractTests(unittest.TestCase):
    def test_tagged_segments_and_thought(self):
        raw = ('[casual_happy]"哈哈，太好笑了。[[SFX:Laugh]]不行我缓缓。"[casual_shy]"才、才没有。"\n'
               '[[THINK]] 他又在逗我。我转了转杯子。[[THINK_MORE]]')
        r = parsing.extract_deep(raw)
        self.assertEqual([s["tone"] for s in r["segments"]], ["casual_happy", "casual_shy"])
        self.assertEqual(r["segments"][0]["text"], "哈哈，太好笑了。[[SFX:Laugh]]不行我缓缓。")
        self.assertEqual(r["speech"], "哈哈，太好笑了。 不行我缓缓。 才、才没有。")
        self.assertEqual(r["thought"], "他又在逗我。我转了转杯子。")
        self.assertTrue(r["needs_help"])

    def test_untagged_quote_before_think_is_speech_after_think_is_thought(self):
        raw = ('[[SAY]] "Sure, I can hear you."\n'
               '[[THINK]] "Unlike some loner I know." 他又提到别人了。')
        r = parsing.extract_deep(raw)
        self.assertEqual(len(r["segments"]), 1)
        self.assertEqual(r["segments"][0]["text"], "Sure, I can hear you.")
        self.assertEqual(r["segments"][0]["tone"], "casual_neutral")
        self.assertIn("Unlike some loner I know", r["thought"])

    def test_untagged_quote_inherits_last_tag(self):
        raw = '[intimate_shy]"嗯。"\n"其实我也想去。"\n[[THINK]] 说出来了。'
        r = parsing.extract_deep(raw)
        self.assertEqual([s["tone"] for s in r["segments"]], ["intimate_shy", "intimate_shy"])

    def test_loose_tag_without_quotes(self):
        raw = "[casual happy] Hi there, long time no see.\n[[THINK]] 他来了。"
        r = parsing.extract_deep(raw)
        self.assertEqual(r["segments"], [{"text": "Hi there, long time no see.", "tone": "casual_happy"}])

    def test_sanitiser(self):
        raw = '[casual_playful]"*笑了一下* Sure.\\nWhy not? [casual_shy]"'
        r = parsing.extract_deep(raw)
        self.assertEqual(r["segments"][0]["text"], "Sure. Why not?")

    def test_emphasis_kept_action_dropped(self):
        self.assertEqual(parsing.sanitize_speech("Paper Moon. *The Glass Orchard*. Fine."), "Paper Moon. The Glass Orchard. Fine.")
        self.assertEqual(parsing.sanitize_speech("*叹了口气* 好吧。"), "好吧。")

    def test_blurt_dedupe(self):
        raw = '[casual_neutral]"Booking every minute, huh… That sounds exhausting."\n[[THINK]] 嗯。'
        r = parsing.extract_deep(raw, blurt="Booking every minute, huh…")
        self.assertEqual(r["segments"][0]["text"], "That sounds exhausting.")
        r2 = parsing.extract_deep('[casual_neutral]"Booking every minute, huh…"\n[[THINK]] 嗯。', blurt="Booking every minute, huh…")
        self.assertEqual(r2["segments"], [])
        self.assertEqual(parsing.dedupe_blurt("Hello there.", "hi"), "Hello there.")

    def test_japanese_quotes_and_thought(self):
        raw = '[[SAY]]「うん、聞こえてる。」\n[[THINK]] 先想清楚。'
        r = parsing.extract_deep(raw)
        self.assertEqual(r["segments"][0]["text"], "うん、聞こえてる。")
        self.assertEqual(r["thought"], "先想清楚。")

    def test_corner_brackets_inside_ascii_quote_stay_inside(self):
        raw = '[casual_smile]"まず『わからない部分がある』って言うこと。『あなたは間違ってる』じゃなくて。"\n[[THINK]] 好。'
        r = parsing.extract_deep(raw)
        self.assertEqual(len(r["segments"]), 1)
        self.assertIn("あなたは間違ってるじゃなくて", r["segments"][0]["text"])

    def test_nested_tag_closes_previous_segment(self):
        raw = '[casual_curious]"Space exhibit and old maps? Interesting mix.\\n[casual_playful]"You two really are cousins, huh?"\n[[THINK]] 嗯。'
        r = parsing.extract_deep(raw)
        self.assertEqual([s["text"] for s in r["segments"]], ["Space exhibit and old maps? Interesting mix.", "You two really are cousins, huh?"])

    def test_quotation_inside_narration_is_not_speech(self):
        raw = '[casual_tired]"...Sometimes I just want to stop."\n[[THINK]]\n他说这句话的时候，眼神有点散。\n"每个人都在期待你把事情做好"——这句话对我而言太熟悉了。'
        r = parsing.extract_deep(raw)
        self.assertEqual(len(r["segments"]), 1)
        self.assertIn("每个人都在期待", r["thought"])

    def test_parenthetical_after_tag_is_thought(self):
        raw = '[casual_playful]"I mean… it\'s a pothos."[casual_thinking]（既然他认真想过，我可以给点建议。）'
        r = parsing.extract_deep(raw)
        self.assertEqual(len(r["segments"]), 1)

    def test_multiline_tagged_quote(self):
        raw = '[casual_neutral]"So... same museum.\nAnyway, where exactly?"\n[[THINK]] 好。'
        r = parsing.extract_deep(raw)
        self.assertEqual(r["segments"][0]["text"], "So... same museum. Anyway, where exactly?")

    def test_empty(self):
        r = parsing.extract_deep("")
        self.assertEqual(r, {"segments": [], "speech": "", "thought": "", "needs_help": False})


class SurfaceTests(unittest.TestCase):
    def test_full(self):
        raw = "status: ok\ntone: casual_neutral\nmode: say+think\nreply: My plan, huh…\nrecall: 计划"
        s = parsing.parse_surface(raw)
        self.assertEqual(s["mode"], "say+think")
        self.assertEqual(s["reply"], "My plan, huh…")
        self.assertEqual(s["tone"], "casual_neutral")
        self.assertEqual(s["status"], "ok")
        self.assertTrue(s["speak_filler"])

    def test_think_with_filler_and_say_without_reply(self):
        s = parsing.parse_surface("status: ok\ntone: casual_neutral\nmode: think\nreply: 我想想……")
        self.assertEqual(s["mode"], "think")
        self.assertTrue(s["speak_filler"])
        s2 = parsing.parse_surface("status: ok\ntone: casual_neutral\nmode: say\nreply:")
        self.assertEqual(s2["mode"], "think")
        self.assertFalse(s2["speak_filler"])
        s3 = parsing.parse_surface("status: not-for-me\ntone: casual_neutral\nmode: say\nreply:")
        self.assertEqual(s3["mode"], "say")      # silence, no deep call
        s4 = parsing.parse_surface("status: unfinished\ntone: casual_neutral\nmode: say\nreply:")
        self.assertEqual(s4["mode"], "say")

    def test_missing_fields(self):
        s = parsing.parse_surface("Yeah, I can hear you.")
        self.assertEqual(s["reply"], "Yeah, I can hear you.")
        self.assertEqual(s["mode"], "say")
        s2 = parsing.parse_surface("status: not for me\ntone: casual_frustrated 0.5\nmode: Say + Think\nreply: は？\nfoo")
        self.assertEqual(s2["status"], "not-for-me")
        self.assertEqual(s2["tone"], "casual_frustrated")
        self.assertEqual(s2["mode"], "say+think")
        self.assertEqual(s2["reply"], "は？")

    def test_reply_is_one_line(self):
        s = parsing.parse_surface("status: ok\ntone: casual_neutral\nmode: say\nreply: Yeah.\nAnd more text")
        self.assertEqual(s["reply"], "Yeah.")


class LanguageTests(unittest.TestCase):
    def test_reply_lang_is_the_configured_setting(self):
        self.assertEqual(emotions.reply_lang("en"), ("en", "setting"))
        self.assertEqual(emotions.reply_lang("ja"), ("ja", "setting"))
        self.assertEqual(emotions.reply_lang(None), ("en", "setting"))
        self.assertEqual(emotions.reply_lang("klingon"), ("en", "setting"))

    def test_language_line(self):
        line = emotions.language_line("en")
        self.assertIn("He speaks English", line)
        self.assertIn("The only exception", line)
        self.assertIn("go straight back to Japanese", emotions.language_line("ja"))
        self.assertIn("He speaks English", emotions.language_line(None))


class TemplateCheckTests(unittest.TestCase):
    # cache_p1p2 update (2026-10): the deep dynamic order is history BEFORE memories.
    TAIL = ("{current_time}\n{conversation_history}\n{memories_block}\n"
            "{pending_mind}\n{blurt_block}\n{say_marker}\n{deep_instruction}\n{language_line}\n")

    def _deep(self):
        vocab = "\n".join(emotions.emotion_vocab_lines())
        sfx = " ".join(emotions.SFX_NAMES)
        return f"rules {templates.TSUNDERE_EXAMPLE}\n{vocab}\n{sfx}\n" + self.TAIL

    def test_good_deep(self):
        self.assertEqual(templates.check_template("deep", self._deep()), [])

    def test_bad_deep(self):
        text = self._deep().replace("{language_line}\n", "").replace("{conversation_history}\n{memories_block}", "{memories_block}\n{conversation_history}")
        text += "[TEMPLATE]x {unknown_thing}"
        problems = templates.check_template("deep", text)
        self.assertTrue(any("missing placeholder {language_line}" in p for p in problems))
        self.assertTrue(any("must come before" in p for p in problems))
        self.assertTrue(any("unknown placeholder" in p for p in problems))
        self.assertTrue(any("[TEMPLATE]" in p for p in problems))

    def test_vocab_mismatch_detected(self):
        text = self._deep().replace("whisper: ", "whisper: curious ")
        problems = templates.check_template("deep", text)
        self.assertTrue(any("whisper" in p and "extra=['curious']" in p for p in problems))

    def test_split_and_leftovers(self):
        static, dynamic = templates.split_static("A {persona_name} B {current_time} C {memories_block}")
        self.assertEqual(static, "A {persona_name} B ")
        self.assertTrue(dynamic.startswith("{current_time}"))
        self.assertEqual(templates.leftover_placeholders("x {memories_block} {not_ours} {\"json\": 1}"), ["memories_block"])

    def test_shared_fragments_expand_under_their_indentation(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            shared = Path(folder) / templates.FRAGMENT_SUBDIR
            shared.mkdir()
            (shared / "block.txt").write_text("one\ntwo\n", encoding="utf-8")
            self.assertEqual(templates.expand_fragments("   {shared_block}\n", folder), "   one\n   two\n")
            self.assertEqual(templates.expand_fragments("a {shared_block} b", folder), "a one\ntwo b")
            with self.assertRaises(FileNotFoundError):
                templates.expand_fragments("{shared_missing}", folder)


class PerceivedTimeTests(unittest.TestCase):
    NOW = "2026-09-27 15:00:00"

    def test_buckets(self):
        cases = {
            "2026-09-27 14:50:00": "几分钟前", "2026-09-27 14:30:00": "半小时前", "2026-09-27 14:00:00": "一小时前",
            "2026-09-27 13:00:00": "两小时前的中午", "2026-09-27 12:00:00": "三小时前的中午", "2026-09-27 09:30:00": "几小时前的上午",
            "2026-09-27 03:00:00": "半天前的深夜", "2026-09-26 14:00:00": "一天前的下午", "2026-09-25 20:00:00": "两天前的晚上",
            "2026-09-24 18:00:00": "三天前的傍晚", "2026-09-22 07:00:00": "几天前的清晨", "2026-09-19 10:00:00": "一周前的上午",
            "2026-09-13 10:00:00": "两周前的上午", "2026-09-06 10:00:00": "三周前的上午", "2026-09-03 10:00:00": "几周前的上午",
            "2026-08-20 10:00:00": "一个月前的上午", "2026-07-30 10:00:00": "两个月前的上午", "2026-06-27 10:44:37": "三个月前的上午",
            "2026-05-20 10:00:00": "几个月前的上午", "2026-02-01 10:00:00": "半年前的上午", "2025-11-01 10:00:00": "一年前的上午",
            "2024-01-01 10:00:00": "一年多前的上午",
        }
        for when, want in cases.items():
            self.assertEqual(templates.when_phrase(when, self.NOW, lang="zh"), want, when)

    def test_english_and_edge_cases(self):
        self.assertEqual(templates.when_phrase("2026-06-27 10:44:37", self.NOW, lang="en"), "three months ago in the morning")
        self.assertEqual(templates.when_phrase("2026-09-27 14:50:00", self.NOW, lang="en"), "a few minutes ago")
        self.assertEqual(templates.when_phrase("2026-06-27", self.NOW, date_only=True, lang="zh"), "三个月前")
        self.assertEqual(templates.when_phrase("", self.NOW, lang="zh"), "之前")
        self.assertEqual(templates.when_phrase("garbage", self.NOW, lang="zh"), "之前")
        self.assertEqual(templates.when_phrase("2026-09-27 15:30:00", self.NOW, lang="zh"), "刚刚")
        self.assertEqual(templates.time_of_day(templates.parse_when("2026-09-27 23:30:00"), "zh"), "深夜")
        self.assertEqual(templates.perceived_ago("2026-09-27T14:50:00", self.NOW, "zh"), "几分钟前")

    def test_speaker_names(self):
        self.assertEqual(templates.speaker_name("user", "Alex"), "Alex")
        self.assertEqual(templates.speaker_name("assistant", "Alex"), "I")
        self.assertEqual(templates.speaker_name("assistant", "Alex", lang="zh"), "我")


if __name__ == "__main__":
    unittest.main()
