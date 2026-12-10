"""Reading a document and cutting it into chunks: text, Markdown, HTML, Word, PDF (text layer, else OCR) and code.

The parsers are standard library only, except PDF: pypdf reads its text layer, and its absence is a clear
one-line error instead of a crash. A .docx is a zip holding word/document.xml: its paragraphs and Word headings
are read straight from it, with no package to install. A PDF page without a usable text layer is handed to
`rag/ocr.py` when OCR is on, so a scan is read instead of refused. Chunks follow the document's own structure
(headings, then paragraphs) and carry their section, page (PDF), collection, character offsets and a hash, so an
unchanged file can be skipped.
"""


from __future__ import annotations

import hashlib
import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

TEXT_EXT = frozenset({".txt", ".text", ".log", ".csv", ".rst"})
MARKDOWN_EXT = frozenset({".md", ".markdown"})
HTML_EXT = frozenset({".html", ".htm"})
PDF_EXT = frozenset({".pdf"})
DOCX_EXT = frozenset({".docx"})
CODE_EXT = frozenset({
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".conf", ".env", ".sh", ".bash", ".ps1", ".bat", ".css", ".scss", ".less", ".sql", ".java", ".kt",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".lua", ".swift", ".r", ".pl",
    ".xml", ".tex", ".vue", ".svelte", ".dockerfile", ".mk",
})

KINDS = {".txt": "text", ".text": "text", ".log": "text", ".csv": "text", ".rst": "text",
         ".md": "markdown", ".markdown": "markdown",
         ".html": "html", ".htm": "html",
         ".docx": "docx",
         ".pdf": "pdf"}

EXTENSIONS = frozenset(TEXT_EXT | MARKDOWN_EXT | HTML_EXT | PDF_EXT | DOCX_EXT | CODE_EXT)

CHUNK_CHARS = 900       # a chunk is about 225 tokens of the local bge-m3 (its limit is 1024 tokens)
OVERLAP_CHARS = 150

# a PDF page shorter than this is treated as a scan and OCR'd when OCR is on (a real cover page is often 0 chars)
OCR_MIN_PAGE_CHARS = 40

GENERAL = "general"     # the collection of files dropped straight into inbox/
_UNSAFE = re.compile(r"[^A-Za-z0-9 ._-]+")

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_CODE_SECTION = re.compile(r"^\s*(?:class|def|function|func|fn|struct|interface|enum|module)\s+([A-Za-z_$][\w$]*)")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class ParseError(ValueError):
    """A file that cannot be read as a document (the message says what to do about it)."""


def kind_for(name) -> str | None:
    """How a file is read: text, markdown, html, pdf or code; None for a file type the base does not take."""
    suffix = Path(str(name)).suffix.lower()
    if suffix in KINDS:
        return KINDS[suffix]
    if suffix in CODE_EXT or Path(str(name)).name.lower() in {"dockerfile", "makefile"}:
        return "code"
    return None


def supported(name) -> bool:
    return kind_for(name) is not None


