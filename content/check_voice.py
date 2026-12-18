"""Voice pack check: `uv run --no-sync python -m content.check_voice [content_dir]`.

For each voice in user-content/voices/: schema errors, missing or unreadable recordings, lengths and
sample rates, unknown emotions, and which emotions fall back to the main reference clip.
Exits 1 if any voice has an error or a warning."""

import os
import sys
from pathlib import Path

from content.loader import DEFAULTS_DIR, check_assets, check_voices, load_dir


def check(root: Path) -> tuple[list[str], bool]:
    voices, issues = load_dir(root, "voices")
    emotions = load_dir(root, "emotions")[0].get("default") or load_dir(DEFAULTS_DIR, "emotions")[0]["default"]
    issues += check_assets(root, {"voices": voices}) + check_voices(root, voices, emotions)
    lines = [f"{i.level}: {i.file}: {i.field}: {i.message}" for i in issues]
    for voice_id, voice in voices.items():
        if not voice.reference and not voice.per_emotion:
            lines.append(f"{voice_id}: no recordings, the companion only writes")
            continue
        fallback = [e.id for e in emotions.emotions if e.id not in voice.per_emotion]
        lines.append(f"{voice_id}: own clip for {', '.join(voice.per_emotion) or 'no emotion'}")
        if fallback and voice.reference:
            lines.append(f"  uses the main reference: {', '.join(fallback)}")
    return lines, not issues


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("HEARTHSIDE_CONTENT", "user-content"))
    lines, ok = check(root)
    print("\n".join(lines) or f"no voice files in {root / 'voices'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
