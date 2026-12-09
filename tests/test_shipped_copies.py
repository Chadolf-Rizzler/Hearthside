"""Her persona ships once, in brain/persona/: the one source, restored by Setup → Danger zone → "Reset
everything", with no second copy and not kept out of git by .gitignore. Offline."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "brain" / "persona"
PERSONA = ("deep.txt", "surface.txt", "thinking.txt")


@pytest.mark.parametrize("name", PERSONA)
def test_her_persona_ships_in_the_brain_folder(name):
    assert (BRAIN / name).is_file(), f"brain/persona/{name} is missing: her persona ships from there"


def test_there_is_no_second_copy():
    assert not (BRAIN / "defaults").exists(), "brain/persona/defaults/ duplicates brain/persona/"


def test_the_messenger_example_ships_and_the_real_file_does_not():
    """config/messengers.example.json ships (off by default); the real one holds the setup and is never committed."""
    assert (ROOT / "config" / "messengers.example.json").is_file()
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    ignored = subprocess.run(["git", "check-ignore", "-q", "config/messengers.example.json"], cwd=ROOT,
                             capture_output=True, timeout=60)
    assert ignored.returncode != 0, "config/messengers.example.json is git-ignored: it would not ship"
    real = subprocess.run(["git", "check-ignore", "-q", "config/messengers.json"], cwd=ROOT,
                          capture_output=True, timeout=60)
    assert real.returncode == 0, "config/messengers.json is committed: it must stay out of git"


@pytest.mark.parametrize("name", PERSONA)
def test_the_shipped_persona_is_not_git_ignored(name):
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    result = subprocess.run(["git", "check-ignore", "-q", f"brain/persona/{name}"],
                            cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode != 0, f"brain/persona/{name} is git-ignored: it would not ship"
