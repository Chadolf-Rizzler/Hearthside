"""The repo hygiene script itself: it is green on this repository, and it still catches what it is for.

Offline: it reads tracked files and temp copies only. `scripts/check_repo_hygiene.py` is what CI runs before a merge,
so a green run that catches nothing would be worse than no run at all: both sides are pinned here.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_repo_hygiene.py"
# Built from pieces on purpose: this file is tracked, so it must not itself look like a leak to the script it tests.
FAKE_KEY = "sk-" + "abcdefghijklmnopqrstuvwxyz012345"
FAKE_TOKEN = "123456789" + ":" + "AAHq7Zm3nR0tXy1bVc2dEf4gH5iJ6kL7mN8o"
FAKE_HOME = "/home/" + "someone/projects/hearthside"


def run(*args):
    return subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT), *args], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)


def test_the_repository_is_clean():
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 finding(s)" in result.stdout


def test_a_secret_a_home_path_and_a_dead_link_are_all_found(tmp_path):
    """A scratch checkout (no git, so the script walks it) with one of each finding."""
    (tmp_path / "config").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "notes.py").write_text(
        f'KEY = "{FAKE_KEY}"\n'
        f'BOT = "{FAKE_TOKEN}"\n'
        f'HOME = "{FAKE_HOME}"\n', "utf-8")
    (tmp_path / "docs" / "index.md").write_text("[gone](../LICENSE.TODO)\n[fine](../notes.py)\n", "utf-8")
    (tmp_path / "config" / "settings.json").write_text("{}", "utf-8")
    result = run(str(tmp_path))
    assert result.returncode == 1
    for expected in ("notes.py:1: a API key", "notes.py:2: a telegram bot token",
                     "notes.py:3: an absolute home path", "docs/index.md: ../LICENSE.TODO does not exist",
                     "config/settings.json: never tracked"):
        assert expected in result.stdout, result.stdout


def test_a_report_left_in_the_repository_root_is_found(tmp_path):
    (tmp_path / "QA_REPORT.md").write_text("# QA\n", "utf-8")
    (tmp_path / "RAPPORT_feat-thing.md").write_text("# Rapport\n", "utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "REPORT.md").write_text("# Fine, it is under docs/\n", "utf-8")
    (tmp_path / "README.md").write_text("# Hearthside\n", "utf-8")
    result = run(str(tmp_path))
    assert result.returncode == 1
    assert "QA_REPORT.md: a report belongs in docs/reports/" in result.stdout
    assert "RAPPORT_feat-thing.md: a report belongs in docs/reports/" in result.stdout
    assert "docs/REPORT.md" not in result.stdout                  # the folder is the right place
    assert "README.md" not in result.stdout


def test_a_placeholder_is_not_a_secret(tmp_path):
    (tmp_path / "sample.py").write_text('TOKEN = "123456789:AAHfake-token-value-for-tests-01"\n'
                                        'KEY = "sk-your-key-here"\n'
                                        'MAIL = "someone@example.com"\n', "utf-8")
    result = run(str(tmp_path))
    assert result.returncode == 0, result.stdout
    assert "0 finding(s)" in result.stdout
