"""scripts/install_voice.py's --speech-model: it calls faster-whisper's own downloader and says what to do when the
model is not there. Offline, no faster-whisper, nothing downloaded."""
import contextlib
import io
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import install_voice as st  # noqa: E402


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.failure = None

        def download_model(model, local_files_only=False):
            self.calls.append((model, local_files_only))
            if self.failure:
                raise self.failure
            return f"/huggingface/hub/{model}"

        package = types.ModuleType("faster_whisper")
        utils = types.ModuleType("faster_whisper.utils")
        utils.download_model = download_model
        self.saved = {name: sys.modules.get(name) for name in ("faster_whisper", "faster_whisper.utils")}
        sys.modules["faster_whisper"] = package
        sys.modules["faster_whisper.utils"] = utils
        self.addCleanup(self._restore)

    def _restore(self):
        for name, module in self.saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def run_main(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = st.main(["--speech-model", *argv])
        return rc, out.getvalue()

    def test_the_named_model_is_downloaded_into_the_cache(self):
        rc, out = self.run_main("large-v3-turbo")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [("large-v3-turbo", False)])
        self.assertIn("ok  large-v3-turbo", out)

    def test_another_size_or_hub_id_is_passed_through(self):
        rc, out = self.run_main("Systran/faster-whisper-large-v3")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [("Systran/faster-whisper-large-v3", False)])

    def test_verify_checks_the_cache_and_never_downloads(self):
        rc, out = self.run_main("small", "--verify")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [("small", True)])

    def test_a_missing_model_names_the_fix(self):
        self.failure = OSError("offline")
        rc, out = self.run_main("small", "--verify")
        self.assertEqual(rc, 1)
        self.assertIn("small is not in the Hugging Face cache", out)
        self.assertIn("without --verify", out)
        rc, out = self.run_main("small")
        self.assertEqual(rc, 1)
        self.assertIn("small could not be downloaded", out)


if __name__ == "__main__":
    unittest.main()