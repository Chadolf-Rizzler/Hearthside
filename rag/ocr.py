"""OCR for scanned PDFs: the system's poppler (`pdftoppm`) renders the pages, tesseract reads them.

Both are external programs, not Python packages, so the base install stays as it is: nothing here runs unless a
PDF page has no usable text layer, and a missing program is a one-line error on that document (the scan keeps
going for the rest of the inbox), never a crash.

Each page is rendered at `DPI` and recognised on its own, so a mixed PDF (a typed cover, a scanned appendix)
keeps the text layer it already has and only pays OCR for the pages that need it.
"""


from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

DPI = 200
RENDER_TIMEOUT_S = 180
PAGE_TIMEOUT_S = 90
MAX_PAGES = 200          # a 2000-page scan would take hours inside a sync: reported, not attempted

_LABELS = {"render": "poppler (pdftoppm)", "engine": "tesseract"}
_PAGE_FILE = re.compile(r"-(\d+)\.png$")


class OcrError(RuntimeError):
    """OCR cannot run (the message says which program is missing, or what Tesseract choked on)."""


def binaries() -> dict:
    """{"render": path|None, "engine": path|None}: where the two programs are, if this machine has them."""
    return {"render": shutil.which("pdftoppm"), "engine": shutil.which("tesseract")}


def missing() -> list:
    """The labels of the programs OCR needs that are not on PATH (empty when it can run)."""
    found = binaries()
    return [_LABELS[name] for name, path in found.items() if not path]


def available() -> bool:
    return not missing()


def _run(command, timeout):
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)


def _render(data: bytes, directory: Path, render: str, limit: int) -> list:
    """The first `limit` pages as PNG files, in page order (poppler names them prefix-1.png, prefix-2.png…)."""
    source = directory / "document.pdf"
    source.write_bytes(data)
    prefix = directory / "page"
    result = _run([render, "-r", str(DPI), "-png", "-f", "1", "-l", str(limit), str(source), str(prefix)],
                  RENDER_TIMEOUT_S)
    files = []
    for path in directory.glob("page-*.png"):
        found = _PAGE_FILE.search(path.name)
        if found:
            files.append((int(found.group(1)), path))
    files.sort()
    if not files and result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OcrError(f"poppler could not render this PDF ({detail[-1] if detail else 'no page written'})")
    return [path for _number, path in files[:limit]]


def _read(image: Path, engine: str, languages: str) -> str:
    """One page as text, straight from Tesseract's stdout."""
    command = [engine, str(image), "stdout"]
    if languages:
        command.extend(["-l", languages])
    result = _run(command, PAGE_TIMEOUT_S)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OcrError(f"tesseract could not read a page ({detail[-1] if detail else 'exit ' + str(result.returncode)})")
    return result.stdout.decode("utf-8", "replace").replace("\x0c", "\n").strip()


def pdf_pages_text(data: bytes, languages: str = "", limit: int = MAX_PAGES) -> list:
    """One OCR text per page, in order; OcrError says why nothing could be read."""
    found = binaries()
    gone = [_LABELS[name] for name, path in found.items() if not path]
    if gone:
        raise OcrError("OCR needs " + " and ".join(gone) + " on PATH: install them, or save the text as .txt")
    limit = max(1, int(limit))
    with tempfile.TemporaryDirectory(prefix="hearthside-ocr-") as name:
        directory = Path(name)
        pages = _render(data, directory, found["render"], limit)
        if not pages:
            raise OcrError("poppler rendered no page from this PDF")
        return [_read(image, found["engine"], str(languages or "")) for image in pages]
