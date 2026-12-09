"""Plain-text extraction from uploaded syllabus files (PDF, Word .docx, .txt/.md)."""
from __future__ import annotations

import io

MAX_BYTES = 10 * 1024 * 1024
MAX_CHARS = 60000
MAX_PAGES = 300


class ExtractError(ValueError):
    pass


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractError("This PDF is password-protected. Remove the password and upload it again.")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractError(f"This PDF has {len(reader.pages)} pages; the limit is {MAX_PAGES}. Upload just the syllabus pages.")
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
    except ExtractError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError) as e:
        raise ExtractError(f"Could not read this PDF ({e.__class__.__name__}). Try re-saving it or upload a Word file.")
    return "\n\n".join(parts)


def _docx(data: bytes) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        doc = Document(io.BytesIO(data))
    except Exception as e:  # python-docx raises several unrelated types on bad files
        raise ExtractError(f"Could not read this Word file ({e.__class__.__name__}). Make sure it is a .docx document.")
    lines: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            t = Paragraph(child, doc).text.strip()
            if t:
                lines.append(t)
        elif child.tag.endswith("}tbl"):
            for row in Table(child, doc).rows:
                cells: list[str] = []
                for c in row.cells:  # merged cells repeat; keep the first occurrence
                    t = " ".join(c.text.split())
                    if t and t not in cells:
                        cells.append(t)
                if cells:
                    lines.append(" | ".join(cells))
    return "\n".join(lines)


def extract_text(filename: str, data: bytes) -> tuple[str, bool]:
    """Returns (text, truncated). Raises ExtractError with a message fit to show the user."""
    if not data:
        raise ExtractError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise ExtractError("The file is larger than 10 MB.")
    name = (filename or "").lower()
    if data[:5] == b"%PDF-":
        text = _pdf(data)
        scanned_hint = "This PDF has no selectable text (it may be a scan). Upload a text-based PDF or a Word file, or paste the text."
    elif data[:2] == b"PK":
        text, scanned_hint = _docx(data), "No text found in this Word file."
    elif data[:4] == b"\xd0\xcf\x11\xe0":
        raise ExtractError("Old Word (.doc) files are not supported. Save it as .docx or PDF and upload again.")
    elif name.endswith((".txt", ".md", ".csv")):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        scanned_hint = "The file has no text."
    else:
        raise ExtractError("Unsupported file type. Upload a PDF, a Word (.docx) file, or a .txt file.")
    text = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\x00", "").split("\n"))
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    text = text.strip()
    if len(text) < 20:
        raise ExtractError(scanned_hint)
    return (text[:MAX_CHARS], True) if len(text) > MAX_CHARS else (text, False)
