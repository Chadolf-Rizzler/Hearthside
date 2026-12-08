"""The config contract for the "app" section of config/settings.example.json."""
import json
import unittest

from tests._po_support import pending_on # noqa: E402
from tests._shipped import ROOT, shipped_bytes # noqa: E402

EXAMPLE = ROOT / "config" / "settings.example.json"


def shipped_config() -> dict:
    """the "app" section as it ships: the first-run wizard writes the person's name, city and clock into the working copy."""
    raw = shipped_bytes(EXAMPLE.relative_to(ROOT).as_posix())
    return json.loads(raw.decode("utf-8-sig"))["app"]


WANT = {"user_name": "User", "user_language": "en", "persona_name": "Companion",
        "idle_reflection": True, "auto_open_from_reflection": True,
        "silence_remarks": "normal", "city": "", "onboarded": False}


@pending_on("brain")
class BuildFConfigTests(unittest.TestCase):
    def test_contract_keys(self):
        cfg = shipped_config()
        self.assertEqual({k: cfg.get(k) for k in WANT}, WANT)
        self.assertIsInstance(cfg.get("timezone"), str)
        self.assertTrue(cfg["timezone"])           # the wizard may write the person's clock into it

    def test_no_bom_and_valid_json(self):
        raw = EXAMPLE.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        json.loads(raw.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
