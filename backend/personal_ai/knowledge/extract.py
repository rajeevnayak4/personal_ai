"""Text extraction from documents, keeping track of where each piece came from.

Every extractor returns ``Segment`` objects: a piece of text plus its location
(page number for PDFs, heading for Word and Markdown, sheet and rows for
spreadsheets), so answers can cite the exact place.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 50 * 1024 * 1024
ROWS_PER_SEGMENT = 40

FILE_TYPES = {
    ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".xlsm": "xlsx", ".csv": "csv", ".tsv": "csv",
    ".txt": "text", ".text": "text", ".log": "text",
    ".md": "markdown", ".markdown": "markdown",
}
CODE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs",
    ".rb", ".php", ".swift", ".sql", ".sh", ".zsh", ".bash", ".r", ".m", ".scala", ".lua", ".json", ".yaml",
    ".yml", ".toml", ".xml", ".html", ".css", ".ini", ".cfg",
}
UNSUPPORTED = {
    ".doc": "Old Word (.doc) files can't be read. Open it in Word or Pages and save it as .docx.",
    ".xls": "Old Excel (.xls) files can't be read. Save it as .xlsx or .csv.",
    ".rtf": "RTF files can't be read yet. Save it as .docx or .txt.",
    ".pptx": "PowerPoint files aren't supported yet. Export the slides as PDF.",
    ".pages": "Pages files can't be read. Export it as Word (.docx) or PDF.",
    ".numbers": "Numbers files can't be read. Export it as Excel (.xlsx) or CSV.",
}
MIME = {"pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "csv": "text/csv", "text": "text/plain", "markdown": "text/markdown", "code": "text/plain"}


class ExtractionError(ValueError):
    pass


@dataclass
class Segment:
    text: str
    location: str | None = None
    page: int | None = None


@dataclass
class Extracted:
    file_type: str
    segments: list[Segment]
    page_count: int | None = None

    @property
    def char_count(self) -> int:
        return sum(len(s.text) for s in self.segments)


def file_type(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in UNSUPPORTED:
        raise ExtractionError(UNSUPPORTED[ext])
    if ext in FILE_TYPES and FILE_TYPES[ext]:
        return FILE_TYPES[ext]  # type: ignore[return-value]
    if ext in CODE_EXTENSIONS:
        return "code"
    raise ExtractionError(
        f"{ext or 'This file type'} isn't supported. Supported: PDF, Word (.docx), Excel (.xlsx), CSV, "
        "text, Markdown and code files."
    )


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # words hyphenated across lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        if b"\x00" in data[:4096]:
            raise ExtractionError("This looks like a binary file, not text.") from None
        return data.decode("latin-1")


# ---- extractors ---------------------------------------------------------
def _pdf(data: bytes) -> Extracted:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise ExtractionError("This PDF is password-protected. Remove the password and import it again.")
            except ExtractionError:
                raise
            except Exception as exc:
                raise ExtractionError("This PDF is password-protected. Remove the password and import it again.") \
                    from exc
        pages = list(reader.pages)
        segments = []
        for i, page in enumerate(pages, start=1):
            try:
                text = _clean(page.extract_text() or "")
            except Exception:  # one damaged page shouldn't lose the rest
                text = ""
            if text:
                segments.append(Segment(text, f"page {i}", i))
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise ExtractionError(f"This PDF could not be read ({exc}).") from exc
    chars = sum(len(s.text) for s in segments)
    if pages and chars < 20 * len(pages):
        raise ExtractionError(
            "No readable text was found. This PDF is probably scanned images; text recognition (OCR) "
            "isn't supported yet."
        )
    return Extracted("pdf", segments, len(pages))


def _docx(data: bytes) -> Extracted:
    import zipfile

    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(io.BytesIO(data))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ExtractionError("This Word file could not be read. Is it a valid .docx?") from exc
    segments: list[Segment] = []
    heading: str | None = None
    buf: list[str] = []

    def flush() -> None:
        text = _clean("\n".join(buf))
        if text:
            segments.append(Segment(text, heading))
        buf.clear()

    for block in document.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(block, document)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            if style.lower().startswith(("heading", "title")):
                flush()
                heading = text[:120]
                buf.append(text)
            elif style.lower().startswith("list"):
                buf.append(f"- {text}")
            else:
                buf.append(text)
        elif tag == "tbl":
            table = Table(block, document)
            for row in table.rows:
                cells = []
                for c in row.cells:
                    t = " ".join(c.text.split())
                    if t and (not cells or cells[-1] != t):  # merged cells repeat
                        cells.append(t)
                if cells:
                    buf.append(" | ".join(cells))
    flush()
    return Extracted("docx", segments)


def _rows_to_segments(rows: list[list[str]], label: str | None) -> list[Segment]:
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    header = [c.strip() for c in rows[0]]
    has_header = all(header) and len(rows) > 1 and not any(re.fullmatch(r"[\d.,\-]+", h) for h in header)
    body = rows[1:] if has_header else rows
    first_row = 2 if has_header else 1
    segments = []
    for start in range(0, len(body), ROWS_PER_SEGMENT):
        part = body[start:start + ROWS_PER_SEGMENT]
        lines = []
        for r in part:
            if has_header:
                pairs = [f"{h}: {v.strip()}" for h, v in zip(header, r) if v.strip()]
                lines.append("; ".join(pairs))
            else:
                lines.append(" | ".join(v.strip() for v in r))
        a, b = first_row + start, first_row + start + len(part) - 1
        where = f"rows {a}–{b}" if a != b else f"row {a}"
        segments.append(Segment("\n".join(lines), f"{label}, {where}" if label else where))
    return segments


def _xlsx(data: bytes) -> Extracted:
    import zipfile

    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise ExtractionError("This Excel file could not be read. Is it a valid .xlsx?") from exc
    segments: list[Segment] = []
    try:
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else (v.isoformat()[:10] if hasattr(v, "isoformat") else str(v))
                         for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                rows.append(cells)
                if len(rows) > 100_000:
                    break
            segments += _rows_to_segments(rows, ws.title)
    finally:
        wb.close()
    return Extracted("xlsx", segments, len(wb.sheetnames))


def _csv(data: bytes, name: str) -> Extracted:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if name.lower().endswith(".tsv") else csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    return Extracted("csv", _rows_to_segments(rows, None))


def _markdown(text: str) -> list[Segment]:
    segments: list[Segment] = []
    heading: str | None = None
    buf: list[str] = []
    in_code = False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            in_code = not in_code
        m = None if in_code else re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line)
        if m:
            chunk = _clean("\n".join(buf))
            if chunk:
                segments.append(Segment(chunk, heading))
            buf = [line]
            heading = m.group(1)[:120]
        else:
            buf.append(line)
    chunk = _clean("\n".join(buf))
    if chunk:
        segments.append(Segment(chunk, heading))
    return segments


def extract(data: bytes, name: str) -> Extracted:
    if len(data) > MAX_FILE_BYTES:
        raise ExtractionError(f"Files larger than {MAX_FILE_BYTES // (1024 * 1024)} MB aren't supported.")
    kind = file_type(name)
    if kind == "pdf":
        result = _pdf(data)
    elif kind == "docx":
        result = _docx(data)
    elif kind == "xlsx":
        result = _xlsx(data)
    elif kind == "csv":
        result = _csv(data, name)
    elif kind == "markdown":
        result = Extracted("markdown", _markdown(_decode(data)))
    else:
        text = _decode(data)
        body = text if kind == "code" else _clean(text)  # keep code indentation
        result = Extracted(kind, [Segment(body.strip("\n"))] if body.strip() else [])
    if not result.segments:
        raise ExtractionError("No text was found in this file.")
    return result


def as_text(extracted: Extracted, limit: int | None = None) -> str:
    """The whole document as one text, with location markers (for chat attachments)."""
    parts = []
    for s in extracted.segments:
        parts.append(f"[{s.location}]\n{s.text}" if s.location and extracted.file_type != "code" else s.text)
    text = "\n\n".join(parts)
    if limit and len(text) > limit:
        text = text[:limit] + "\n…[truncated]"
    return text
