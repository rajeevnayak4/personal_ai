from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ...core import activity
from ...core.profile import get_profile
from ..deps import get_db

router = APIRouter(tags=["dashboard"])

LIMIT = 5


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, (LIMIT,)).fetchall()]


@router.get("/dashboard")
def dashboard(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Everything the dashboard shows, read from the database in one call."""
    return {
        "profile": get_profile(conn),
        "recent_conversations": _rows(
            conn,
            "SELECT id, title, updated_at FROM conversations WHERE archived = 0 "
            "ORDER BY updated_at DESC LIMIT ?",
        ),
        "pending_tasks": _rows(
            conn,
            "SELECT id, title, priority, due_date, due_at, status FROM tasks "
            "WHERE status IN ('todo','in_progress') "
            "ORDER BY due_date IS NULL, due_date, due_at IS NULL, due_at, "
            "CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, id LIMIT ?",
        ),
        "upcoming_reminders": _rows(
            conn,
            "SELECT id, title, remind_at, task_id FROM reminders WHERE delivered = 0 "
            "AND remind_at >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "ORDER BY remind_at LIMIT ?",
        ),
        "recent_documents": _rows(
            conn,
            "SELECT id, title, status, created_at FROM knowledge_documents "
            "ORDER BY created_at DESC LIMIT ?",
        ),
        "recent_agent_activity": _rows(
            conn,
            "SELECT id, instruction, status, created_at FROM agent_executions "
            "ORDER BY created_at DESC LIMIT ?",
        ),
        "recent_activity": activity.recent(conn, limit=8),
        "memories": {
            "total": conn.execute("SELECT COUNT(*) FROM memories WHERE status != 'outdated'").fetchone()[0],
            "awaiting_review": conn.execute(
                "SELECT COUNT(*) FROM memories WHERE status = 'unconfirmed'").fetchone()[0],
        },
    }
