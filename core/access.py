"""The access code: only a browser that was given it may use Hearthside. Without it, any program that reaches this
computer's network could read the conversation, the sandbox of a made tool included (its files are hidden from it, not
the network). It is in data/access.key, which that sandbox cannot see. To change it: delete the file and start again."""

import base64
import re
import secrets
from pathlib import Path

from core.atomic import atomic_write

COOKIE = "hearthside_access"
MAX_AGE = 400 * 24 * 3600  # the longest a browser keeps a cookie


def access_code(data_dir: Path) -> str:
    """The code, made on the first call. Short enough to type on a phone: 80 random bits."""
    path = Path(data_dir) / "access.key"
    code = path.read_text(encoding="utf-8", errors="replace").strip() if path.exists() else ""
    if not re.fullmatch(r"[A-Z2-7]{4}(-[A-Z2-7]{4}){3}", code):
        code = "-".join(re.findall("....", base64.b32encode(secrets.token_bytes(10)).decode()))
        atomic_write(path, code + "\n")  # mode 0600
    return code


def same(given: str, code: str) -> bool:
    """As typed: capitals, spaces and dashes do not matter."""
    plain = lambda s: re.sub(r"[\s-]", "", s).upper().encode()  # noqa: E731
    return secrets.compare_digest(plain(given), plain(code))