def decode(data: bytes) -> str:
    """UTF-8 (with or without BOM), then Windows-1252, then Latin-1: a note is never lost to one odd byte."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


# ── HTML: headings survive as Markdown ones, script and style are dropped, blocks keep their line breaks.
_BLOCKS = frozenset({"p", "div", "section", "article", "header", "footer", "li", "tr", "blockquote", "pre", "table"})
_SKIP = frozenset({"script", "style", "noscript", "template", "svg"})


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0
        self._heading = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = int(tag[1])
            self.parts.append("\n\n" + "#" * self._heading + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCKS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in _SKIP and self._skip:
            self._skip -= 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = 0
            self.parts.append("\n\n")
        elif tag in _BLOCKS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HTMLText()
    parser.feed(markup)
    parser.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts))


def collection_name(value) -> str:
    """A folder-safe collection name ("general" when nothing usable is left)."""
    clean = _UNSAFE.sub(" ", str(value or "")).strip(" ._-")
    clean = re.sub(r"\s+", " ", clean)[:60].strip(" ._-")
    return clean or GENERAL


def collection_of(path) -> str:
    """The collection a file belongs to: its top folder under inbox/ (a file at the root is "general")."""
    parts = [part for part in str(path or "").replace("\\", "/").split("/") if part]
    if parts and parts[0] == "inbox":
        parts = parts[1:]
    return collection_name(parts[0]) if len(parts) > 1 else GENERAL


# ── Word: a .docx is a zip with word/document.xml; paragraphs and headings are read with no extra package.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DOCX_HEADING = re.compile(r"^(?:heading|titre)\s*([1-6])$", re.IGNORECASE)


def _docx_paragraphs(body):
    """[(heading level or 0, text)] one entry per Word paragraph, in document order (table cells included)."""
    blocks = []
    for paragraph in body.iter(_W + "p"):
        text = re.sub(r"[ \t]+", " ", "".join(node.text or "" for node in paragraph.iter(_W + "t"))).strip()
        if not text:
            continue
        style = paragraph.find(f"{_W}pPr/{_W}pStyle")
        value = str((style.get(_W + "val") if style is not None else "") or "").strip()
        match = _DOCX_HEADING.match(value)
        blocks.append((int(match.group(1)) if match else 0, text))
    return blocks


def _docx_text(data: bytes) -> str:
    """A .docx's text: one paragraph per block, Word's own headings turned into Markdown ones."""
    try:
        with zipfile.ZipFile(io.BytesIO(bytes(data))) as archive:
            document = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as error:
        raise ParseError(f"this .docx could not be read ({type(error).__name__}): it may be "
                         "password-protected, not a Word document, or missing word/document.xml") from None
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError:
        raise ParseError("this .docx has no readable word/document.xml") from None
    body = root.find(_W + "body")
    if body is None:
        raise ParseError("this .docx has no readable word/document.xml")
    return "\n\n".join(("#" * level + " " + text) if level else text
                       for level, text in _docx_paragraphs(body))


def _text_layer(data: bytes) -> list:
    """The PDF's text layer, one string per page (pypdf, or a clear install hint)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ParseError("PDF needs the pypdf package (requirements.txt): install it, or save the document as .txt") from None
    try:
        reader = PdfReader(io.BytesIO(data))
        return [(page.extract_text() or "") for page in reader.pages]
    except Exception as error:
        raise ParseError(f"this PDF could not be read ({type(error).__name__})") from None


def _ocr_pages(pages, data: bytes, ocr, languages: str = ""):
    """The pages with each scanned one replaced by its OCR text; pages that already read fine are kept."""
    weak = [index for index, page in enumerate(pages) if len(str(page).strip()) < OCR_MIN_PAGE_CHARS]
    if not weak:
        return pages
    from . import ocr as ocr_module

    try:
        scanned = ocr(data, languages) if callable(ocr) else ocr_module.pdf_pages_text(data, languages)
    except ParseError:
        raise
    except ocr_module.OcrError as error:
        raise ParseError(str(error)) from None
    except Exception as error:
        raise ParseError(f"OCR failed ({type(error).__name__})") from None
    if not isinstance(scanned, (list, tuple)):
        raise ParseError("OCR returned no page text")
    merged = list(pages)
    for index in weak:
        if index < len(scanned):
            body = str(scanned[index] or "")
            if len(body.strip()) > len(str(merged[index]).strip()):
                merged[index] = body
    return merged


def _pdf_text(data: bytes, ocr=None, ocr_languages: str = "") -> str:
    """The PDF's text, pages joined by a form feed so chunk metadata can name the page (OCR fills a scan)."""
    pages = _text_layer(data)
    if ocr and pages:
        pages = _ocr_pages(pages, data, ocr, ocr_languages)
    text = "\f".join(pages)
    if not text.strip():
        if ocr:
            raise ParseError("this PDF has no text layer (a scan) and OCR found nothing in it")
        raise ParseError("this PDF has no text layer (a scan): turn OCR on (rag.ocr), or save the text as .txt")
    return text


