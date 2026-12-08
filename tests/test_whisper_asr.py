"""voice/asr.py's faster-whisper glue without torch, FastAPI, a GPU or the model: the device split, greedy
decoding with no internal VAD, language auto-detection, and the (clean_text, raw_text) contract."""
import ast
import unittest
from typing import Optional, Tuple

import numpy as np

from tests._gateway_sources import SOURCE

SRC = SOURCE.read_text(encoding="utf-8")
_TREE = ast.parse(SRC)
_CHUNKS = [ast.get_source_segment(SRC, node) for node in _TREE.body
           if isinstance(node, ast.FunctionDef) and node.name in {"_whisper_device", "_transcribe", "_asr_sync"}]


class Segment:
    def __init__(self, text):
        self.text = text


class FakeModel:
    def __init__(self, segments):
        self.segments = segments
        self.calls = []

    def transcribe(self, audio, **kwargs):
        self.calls.append({"audio": audio, **kwargs})
        return iter([Segment(text) for text in self.segments]), {"language": "ja"}


def namespace(model, language=None):
    ns = dict(np=np, Optional=Optional, Tuple=Tuple, m=model, ASR_LANGUAGE=language)
    exec(compile("\n\n".join(_CHUNKS), "api_asr", "exec"), ns)
    return ns


class AsrTests(unittest.TestCase):
    def test_the_device_and_its_index_are_split(self):
        ns = namespace(FakeModel([]))
        self.assertEqual(ns["_whisper_device"]("cuda:1"), ("cuda", 1))
        self.assertEqual(ns["_whisper_device"]("cuda:0"), ("cuda", 0))
        self.assertEqual(ns["_whisper_device"]("cuda"), ("cuda", 0))
        self.assertEqual(ns["_whisper_device"]("cpu"), ("cpu", 0))
        self.assertEqual(ns["_whisper_device"](""), ("cpu", 0))

    def test_partials_are_greedy_without_internal_vad_and_detect_the_language(self):
        model = FakeModel([" こんにちは。", " 元気ですか。"])
        ns = namespace(model)
        text, raw = ns["_asr_sync"](np.zeros(16000, dtype=np.float32))
        self.assertEqual(text, "こんにちは。 元気ですか。")
        self.assertEqual(raw, text)                        # no tags: clean and raw are the same string
        call = model.calls[0]
        self.assertIsNone(call["language"])                # auto-detect (Japanese, Chinese, English, French, ...)
        self.assertEqual(call["beam_size"], 1)
        self.assertIs(call["vad_filter"], False)           # Silero VAD upstream already cut the utterance
        self.assertIs(call["condition_on_previous_text"], False)
        self.assertIs(call["without_timestamps"], True)
        self.assertEqual(call["audio"].dtype, np.float32)

    def test_a_configured_language_is_passed_through(self):
        model = FakeModel([" bonjour"])
        ns = namespace(model, language="fr")
        self.assertEqual(ns["_asr_sync"](np.zeros(1600, dtype=np.float32)), ("bonjour", "bonjour"))
        self.assertEqual(model.calls[0]["language"], "fr")

    def test_empty_audio_never_reaches_the_model(self):
        model = FakeModel([])
        ns = namespace(model)
        self.assertEqual(ns["_asr_sync"](np.array([], dtype=np.float32)), ("", ""))
        self.assertEqual(model.calls, [])

    def test_a_silent_clip_gives_empty_text(self):
        ns = namespace(FakeModel(["  ", ""]))
        self.assertEqual(ns["_asr_sync"](np.zeros(1600, dtype=np.float32)), ("", ""))


if __name__ == "__main__":
    unittest.main()
