"""Conversation and message persistence."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

DEFAULT_TITLE = "New conversation"
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


def _message(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["metadata"] = json.loads(d["metadata"]) if d.get("metadata") else {}
    return d


def create(conn: sqlite3.Connection, title: str = DEFAULT_TITLE, model: str | None = None) -> dict:
    cur = conn.execute("INSERT INTO conversations (title, model) VALUES (?, ?)", (title, model))
    conn.commit()
    return get(conn, cur.lastrowid)  # type: ignore[return-value]


def get(conn: sqlite3.Connection, conv_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, title, model, summary, archived, created_at, updated_at FROM conversations WHERE id = ?",
        (conv_id,),
    ).fetchone()
    return dict(row) if row else None


def list_recent(conn: sqlite3.Connection, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        f"""SELECT c.id, c.title, c.model, c.updated_at, c.created_at,
                  (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
           FROM conversations c WHERE c.archived = 0
           ORDER BY c.updated_at DESC, c.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def _fts_query(text: str) -> str | None:
    words = re.findall(r"\w+", text, flags=re.UNICODE)
    if not words:
        return None
    # Each word as a quoted prefix term: safe against FTS syntax in user input.
    return " ".join(f'"{w}"*' for w in words[:10])


def search(conn: sqlite3.Connection, text: str, limit: int = 50) -> list[dict]:
    """Conversations whose title or messages match ``text``, with a snippet."""
    q = _fts_query(text)
    if q is None:
        return list_recent(conn, limit)
    rows = conn.execute(
        """WITH fts AS MATERIALIZED (
               SELECT rowid AS mid,
                      snippet(messages_fts, 0, char(2), char(3), '…', 12) AS snippet,
                      bm25(messages_fts) AS rank
               FROM messages_fts WHERE messages_fts MATCH ?
           ), hits AS (
               SELECT m.conversation_id AS cid, fts.snippet, fts.rank
               FROM fts JOIN messages m ON m.id = fts.mid
           ), best AS (
               SELECT cid, snippet, MIN(rank) AS rank FROM hits GROUP BY cid
           )
           SELECT c.id, c.title, c.model, c.updated_at, c.created_at, best.snippet,
                  (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
           FROM conversations c LEFT JOIN best ON best.cid = c.id
           WHERE c.archived = 0 AND (best.cid IS NOT NULL OR c.title LIKE ? ESCAPE '\\')
           ORDER BY (best.cid IS NULL), best.rank, c.updated_at DESC
           LIMIT ?""",
        (q, "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%", limit),
    ).fetchall()
    return [dict(r) for r in rows]


def rename(conn: sqlite3.Connection, conv_id: int, title: str) -> None:
    conn.execute(f"UPDATE conversations SET title = ?, updated_at = {NOW} WHERE id = ?", (title, conv_id))
    conn.commit()


def set_title_if_default(conn: sqlite3.Connection, conv_id: int, title: str) -> bool:
    cur = conn.execute(
        "UPDATE conversations SET title = ? WHERE id = ? AND title = ?", (title, conv_id, DEFAULT_TITLE)
    )
    conn.commit()
    return cur.rowcount > 0


def set_summary(conn: sqlite3.Connection, conv_id: int, summary: str) -> None:
    conn.execute("UPDATE conversations SET summary = ? WHERE id = ?", (summary, conv_id))
    conn.commit()


def touch(conn: sqlite3.Connection, conv_id: int, model: str | None = None) -> None:
    conn.execute(
        f"UPDATE conversations SET updated_at = {NOW}, model = COALESCE(?, model) WHERE id = ?",
        (model, conv_id),
    )
    conn.commit()


def delete(conn: sqlite3.Connection, conv_id: int) -> bool:
    cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
    conn.commit()
    return cur.rowcount > 0


def messages(conn: sqlite3.Connection, conv_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, conversation_id, role, content, model, metadata, created_at FROM messages "
        "WHERE conversation_id = ? ORDER BY id",
        (conv_id,),
    ).fetchall()
    return [_message(r) for r in rows]


def get_message(conn: sqlite3.Connection, message_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, conversation_id, role, content, model, metadata, created_at FROM messages WHERE id = ?",
        (message_id,),
    ).fetchone()
    return _message(row) if row else None


def add_message(
    conn: sqlite3.Connection, conv_id: int, role: str, content: str,
    model: str | None = None, metadata: dict[str, Any] | None = None,
) -> dict:
    cur = conn.execute(
        "INSERT INTO messages (conversation_id, role, content, model, metadata) VALUES (?, ?, ?, ?, ?)",
        (conv_id, role, content, model, json.dumps(metadata) if metadata else None),
    )
    conn.commit()
    return get_message(conn, cur.lastrowid)  # type: ignore[return-value]


def delete_message(conn: sqlite3.Connection, message_id: int) -> None:
    conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
    conn.commit()


def set_metadata(conn: sqlite3.Connection, message_id: int, key: str, value: Any) -> dict | None:
    row = conn.execute("SELECT metadata FROM messages WHERE id = ?", (message_id,)).fetchone()
    if not row:
        return None
    meta = json.loads(row["metadata"]) if row["metadata"] else {}
    meta[key] = value
    conn.execute("UPDATE messages SET metadata = ? WHERE id = ?", (json.dumps(meta), message_id))
    conn.commit()
    return meta
