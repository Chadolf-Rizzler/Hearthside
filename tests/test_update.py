"""./hearthside.sh update against a temporary git remote: run with `uv run --no-sync python -m unittest discover tests`."""

import io
import json
import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from core.settings import migrate
from setup.update import UpdateError, backup, update

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Update(unittest.TestCase):
    def setUp(self):
        self.env = unittest.mock.patch.dict(os.environ, GIT_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        tmp = Path(tempfile.mkdtemp())
        self.remote, self.home, self.other = tmp / "remote.git", tmp / "home", tmp / "other"
        git(tmp, "init", "--quiet", "--bare", "-b", "main", str(self.remote))
        git(tmp, "clone", "--quiet", str(self.remote), str(self.other))
        (self.other / "app.py").write_text("v1\n")
        (self.other / ".gitignore").write_text("/data/\n/user-content/\n/backups/\n")
        git(self.other, "add", ".")
        git(self.other, "commit", "--quiet", "-m", "v1")
        git(self.other, "push", "--quiet", "origin", "main")
        git(tmp, "clone", "--quiet", str(self.remote), str(self.home))
        self.data, self.content = self.home / "data", self.home / "user-content"
        (self.data / "models").mkdir(parents=True)
        (self.data / "models" / "big.bin").write_text("model")
        (self.data / "settings.json").write_text('{"user_name": "Ada"}')
        (self.content / "voices").mkdir(parents=True)
        (self.content / "voices" / "v.json").write_text("{}")

    def publish(self, text: str = "v2\n") -> str:
        (self.other / "app.py").write_text(text)
        git(self.other, "commit", "--quiet", "-am", text.strip())
        git(self.other, "push", "--quiet", "origin", "main")
        return git(self.other, "rev-parse", "HEAD")

    def run_update(self, steps=lambda *a: None, **kw) -> tuple[int, str]:
        out = io.StringIO()
        code = update(self.home, self.data, self.content, out=lambda s: print(s, file=out), steps=steps, **kw)
        return code, out.getvalue()

    def head(self) -> str:
        return git(self.home, "rev-parse", "HEAD")

    def test_up_to_date(self):
        self.assertEqual(self.run_update(check=True)[0], 0)
        self.assertEqual(self.run_update(yes=True)[0], 0)
        self.assertFalse((self.home / "backups").exists())

    def test_behind(self):
        old, new = self.head(), self.publish()
        code, out = self.run_update(check=True)
        self.assertEqual(code, 2)
        self.assertIn("v2", out)
        self.assertEqual(self.head(), old)  # --check changes nothing
        self.assertEqual(self.run_update(ask=lambda q: False)[0], 1)
        self.assertEqual(self.head(), old)
        code, out = self.run_update(yes=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.head(), new)
        [saved] = (self.home / "backups").iterdir()
        self.assertEqual((saved / "data" / "settings.json").read_text(), '{"user_name": "Ada"}')
        self.assertTrue((saved / "user-content" / "voices" / "v.json").is_file())
        self.assertFalse((saved / "data" / "models").exists())

    def test_local_changes_refused(self):
        old = self.head()
        self.publish()
        (self.home / "app.py").write_text("mine\n")
        code, out = self.run_update(yes=True)
        self.assertEqual(code, 1)
        self.assertIn("app.py", out)
        self.assertIn("git stash", out)
        self.assertEqual(self.head(), old)
        self.assertEqual((self.home / "app.py").read_text(), "mine\n")
        self.assertFalse((self.home / "backups").exists())

    def test_failure_rolls_back(self):
        old = self.head()
        self.publish()

        def broken(project, data_dir, synced, out):
            (data_dir / "settings.json").write_text("half-migrated")
            (data_dir / "new.db").write_text("x")
            raise UpdateError("the migration failed")

        code, out = self.run_update(steps=broken, yes=True)
        self.assertEqual(code, 1)
        self.assertIn("the migration failed", out)
        self.assertIn("back to the previous version", out)
        self.assertEqual(self.head(), old)
        self.assertEqual((self.home / "app.py").read_text(), "v1\n")
        self.assertEqual((self.data / "settings.json").read_text(), '{"user_name": "Ada"}')
        self.assertFalse((self.data / "new.db").exists())
        self.assertTrue((self.data / "models" / "big.bin").is_file())  # never saved, never removed
        self.assertTrue((self.content / "voices" / "v.json").is_file())

    def test_keeps_five_backups(self):
        backups = self.home / "backups"
        for day in range(1, 7):
            (backups / f"2000-01-0{day}_000000").mkdir(parents=True)
        newest = backup({"data": self.data}, backups)
        kept = sorted(p.name for p in backups.iterdir())
        self.assertEqual(len(kept), 5)
        self.assertEqual(kept[-1], newest.name)
        self.assertNotIn("2000-01-02_000000", kept)

    def test_settings_migration(self):
        path = self.data / "settings.json"
        path.write_text(json.dumps({"user_name": "Ada", "style": "old"}))  # style is in REMOVED
        self.assertTrue(migrate(path))
        saved = json.loads(path.read_text())
        self.assertNotIn("style", saved)
        self.assertEqual(saved["user_name"], "Ada")
        self.assertFalse(migrate(path))
        path.write_text(json.dumps({"user_name": 5}))
        with self.assertRaises(ValueError):
            migrate(path)

    def test_refused_settings_keep_their_values_out_of_the_error(self):
        path = self.data / "settings.json"
        for bad in ({"hermes": {"api_key": "sk-private"}}, {"telegram": {"token": ["sk-private"]}}):
            with self.subTest(bad=bad):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError) as e:
                    migrate(path)
                self.assertNotIn("sk-private", str(e.exception))
                self.assertIn(next(iter(bad)), str(e.exception))  # still says which field


if __name__ == "__main__":
    unittest.main()
