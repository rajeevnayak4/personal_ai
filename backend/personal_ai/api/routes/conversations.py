from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ...ai_engine import ProviderError
from ...config import Config
from ...conversations import attachments as att
from ...conversations import repository as repo
from ...knowledge import repository as kb_repo
from ...conversations.service import ChatBusy, ChatService
from ...core import activity
from ...core.settings import get_settings
from ...database import connect
from ..deps import get_config, get_db

router = APIRouter(prefix="/conversations", tags=["conversations"])


def get_chat(request: Request) -> ChatService:
    return request.app.state.chat


def _require(conn: sqlite3.Connection, conv_id: int) -> dict:
    conv = repo.get(conn, conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return conv


def _sse(events):
    async def gen():
        async for ev in events:
            yield f"data: {json.dumps(ev)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    document_ids: list[int] = Field(default_factory=list, max_length=10)


class FocusIn(BaseModel):
    document_ids: list[int] = Field(max_length=10)


def _focus(conn: sqlite3.Connection, conv_id: int) -> list[dict]:
    ids = kb_repo.focus(conn, conv_id)
    docs = kb_repo.get_many(conn, ids)
    return [{"id": d, "title": docs[d]["title"], "file_type": docs[d]["file_type"]} for d in ids if d in docs]


def _check_documents(conn: sqlite3.Connection, ids: list[int]) -> list[int]:
    ids = list(dict.fromkeys(ids))
    found = kb_repo.get_many(conn, ids)
    if len(found) != len(ids):
        raise HTTPException(404, "Document not found")
    return ids


class ConversationRename(BaseModel):
    title: str

    @field_validator("title")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = " ".join(v.split())
        if not 1 <= len(v) <= 120:
            raise ValueError("Title must be 1–120 characters")
        return v


class MessageIn(BaseModel):
    content: str = Field(default="", max_length=100_000)
    attachments: list[att.AttachmentIn] = Field(default_factory=list)
    model: str | None = None


class RegenerateIn(BaseModel):
    model: str | None = None


@router.get("")
def list_conversations(q: str | None = None, limit: int = Query(100, ge=1, le=500),
                       conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return repo.search(conn, q, limit) if q and q.strip() else repo.list_recent(conn, limit)


@router.post("", status_code=201)
def create_conversation(body: ConversationCreate, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    ids = _check_documents(conn, body.document_ids)
    conv = repo.create(conn, title=body.title or repo.DEFAULT_TITLE)
    if ids:
        kb_repo.set_focus(conn, conv["id"], ids)
    return {**conv, "messages": [], "documents": _focus(conn, conv["id"])}


@router.get("/{conv_id}")
def get_conversation(conv_id: int, conn: sqlite3.Connection = Depends(get_db),
                     chat: ChatService = Depends(get_chat)) -> dict:
    conv = _require(conn, conv_id)
    return {**conv, "messages": repo.messages(conn, conv_id), "generating": chat.is_busy(conv_id),
            "documents": _focus(conn, conv_id)}


class SuggestionIn(BaseModel):
    state: Literal["created", "dismissed"]
    task_id: int | None = None


@router.post("/{conv_id}/messages/{message_id}/suggestion")
def resolve_suggestion(conv_id: int, message_id: int, body: SuggestionIn,
                       conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Records what the user did with a task the assistant offered to create."""
    _require(conn, conv_id)
    msg = conn.execute("SELECT conversation_id, metadata FROM messages WHERE id = ?", (message_id,)).fetchone()
    if not msg or msg["conversation_id"] != conv_id:
        raise HTTPException(404, "Message not found")
    meta = json.loads(msg["metadata"]) if msg["metadata"] else {}
    if "suggested_task" not in meta:
        raise HTTPException(409, "This message has no suggested task")
    updated = repo.set_metadata(conn, message_id, "suggested_task",
                                {**meta["suggested_task"], "state": body.state, "task_id": body.task_id})
    return {"suggested_task": updated["suggested_task"]}  # type: ignore[index]


@router.put("/{conv_id}/documents")
def set_documents(conv_id: int, body: FocusIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Which documents this conversation is about (empty: the whole library, if enabled)."""
    _require(conn, conv_id)
    kb_repo.set_focus(conn, conv_id, _check_documents(conn, body.document_ids))
    return {"documents": _focus(conn, conv_id)}


@router.patch("/{conv_id}")
def rename_conversation(conv_id: int, body: ConversationRename, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    _require(conn, conv_id)
    repo.rename(conn, conv_id, body.title)
    return repo.get(conn, conv_id)  # type: ignore[return-value]


@router.delete("/{conv_id}", status_code=204)
def delete_conversation(conv_id: int, conn: sqlite3.Connection = Depends(get_db),
                        config: Config = Depends(get_config), chat: ChatService = Depends(get_chat)) -> None:
    _require(conn, conv_id)
    chat.stop(conv_id)
    repo.delete(conn, conv_id)
    att.delete_for_conversation(config.attachments_dir, conv_id)
    activity.log(conn, "chat", "conversation_deleted", {"id": conv_id})


@router.post("/{conv_id}/messages")
async def send_message(conv_id: int, body: MessageIn, request: Request) -> StreamingResponse:
    """Saves the user's message, then streams the reply as server-sent events."""
    config: Config = request.app.state.config
    chat: ChatService = request.app.state.chat
    if not body.content.strip() and not body.attachments:
        raise HTTPException(422, "Message is empty")
    conn = connect(config.db_path)
    try:
        conv = _require(conn, conv_id)
        settings = get_settings(conn)
        try:
            model = chat.resolve_model(body.model, conv["model"], settings)
        except ProviderError as exc:
            raise HTTPException(409, str(exc)) from exc
        try:
            stop = chat.claim(conv_id)
        except ChatBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        try:
            saved_atts = att.save(config.attachments_dir, conv_id, body.attachments)
        except att.AttachmentError as exc:
            chat.release(conv_id)
            raise HTTPException(422, str(exc)) from exc
        user_msg = repo.add_message(conn, conv_id, "user", body.content.strip(),
                                    metadata={"attachments": saved_atts} if saved_atts else None)
        repo.touch(conn, conv_id)
    finally:
        conn.close()
    return _sse(chat.stream_reply(conv_id, model, stop, {"user_message": user_msg}))


@router.post("/{conv_id}/regenerate")
async def regenerate(conv_id: int, body: RegenerateIn, request: Request) -> StreamingResponse:
    """Replaces the last assistant reply with a new one."""
    config: Config = request.app.state.config
    chat: ChatService = request.app.state.chat
    conn = connect(config.db_path)
    try:
        conv = _require(conn, conv_id)
        msgs = repo.messages(conn, conv_id)
        if not any(m["role"] == "user" for m in msgs):
            raise HTTPException(409, "Nothing to regenerate")
        try:
            model = chat.resolve_model(body.model, conv["model"], get_settings(conn))
            stop = chat.claim(conv_id)
        except (ProviderError, ChatBusy) as exc:
            raise HTTPException(409, str(exc)) from exc
        removed = []
        while msgs and msgs[-1]["role"] == "assistant":
            removed.append(msgs.pop()["id"])
            repo.delete_message(conn, removed[-1])
    finally:
        conn.close()
    return _sse(chat.stream_reply(conv_id, model, stop, {"replaced_message_ids": removed}))


@router.post("/{conv_id}/stop")
def stop_generation(conv_id: int, chat: ChatService = Depends(get_chat)) -> dict:
    return {"stopped": chat.stop(conv_id)}


@router.post("/{conv_id}/summary")
async def summarize(conv_id: int, request: Request) -> dict:
    chat: ChatService = request.app.state.chat
    conn = connect(request.app.state.config.db_path)
    try:
        _require(conn, conv_id)
    finally:
        conn.close()
    try:
        summary = await chat.summarize(conv_id)
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"summary": summary}


@router.get("/{conv_id}/export")
def export(conv_id: int, format: str = Query("markdown", pattern="^(markdown|json)$"),
           conn: sqlite3.Connection = Depends(get_db)) -> dict:
    conv = _require(conn, conv_id)
    msgs = repo.messages(conn, conv_id)
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in conv["title"]).strip() or "conversation"
    if format == "json":
        content = json.dumps({**conv, "messages": msgs}, indent=2, ensure_ascii=False)
        return {"filename": f"{safe}.json", "mime": "application/json", "content": content}
    out = [f"# {conv['title']}", "",
           f"_Exported from My Personal AI on {datetime.now().strftime('%d %B %Y, %H:%M')}_", ""]
    if conv.get("summary"):
        out += ["## Summary", "", conv["summary"], ""]
    for m in msgs:
        who = "You" if m["role"] == "user" else f"Assistant ({m['model']})" if m.get("model") else "Assistant"
        out += [f"### {who} · {m['created_at'][:16].replace('T', ' ')}", "", m["content"], ""]
        for a in m["metadata"].get("attachments", []):
            out.append(f"_Attachment: {a['name']}_")
        if m["metadata"].get("attachments"):
            out.append("")
    return {"filename": f"{safe}.md", "mime": "text/markdown", "content": "\n".join(out)}


@router.get("/{conv_id}/attachments/{att_id}")
def get_attachment(conv_id: int, att_id: str, conn: sqlite3.Connection = Depends(get_db),
                   config: Config = Depends(get_config)) -> FileResponse:
    for m in repo.messages(conn, conv_id):
        for a in m["metadata"].get("attachments", []):
            if a["id"] == att_id:
                return FileResponse(att.resolve(config.attachments_dir, a["file"]), media_type=a["mime"],
                                    filename=a["name"])
    raise HTTPException(404, "Attachment not found")
