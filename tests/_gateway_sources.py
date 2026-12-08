"""The speech gateway's modules (voice/ and web/) as one text, for the tests that lift code out of them by AST:
AST: each name is defined exactly once, and the joined text parses as one module."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEECH_DIRS = (ROOT / "voice", ROOT / "web")


class Sources:
    """Every gateway module joined, with the small Path surface the lifting tests use."""

    def read_text(self, encoding="utf-8") -> str:
        return "\n\n\n".join(p.read_text(encoding=encoding) for p in sorted(p for d in SPEECH_DIRS for p in d.glob("*.py")))

    def exists(self) -> bool:
        return all(d.is_dir() for d in SPEECH_DIRS)


SOURCE = Sources()
