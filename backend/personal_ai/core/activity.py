"""Application activity log, stored in the ``activity_logs`` table."""

from __future__ import annotations

import json
import sqlite3
from typing import Any


def log(
    conn: sqlite3.Connection,
    category: str,
    action: str,
    detail: dict[str, Any] | None = None,
    level: str = "info",
) -> None:
    conn.execute(
        "INSERT INTO activity_logs (level, category, action, detail) VALUES (?, ?, ?, ?)",
        (level, category, action, json.dumps(detail) if detail is not None else None),
    )
    conn.commit()


def recent(conn: sqlite3.Connection, limit: int = 50, category: str | None = None) -> list[dict]:
    sql = "SELECT id, timestamp, level, category, action, detail FROM activity_logs"
    params: list[Any] = []
    if category:
        sql += " WHERE category = ?"
        params.append(category)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [
        {**dict(r), "detail": json.loads(r["detail"]) if r["detail"] else None}
        for r in rows
    ]
