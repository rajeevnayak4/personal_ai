"""Chat attachments: images, plain-text/code files and documents.

Files are stored under ``<data_dir>/attachments/<conversation id>/``; message
metadata records name, type and relative path. For PDF, Word and Excel files
the extracted text is stored next to the original and is what the model reads.
To keep a document for later questions, import it into the Knowledge Base.
"""

from __future__ import annotations

import base64
import binascii
import re
import shutil
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_TEXT_BYTES = 512 * 1024
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 5
# Characters of a text attachment placed into the prompt.
MAX_TEXT_CHARS_IN_PROMPT = 24_000

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".xml", ".html", ".css",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs",
    ".rb", ".php", ".swift", ".sql", ".sh", ".zsh", ".bash", ".r", ".m", ".scala", ".lua", ".ini", ".cfg",
    ".log", ".env.example", ".gitignore", ".dockerfile",
}
DOCUMENT_TYPES = {".pdf": "application/pdf",
                  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
UNSUPPORTED = {".doc", ".xls", ".pptx", ".rtf", ".pages", ".numbers"}


class AttachmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    data_base64: str


class AttachmentError(ValueError):
    pass


def _safe_name(name: str) -> str:
    name = Path(name).name
    return re.sub(r"[^\w.\- ]", "_", name)[:120] or "file"


def save(attachments_root: Path, conv_id: int, items: list[AttachmentIn]) -> list[dict]:
    if len(items) > MAX_ATTACHMENTS:
        raise AttachmentError(f"At most {MAX_ATTACHMENTS} attachments per message")
    target = attachments_root / str(conv_id)
    saved = []
    for item in items:
        ext = Path(item.name).suffix.lower()
        if ext in UNSUPPORTED:
            from ..knowledge.extract import UNSUPPORTED as REASONS
            raise AttachmentError(f"{item.name}: {REASONS.get(ext, 'unsupported file type')}")
        try:
            data = base64.b64decode(item.data_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise AttachmentError(f"{item.name}: invalid file data") from exc
        text_of_document = None
        if ext in IMAGE_TYPES:
            kind, mime, limit = "image", IMAGE_TYPES[ext], MAX_IMAGE_BYTES
        elif ext in DOCUMENT_TYPES:
            kind, mime, limit = "document", DOCUMENT_TYPES[ext], MAX_DOCUMENT_BYTES
        else:
            kind, mime, limit = "text", "text/plain", MAX_TEXT_BYTES
            if ext not in TEXT_EXTENSIONS:
                try:
                    data.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise AttachmentError(f"{item.name}: unsupported file type") from exc
        if len(data) > limit:
            raise AttachmentError(f"{item.name}: larger than {limit // (1024 * 1024) or 0.5} MB limit")
        if kind == "text":
            try:
                data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise AttachmentError(f"{item.name}: not a UTF-8 text file") from exc
        if kind == "document":
            from ..knowledge import extract
            try:
                text_of_document = extract.as_text(extract.extract(data, item.name))
            except extract.ExtractionError as exc:
                raise AttachmentError(f"{item.name}: {exc}") from exc
        target.mkdir(parents=True, exist_ok=True)
        att_id = uuid.uuid4().hex[:12]
        filename = f"{att_id}-{_safe_name(item.name)}"
        (target / filename).write_bytes(data)
        entry = {"id": att_id, "name": item.name, "kind": kind, "mime": mime, "size": len(data),
                 "file": f"{conv_id}/{filename}"}
        if text_of_document is not None:
            (target / f"{filename}.txt").write_text(text_of_document, encoding="utf-8")
            entry["text_file"] = f"{conv_id}/{filename}.txt"
            entry["chars"] = len(text_of_document)
        saved.append(entry)
    return saved


def resolve(attachments_root: Path, relative: str) -> Path:
    """Path of a stored attachment; refuses anything outside the root."""
    path = (attachments_root / relative).resolve()
    if attachments_root.resolve() not in path.parents:
        raise AttachmentError("Invalid attachment path")
    return path


def read_text(attachments_root: Path, att: dict) -> str:
    text = resolve(attachments_root, att.get("text_file") or att["file"]).read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_TEXT_CHARS_IN_PROMPT:
        text = text[:MAX_TEXT_CHARS_IN_PROMPT] + "\n…[truncated]"
    return text


def read_base64(attachments_root: Path, att: dict) -> str:
    return base64.b64encode(resolve(attachments_root, att["file"]).read_bytes()).decode()


def delete_for_conversation(attachments_root: Path, conv_id: int) -> None:
    shutil.rmtree(attachments_root / str(conv_id), ignore_errors=True)
