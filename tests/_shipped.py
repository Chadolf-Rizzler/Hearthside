"""What this checkout ships: a tracked file as git's index holds it, else the working tree's copy (no .git).
The wizard and Setup → Brain write into config/settings.json, so the guard tests read the shipped copy."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def shipped_bytes(rel: str) -> bytes:
    """The committed (staged) bytes of ROOT/rel, else the file in the working tree."""
    try:
        p = subprocess.run(["git", "-c", "core.quotepath=off", "show", f":./{rel}"], cwd=ROOT, capture_output=True,
                           timeout=60)
    except (OSError, subprocess.SubprocessError):
        p = None
    if p is not None and p.returncode == 0:
        return p.stdout
    return (ROOT / rel).read_bytes()
