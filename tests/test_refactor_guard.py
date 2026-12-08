"""The cleanup's guard: the refactor-debt check must stay green (ruff F401/F811, import cycles, paths
resolving nowhere, old names coming back). One test, so a regression names the metric."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_refactor_debt_guard_is_green():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "refactor_debt.py"), "check"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, (result.stdout + result.stderr).strip()
