"""Generated documents: resumes, cover letters, reports and emails."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ...ai_engine import ProviderError
from ...core import activity
from ...core.settings import get_settings
from ...database import connect
from ...knowledge import generation as gen
from ..deps import get_db

router = APIRouter(prefix="/documents", tags=["documents"])

Kind = Literal["resume", "cover_letter", "report", "email", "other"]


def get_writer(request: Request) -> gen.DocumentWriter:
    return request.app.state.writer


class GenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    title: str | None = Field(default=None, max_length=200)
    instructions: str = Field(default="", max_length=20_000)
    document_ids: list[int] = Field(default_factory=list, max_length=10)
    include_sensitive: bool = False
    model: str | None = None


class DocumentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    content: str | None = None


def _require(conn: sqlite3.Connection, doc_id: int) -> dict:
    doc = gen.get(conn, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


@router.get("")
def list_documents(conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return gen.list_all(conn)


@router.get("/kinds")
def kinds() -> dict:
    return {"kinds": [{"id": k, "label": v[0]} for k, v in gen.KINDS.items()]}


@router.post("/generate")
async def generate(body: GenerateIn, request: Request) -> StreamingResponse:
    """Streams the new document as server-sent events: start, token, done, error."""
    chat = request.app.state.chat
    writer: gen.DocumentWriter = request.app.state.writer
    conn = connect(request.app.state.config.db_path)
    try:
        try:
            model = chat.resolve_model(body.model, None, get_settings(conn))
        except ProviderError as exc:
            raise HTTPException(409, str(exc)) from exc
    finally:
        conn.close()

    async def events():
        # Counts as foreground work, so background indexing waits for it.
        chat.writing += 1
        try:
            await asyncio.to_thread(chat.unload_others, model)
            async for ev in writer.generate(body.kind, body.title, body.instructions, body.document_ids,
                                            body.include_sensitive, model):
                if ev["type"] == "done":
                    c = connect(request.app.state.config.db_path)
                    try:
                        activity.log(c, "documents", "generated", {"id": ev["document"]["id"], "kind": body.kind})
                    finally:
                        c.close()
                yield f"data: {json.dumps(ev)}\n\n"
        except gen.WriterError as exc:
            yield f"data: {json.dumps({'type': 'error', 'detail': str(exc)})}\n\n"
        finally:
            chat.writing -= 1

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{doc_id}")
def get_document(doc_id: int, conn: sqlite3.Connection = Depends(get_db),
                 writer: gen.DocumentWriter = Depends(get_writer)) -> dict:
    return writer.with_checks(conn, _require(conn, doc_id))


@router.patch("/{doc_id}")
def edit_document(doc_id: int, body: DocumentPatch, conn: sqlite3.Connection = Depends(get_db),
                  writer: gen.DocumentWriter = Depends(get_writer)) -> dict:
    _require(conn, doc_id)
    try:
        return writer.update(conn, doc_id, body.title, body.content)
    except gen.WriterError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{doc_id}", status_code=204)
def delete_document(doc_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    _require(conn, doc_id)
    gen.delete(conn, doc_id)
    activity.log(conn, "documents", "deleted", {"id": doc_id})


@router.get("/{doc_id}/export")
def export(doc_id: int, format: str = Query("docx", pattern="^(docx|markdown)$"),
           conn: sqlite3.Connection = Depends(get_db)) -> Response:
    doc = _require(conn, doc_id)
    safe = re.sub(r"[^\w\- ]", "_", doc["title"]).strip() or "document"
    if format == "markdown":
        data, mime, ext = doc["content"].encode(), "text/markdown", "md"
    else:
        data = gen.to_docx(doc["title"], doc["content"])
        mime, ext = "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
    activity.log(conn, "documents", "exported", {"id": doc_id, "format": format})
    return Response(data, media_type=mime,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{safe}.{ext}')}"})