def parse(name, data: bytes, ocr=None, ocr_languages: str = "") -> tuple[str, str]:
    """(kind, text) of one document (ParseError says why it cannot be read). `ocr` is off, on, or a reader."""
    kind = kind_for(name)
    if kind is None:
        raise ParseError(f"{Path(str(name)).suffix or 'this file type'} is not a document type the knowledge base reads")
    data = bytes(data)
    if kind == "pdf":
        text = _pdf_text(data, ocr, ocr_languages)
    elif kind == "docx":
        text = _docx_text(data)
    else:
        text = decode(data)
        if kind == "html":
            text = html_to_text(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ParseError("the document is empty")
    return kind, text


# ── Structure: headings set the section, blank lines end a paragraph, a PDF's form feed ends a page.
def _units(text: str, kind: str):
    """[(section, text, start, end, page)] in reading order; headings and code declarations open a section."""
    units = []
    section = []
    buffer, start = [], None
    position = 0

    def flush(end):
        nonlocal buffer, start
        body = "\n".join(buffer).strip("\n")
        buffer, start = [], None
        if body.strip():
            units.append((_section_label(section), body, start_position[0], end, page[0]))

    start_position, page = [0], [1]

    for page_text in text.split("\f"):
        for line in page_text.split("\n"):
            line_start = position
            position += len(line) + 1
            heading = _HEADING.match(line.strip()) if kind in ("markdown", "html", "docx") else None
            if heading:
                flush(line_start)
                level, title = len(heading.group(1)), heading.group(2).strip()
                section[:] = [(lvl, name) for lvl, name in section if lvl < level] + [(level, title)]
                continue
            declaration = _CODE_SECTION.match(line) if kind == "code" else None
            if declaration:
                flush(line_start)
                section[:] = [(1, declaration.group(1))]
            if not line.strip():
                flush(line_start)
                continue
            if start is None:
                start, start_position[0] = line_start, line_start
            buffer.append(line)
        flush(position)
        page[0] += 1
    flush(position)
    return units


def _section_label(section) -> str:
    return " › ".join(name for _, name in section)


def _chunk(text, section, start, end, page):
    body = _CONTROL.sub(" ", text).strip()
    return {"text": body, "section": section, "start": int(start), "end": int(end), "page": page,
            "hash": hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]}


def chunk_text(text: str, kind: str = "text", chunk_chars: int = CHUNK_CHARS, overlap_chars: int = OVERLAP_CHARS):
    """Cut a document into overlapping chunks along its structure (ParseError never, an empty list for no text)."""
    chunk_chars = max(80, int(chunk_chars))
    overlap_chars = max(0, min(int(overlap_chars), chunk_chars // 2))
    chunks = []
    current = None      # {"prefix", "parts", "start", "end", "section", "page"}

    def open_chunk(section, start, end, page, prefix=""):
        return {"prefix": prefix, "parts": [], "start": start, "end": end, "section": section, "page": page}

    def close_chunk():
        if current is None or not current["parts"]:
            return ""
        body = "\n\n".join(current["parts"])
        text_out = (current["prefix"] + "\n\n" + body) if current["prefix"] else body
        chunks.append(_chunk(text_out, current["section"], current["start"], current["end"], current["page"]))
        return text_out[-overlap_chars:].strip() if overlap_chars else ""

    carry = ""
    for section, body, start, end, page in _units(text, kind):
        if len(body) > chunk_chars:
            carry = close_chunk()
            current = None
            step = max(1, chunk_chars - overlap_chars)
            for offset in range(0, len(body), step):
                window = body[offset:offset + chunk_chars]
                chunks.append(_chunk(window, section, start + offset, start + offset + len(window), page))
                if offset + chunk_chars >= len(body):
                    break
            carry = chunks[-1]["text"][-overlap_chars:].strip() if overlap_chars else ""
            continue
        if current is None:
            current = open_chunk(section, start, end, page, carry)
        joined = len(current["prefix"]) + sum(len(part) + 2 for part in current["parts"])
        if current["parts"] and joined + len(body) + 2 > chunk_chars:
            carry = close_chunk()
            current = open_chunk(section, start, end, page, carry)
        current["parts"].append(body)
        current["end"] = end
    close_chunk()
    return [chunk for chunk in chunks if chunk["text"]]


def digest(data: bytes) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()
