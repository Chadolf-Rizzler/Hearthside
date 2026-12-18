"""Crash-safe file writes: a reader sees either the old file or the new one, never a partial one."""

import contextlib
import logging
import os
import tempfile
import time
from pathlib import Path

log = logging.getLogger(__name__)
# Windows refuses to replace a file another program holds open (an antivirus, the indexer): it lets go soon.
RETRIES = 5 if os.name == "nt" else 0


def atomic_write(path: str | os.PathLike, data: str | bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Same directory as the target: os.replace is only atomic within one filesystem.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(RETRIES + 1):
            try:
                os.replace(tmp, path)  # the temporary file stays in place between attempts
                break
            except PermissionError:
                if attempt == RETRIES:
                    raise
                time.sleep(0.05 * 2 ** attempt)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    if os.name != "nt":  # persist the rename itself; directories can't be opened on Windows
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def quarantine(path: str | os.PathLike) -> None:
    """Moves a corrupt data file aside (kept for inspection, never used again)."""
    path = Path(path)
    target = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
    try:
        os.replace(path, target)
        log.error("%s is corrupt or unreadable, moved to %s", path, target.name)
    except OSError as e:
        log.error("%s is corrupt or unreadable and cannot be moved aside: %s", path, e.strerror)


def load_json(path: str | os.PathLike, adapter, default):
    """Validated contents of a data file; `default` if it is missing, quarantined if it is corrupt."""
    path = Path(path)
    try:
        return adapter.validate_json(path.read_bytes())
    except FileNotFoundError:
        return default
    except (ValueError, OSError):  # pydantic's ValidationError is a ValueError
        quarantine(path)
        return default
