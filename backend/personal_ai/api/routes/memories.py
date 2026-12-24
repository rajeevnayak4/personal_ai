from __future__ import annotations

import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...core import activity
from ...memory import repository as repo
from ...memory.service import MemoryError, MemoryService
from ..deps import get_db

router = APIRouter(prefix="/memories", tags=["memories"])

Category = Literal["personal", "conversational", "knowledge"]


def get_memory(request: Request) -> MemoryService:
    return request.app.state.memory


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=3, max_length=1000)
    category: Category
    topic: str | None = None
    is_sensitive: bool = False
    event_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class MemoryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(default=None, min_length=3, max_length=1000)
    category: Category | None = None
    topic: str | None = None
    is_sensitive: bool | None = None
    event_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


def _404(memory_id: int):
    return HTTPException(404, f"Memory {memory_id} not found")


@router.get("")
def list_memories(
    category: Category | None = None,
    status: Literal["confirmed", "unconfirmed", "outdated"] | None = None,
    q: str | None = None,
    limit: int = Query(500, ge=1, le=5000),
    conn: sqlite3.Connection = Depends(get_db), memory: MemoryService = Depends(get_memory),
) -> list[dict]:
    if q and q.strip():
        results = memory.search(conn, q.strip(), limit=min(limit, 100), include_outdated=status == "outdated")
        rows = [r for r in results if (not category or r["category"] == category)
                and (not status or r["status"] == status)]
    else:
        rows = repo.list_memories(conn, category=category, status=status, limit=limit)
    # Show what a proposed update would replace.
    old = repo.get_many(conn, [r["supersedes_id"] for r in rows if r["supersedes_id"]])
    for r in rows:
        prev = old.get(r["supersedes_id"]) if r["supersedes_id"] else None
        r["supersedes_content"] = prev["content"] if prev else None
    return rows


@router.get("/stats")
def stats(request: Request, conn: sqlite3.Connection = Depends(get_db),
          memory: MemoryService = Depends(get_memory)) -> dict:
    return {**repo.stats(conn), "index": memory.index_status(conn), "worker": request.app.state.memory_worker.status()}


@router.get("/topics")
def topics() -> dict:
    return {"topics": list(repo.TOPICS), "categories": list(repo.CATEGORIES)}


@router.get("/export")
def export(conn: sqlite3.Connection = Depends(get_db), memory: MemoryService = Depends(get_memory)) -> dict:
    data = memory.export(conn)
    activity.log(conn, "memory", "exported", {"count": len(data["memories"])})
    return data


@router.post("/import")
def import_memories(data: dict[str, Any] = Body(...), conn: sqlite3.Connection = Depends(get_db),
                    memory: MemoryService = Depends(get_memory)) -> dict:
    try:
        result = memory.import_(conn, data)
    except MemoryError as exc:
        raise HTTPException(422, str(exc)) from exc
    activity.log(conn, "memory", "imported", result)
    return result


@router.post("/reindex", status_code=202)
def reindex(request: Request) -> dict:
    request.app.state.memory.forget_model_check()
    request.app.state.memory_worker.reindex()
    return {"queued": True}


@router.post("", status_code=201)
def create(body: MemoryCreate, conn: sqlite3.Connection = Depends(get_db),
           memory: MemoryService = Depends(get_memory)) -> dict:
    """Memories the user adds themselves are confirmed."""
    try:
        res = memory.add(conn, content=body.content, category=body.category, topic=body.topic or "note",
                         source="user", confidence=1.0, status="confirmed", is_sensitive=body.is_sensitive,
                         event_date=body.event_date)
    except MemoryError as exc:
        raise HTTPException(422, str(exc)) from exc
    if res["duplicate_of"]:
        raise HTTPException(409, {"message": "You already have this memory.", "memory": res["duplicate_of"]})
    activity.log(conn, "memory", "added", {"id": res["memory"]["id"]})
    return res["memory"]


@router.get("/{memory_id}")
def detail(memory_id: int, conn: sqlite3.Connection = Depends(get_db),
           memory: MemoryService = Depends(get_memory)) -> dict:
    try:
        return memory.detail(conn, memory_id)
    except KeyError:
        raise _404(memory_id) from None


@router.patch("/{memory_id}")
def edit(memory_id: int, body: MemoryPatch, conn: sqlite3.Connection = Depends(get_db),
         memory: MemoryService = Depends(get_memory)) -> dict:
    try:
        mem = memory.edit(conn, memory_id, **body.model_dump(exclude_unset=True))
    except KeyError:
        raise _404(memory_id) from None
    except MemoryError as exc:
        raise HTTPException(422, str(exc)) from exc
    activity.log(conn, "memory", "edited", {"id": memory_id})
    return mem


def _action(name: str, fn_name: str):
    def handler(memory_id: int, conn: sqlite3.Connection = Depends(get_db),
                memory: MemoryService = Depends(get_memory)) -> dict:
        try:
            mem = getattr(memory, fn_name)(conn, memory_id)
        except KeyError:
            raise _404(memory_id) from None
        activity.log(conn, "memory", name, {"id": memory_id})
        return mem
    handler.__name__ = f"memory_{name}"
    return handler


router.add_api_route("/{memory_id}/confirm", _action("confirmed", "confirm"), methods=["POST"])
router.add_api_route("/{memory_id}/outdated", _action("marked_outdated", "mark_outdated"), methods=["POST"])
router.add_api_route("/{memory_id}/restore", _action("restored", "restore"), methods=["POST"])


@router.delete("/{memory_id}", status_code=204)
def delete(memory_id: int, conn: sqlite3.Connection = Depends(get_db),
           memory: MemoryService = Depends(get_memory)) -> None:
    if not memory.delete(conn, memory_id):
        raise _404(memory_id)
    activity.log(conn, "memory", "deleted", {"id": memory_id})


@router.post("/learn/{conversation_id}", status_code=202)
def learn_from_conversation(conversation_id: int, request: Request,
                            conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Queue every user message of a conversation for learning."""
    rows = conn.execute(
        "SELECT id FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id", (conversation_id,)
    ).fetchall()
    if not rows and not conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone():
        raise HTTPException(404, "Conversation not found")
    for r in rows:
        request.app.state.memory_worker.learn(conversation_id, r["id"])
    return {"queued": len(rows)}
