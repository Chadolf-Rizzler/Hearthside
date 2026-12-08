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


@pytest.mark.parametrize("name", PERSONA)
def test_the_shipped_persona_is_not_git_ignored(name):
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    result = subprocess.run(["git", "check-ignore", "-q", f"brain/persona/{name}"],
                            cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode != 0, f"brain/persona/{name} is git-ignored: it would not ship"
