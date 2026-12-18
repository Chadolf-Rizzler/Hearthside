"""Translation completeness: `uv run --no-sync python -m content.check_languages [content_dir]`.

Compares every language file with the reference language (the folder's own, else the built-in one)
and lists missing and extra keys (extra keys are usually typos). Exits 1 if a language is
incomplete or invalid."""

import os
import sys
from pathlib import Path

from content.loader import DEFAULTS_DIR, REFERENCE_LANGUAGE, language_gaps, load_dir


def check(root: Path) -> tuple[list[str], bool]:
    languages, issues = load_dir(root, "languages")
    reference = languages.get(REFERENCE_LANGUAGE) or load_dir(DEFAULTS_DIR, "languages")[0][REFERENCE_LANGUAGE]
    lines = [f"{i.file}: {i.field}: {i.message}" for i in issues]
    ok = not issues
    for lang_id, lang in languages.items():
        gaps = {k: v for k, v in language_gaps(lang, reference).items() if v}
        ok &= not any(k.startswith("missing") for k in gaps)
        lines.append(f"{lang_id}: {'complete' if not gaps else ''}")
        lines += [f"  {kind}: {', '.join(keys)}" for kind, keys in gaps.items()]
    return lines, ok


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("HEARTHSIDE_CONTENT", "user-content"))
    lines, ok = check(root)
    print("\n".join(lines) or f"no language files in {root / 'languages'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
