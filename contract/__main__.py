"""`python -m contract`: report the contract, check a template folder."""


from __future__ import annotations

import json
import sys
from pathlib import Path

from contract import CONTRACT_VERSION
from contract.emotions import SFX_NAMES, VALID_EMOTIONS, emotion_vocab_lines
from contract.templates import check_template_dir


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):   # a stdout that cannot be reconfigured
        pass
    if len(argv) >= 3 and argv[1] == "--check-templates":
        result = check_template_dir(Path(argv[2]))
        bad = 0
        for name, problems in result.items():
            print(f"{name}: {'OK' if not problems else ''}")
            for p in problems:
                bad += 1
                print(f"  - {p}")
        return 1 if bad else 0
    if len(argv) >= 2 and argv[1] == "--vocab":
        print("\n".join(emotion_vocab_lines()))
        return 0
    print(json.dumps({"version": CONTRACT_VERSION, "emotions": len(VALID_EMOTIONS), "sfx": SFX_NAMES}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
