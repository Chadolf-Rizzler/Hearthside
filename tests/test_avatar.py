"""The avatar's movement (avatar.mjs, run with node): vowels heard in the voice, poses, look, reduced motion."""

import shutil
import subprocess
import unittest
from pathlib import Path


class Avatar(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_movement(self):
        r = subprocess.run(["node", "--test", str(Path(__file__).with_name("avatar.mjs"))], capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
