"""What her voice reads (voice/adapter.py): no letter-by-letter capitals, no "dot dot dot", dashes as pauses."""
import unittest
from pathlib import Path

from voice import adapter as tts_text
from voice.adapter import voice_text

ROOT = Path(__file__).resolve().parents[1]



class CapitalsTests(unittest.TestCase):
    def test_shouting_is_lower_cased(self):
        self.assertEqual(voice_text("I told YOU not to do THAT!"), "I told you not to do that!")
        self.assertEqual(voice_text("ARE YOU SURE???"), "are you sure???")
        self.assertEqual(voice_text("DON'T you DARE"), "don't you dare")
        self.assertEqual(voice_text("I said YOU’RE late"), "I said you’re late")

    def test_acronyms_stay(self):
        line = "Your GPU is an NVIDIA RTX card with 8 GB of VRAM; the TTS and the LLM use the API URL, OK?"
        self.assertEqual(voice_text(line), line)
        for word in ("TTS", "GPU", "AI", "OK", "PC", "USB", "API", "LLM", "VRAM", "NVIDIA", "RTX", "HDMI", "URL", "ID"):
            self.assertIn(word, tts_text.ACRONYMS)
            self.assertEqual(voice_text(f"the {word} works"), f"the {word} works")

    def test_short_words_and_words_with_digits_stay(self):
        self.assertEqual(voice_text("I'M fine, NO worries"), "I'M fine, NO worries")
        self.assertEqual(voice_text("GPT4 and CODE27 and RTX5090"), "GPT4 and CODE27 and RTX5090")
        self.assertEqual(voice_text("USB-C"), "USB-C")

    def test_capitals_next_to_japanese_text(self):
        self.assertEqual(voice_text("私はWINDOWSとGPUを使う"), "私はwindowsとGPUを使う")

    def test_keep_list_stays_capitalized(self):
        self.assertEqual(voice_text("NASA and FBI"), "nasa and fbi")
        self.assertEqual(voice_text("NASA and FBI", keep=["nasa", "FBI"]), "NASA and FBI")


class PunctuationTests(unittest.TestCase):
    def test_dashes_become_commas(self):
        self.assertEqual(voice_text("Wait—what?"), "Wait, what?")
        self.assertEqual(voice_text("wait — STOP – now"), "wait, stop, now")
        self.assertEqual(voice_text("—hi there"), "hi there")
        self.assertEqual(voice_text("I mean—"), "I mean")

    def test_number_ranges_keep_their_dash(self):
        self.assertEqual(voice_text("5–10 minutes"), "5–10 minutes")

    def test_ellipses_become_full_stops(self):
        self.assertEqual(voice_text("Hmm... I see"), "Hmm. I see")
        self.assertEqual(voice_text("Well…"), "Well.")
        self.assertEqual(voice_text("Really?..."), "Really?")
        self.assertEqual(voice_text("…and then"), "and then")
        self.assertNotIn("...", voice_text("so.... yes"))

    def test_japanese_gets_full_width_marks(self):
        self.assertEqual(voice_text("私……知らない"), "私。知らない")
        self.assertEqual(voice_text("私——平気"), "私，平気")
        self.assertEqual(voice_text("私は…大丈夫"), "私は。大丈夫")

    def test_plain_text_is_untouched(self):
        for line in ("Hello there, how are you?", "今日はいい天気ですね。", "", "A B C"):
            self.assertEqual(voice_text(line), line)


if __name__ == "__main__":
    unittest.main()
