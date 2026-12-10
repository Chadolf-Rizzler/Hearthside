"""Her persona ships once, in brain/persona_default/: the installer copies it into brain/persona/, which is the
personal copy and stays out of git. Offline."""
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import install

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "brain" / "persona_default"
PERSONA = ("deep.txt", "surface.txt", "thinking.txt")


@pytest.mark.parametrize("name", PERSONA)
def test_the_default_persona_ships(name):
    assert (DEFAULTS / name).is_file(), f"brain/persona_default/{name} is missing: the default persona ships from there"


def test_the_default_shared_fragments_ship():
    assert (DEFAULTS / "shared" / "emotion_vocab.txt").is_file()


def test_the_installer_copies_the_defaults_once(tmp_path):
    """Missing files are copied from brain/persona_default/; an edited personal file is never overwritten."""
    shipped = tmp_path / "brain" / "persona_default"
    (shipped / "shared").mkdir(parents=True)
    for name in PERSONA:
        (shipped / name).write_text(f"default {name}", encoding="utf-8")
    (shipped / "shared" / "emotion_vocab.txt").write_text("polite: neutral", encoding="utf-8")
    args = SimpleNamespace(check=False)

    install._ensure_persona(tmp_path, args)
    personal = tmp_path / "brain" / "persona"
    assert (personal / "deep.txt").read_text(encoding="utf-8") == "default deep.txt"
    assert (personal / "shared" / "emotion_vocab.txt").is_file()

    (personal / "deep.txt").write_text("mine", encoding="utf-8")
    install._ensure_persona(tmp_path, args)
    assert (personal / "deep.txt").read_text(encoding="utf-8") == "mine"


def test_check_reports_a_missing_persona(tmp_path):
    (tmp_path / "brain" / "persona_default").mkdir(parents=True)
    with pytest.raises(install.SetupError):
        install._ensure_persona(tmp_path, SimpleNamespace(check=True))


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
def test_the_default_persona_is_not_git_ignored(name):
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    result = subprocess.run(["git", "check-ignore", "-q", f"brain/persona_default/{name}"],
                            cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode != 0, f"brain/persona_default/{name} is git-ignored: it would not ship"


def test_the_personal_persona_is_git_ignored_and_untracked():
    """brain/persona/ holds the copy you edit: it must not be committed (it may hold a personal character)."""
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    ignored = subprocess.run(["git", "check-ignore", "-q", "brain/persona/deep.txt"],
                             cwd=ROOT, capture_output=True, timeout=60)
    assert ignored.returncode == 0, "brain/persona/ is not git-ignored: the personal persona would be committed"
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "brain/persona/deep.txt"],
                             cwd=ROOT, capture_output=True, timeout=60)
    assert tracked.returncode != 0, "brain/persona/deep.txt is tracked: the personal persona must stay out of git"
