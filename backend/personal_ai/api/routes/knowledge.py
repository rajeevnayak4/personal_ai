from __future__ import annotations

import sqlite3
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

from ...core import activity
from ...core.settings import get_settings
from ...knowledge import extract
from ...knowledge import repository as repo
from ...knowledge.service import DuplicateDocument, KnowledgeError, KnowledgeService
from ..deps import get_db

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def get_kb(request: Request) -> KnowledgeService:
    return request.app.state.knowledge


def _require(conn: sqlite3.Connection, doc_id: int) -> dict:
    doc = repo.get(conn, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


def _public(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k not in ("file_path", "sha256")}


class DocumentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    category: str | None = None


@router.get("/documents")
def list_documents(category: str | None = None, conn: sqlite3.Connection = Depends(get_db),
                   kb: KnowledgeService = Depends(get_kb)) -> list[dict]:
    return [_public(d) for d in kb.with_progress(conn, repo.list_documents(conn, category))]


@router.post("/documents", status_code=201)
async def import_document(request: Request, name: str = Query(min_length=1, max_length=255),
                          conn: sqlite3.Connection = Depends(get_db), kb: KnowledgeService = Depends(get_kb)):
    """Imports one file, sent as the raw request body (``?name=`` gives its file name)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > extract.MAX_FILE_BYTES:
        raise HTTPException(413, f"Files larger than {extract.MAX_FILE_BYTES // (1024 * 1024)} MB aren't supported.")
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > extract.MAX_FILE_BYTES:
            raise HTTPException(413, f"Files larger than {extract.MAX_FILE_BYTES // (1024 * 1024)} MB aren't supported.")
    try:
        doc = kb.import_file(conn, name, bytes(data))
    except DuplicateDocument as exc:
        return JSONResponse(status_code=409, content={"detail": {"message": str(exc),
                                                                  "document": _public(exc.existing)}})
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    activity.log(conn, "knowledge", "document_imported", {"id": doc["id"], "type": doc["file_type"],
                                                          "bytes": doc["size_bytes"]})
    return _public({**doc, "embedded_chunks": 0})


@router.get("/stats")
def stats(request: Request, conn: sqlite3.Connection = Depends(get_db),
          kb: KnowledgeService = Depends(get_kb)) -> dict:
    worker = request.app.state.memory_worker
    return {**kb.status(conn), "queued": worker.pending("index_document"),
            "settings": {"knowledge_in_chat": get_settings(conn).knowledge_in_chat}}


@router.get("/categories")
def categories() -> dict:
    return {"categories": list(repo.CATEGORIES)}


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=500), document_id: list[int] | None = Query(None),
           limit: int = Query(20, ge=1, le=50), conn: sqlite3.Connection = Depends(get_db),
           kb: KnowledgeService = Depends(get_kb)) -> list[dict]:
    return kb.search(conn, q, document_id, limit)


@router.post("/reindex", status_code=202)
def reindex(request: Request, kb: KnowledgeService = Depends(get_kb)) -> dict:
    request.app.state.memory_worker.submit("reindex_documents", kb.reindex)
    return {"queued": True}


@router.get("/documents/{doc_id}")
def get_document(doc_id: int, conn: sqlite3.Connection = Depends(get_db),
                 kb: KnowledgeService = Depends(get_kb)) -> dict:
    doc = kb.with_progress(conn, [_require(conn, doc_id)])[0]
    near = repo.get(conn, doc["near_duplicate_of"]) if doc["near_duplicate_of"] else None
    convs = conn.execute(
        "SELECT c.id, c.title FROM conversation_documents cd JOIN conversations c ON c.id = cd.conversation_id "
        "WHERE cd.document_id = ? ORDER BY c.updated_at DESC LIMIT 20", (doc_id,)).fetchall()
    return {**_public(doc), "near_duplicate": {"id": near["id"], "title": near["title"]} if near else None,
            "conversations": [dict(r) for r in convs]}


@router.get("/documents/{doc_id}/chunks")
def get_chunks(doc_id: int, offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000),
               conn: sqlite3.Connection = Depends(get_db)) -> dict:
    doc = _require(conn, doc_id)
    return {"total": doc["chunk_count"], "chunks": repo.chunks(conn, doc_id, offset, limit)}


@router.get("/documents/{doc_id}/file")
def download(doc_id: int, conn: sqlite3.Connection = Depends(get_db),
             kb: KnowledgeService = Depends(get_kb)) -> FileResponse:
    doc = _require(conn, doc_id)
    path = kb.path_of(doc)
    if not path.exists():
        raise HTTPException(404, "The stored file is missing")
    name = doc["original_name"] or path.name
    return FileResponse(path, media_type=doc["mime_type"] or "application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.patch("/documents/{doc_id}")
def edit_document(doc_id: int, body: DocumentPatch, conn: sqlite3.Connection = Depends(get_db),
                  kb: KnowledgeService = Depends(get_kb)) -> dict:
    _require(conn, doc_id)
    try:
        doc = kb.edit(conn, doc_id, title=body.title, category=body.category)
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _public(doc)


@router.post("/documents/{doc_id}/retry")
def retry(doc_id: int, conn: sqlite3.Connection = Depends(get_db), kb: KnowledgeService = Depends(get_kb)) -> dict:
    _require(conn, doc_id)
    return _public(kb.retry(conn, doc_id))


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, conn: sqlite3.Connection = Depends(get_db),
                    kb: KnowledgeService = Depends(get_kb)) -> None:
    doc = _require(conn, doc_id)
    kb.delete(conn, doc_id)
    activity.log(conn, "knowledge", "document_deleted", {"id": doc_id, "type": doc["file_type"]})
