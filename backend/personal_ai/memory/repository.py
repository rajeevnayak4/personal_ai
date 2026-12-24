"""Memory persistence."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

CATEGORIES = ("personal", "conversational", "knowledge")
STATUSES = ("confirmed", "unconfirmed", "outdated")
TOPICS = (
    "identity", "education", "work", "skill", "interest", "goal", "preference", "relationship", "health",
    "finance", "location", "decision", "plan", "task", "event", "project", "instruction", "note", "other",
)
CONVERSATIONAL_TOPICS = {"decision", "plan", "task", "event", "project", "instruction"}

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
COLUMNS = (
    "id, category, content, source, confidence, status, supersedes_id, is_sensitive, topic, "
    "source_conversation_id, source_message_id, event_date, last_used_at, use_count, created_at, updated_at"
)


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d["is_sensitive"] = bool(d["is_sensitive"])
    return d


def normalize(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def get(conn: sqlite3.Connection, memory_id: int) -> dict | None:
    return _row(conn.execute(f"SELECT {COLUMNS} FROM memories WHERE id = ?", (memory_id,)).fetchone())


def get_many(conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT {COLUMNS} FROM memories WHERE id IN ({marks})", ids).fetchall()
    return {r["id"]: _row(r) for r in rows}  # type: ignore[misc]


def list_memories(
    conn: sqlite3.Connection, category: str | None = None, status: str | None = None,
    include_outdated: bool = False, limit: int = 500,
) -> list[dict]:
    where, params = [], []
    if category:
        where.append("category = ?")
        params.append(category)
    if status:
        where.append("status = ?")
        params.append(status)
    elif not include_outdated:
        where.append("status != 'outdated'")
    sql = f"SELECT {COLUMNS} FROM memories"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
    params.append(limit)
    return [_row(r) for r in conn.execute(sql, params).fetchall()]  # type: ignore[misc]


def keyword_search(conn: sqlite3.Connection, text: str, limit: int = 20) -> list[tuple[int, float]]:
    words = re.findall(r"\w+", text)[:12]
    if not words:
        return []
    q = " OR ".join(f'"{w}"*' for w in words)
    rows = conn.execute(
        "SELECT rowid, bm25(memories_fts) FROM memories_fts WHERE memories_fts MATCH ? ORDER BY 2 LIMIT ?",
        (q, limit),
    ).fetchall()
    return [(r[0], float(r[1])) for r in rows]


def find_exact(conn: sqlite3.Connection, content: str) -> dict | None:
    target = normalize(content)
    for r in conn.execute(f"SELECT {COLUMNS} FROM memories WHERE status != 'outdated'"):
        if normalize(r["content"]) == target:
            return _row(r)
    return None


def insert(conn: sqlite3.Connection, **fields: Any) -> dict:
    keys = list(fields)
    cur = conn.execute(
        f"INSERT INTO memories ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
        [fields[k] for k in keys],
    )
    conn.commit()
    return get(conn, cur.lastrowid)  # type: ignore[return-value]


def update(conn: sqlite3.Connection, memory_id: int, **fields: Any) -> dict | None:
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE memories SET {sets}, updated_at = {NOW} WHERE id = ?", [*fields.values(), memory_id])
        conn.commit()
    return get(conn, memory_id)


def delete(conn: sqlite3.Connection, memory_id: int) -> bool:
    cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
    conn.commit()
    return cur.rowcount > 0


def mark_used(conn: sqlite3.Connection, ids: list[int]) -> None:
    if ids:
        conn.executemany(
            f"UPDATE memories SET use_count = use_count + 1, last_used_at = {NOW} WHERE id = ?",
            [(i,) for i in ids],
        )
        conn.commit()


def link(conn: sqlite3.Connection, a: int, b: int, relation: str, score: float | None = None) -> None:
    if a == b:
        return
    conn.execute(
        "INSERT OR REPLACE INTO memory_links (memory_id, related_id, relation, score) VALUES (?, ?, ?, ?)",
        (a, b, relation, score),
    )
    conn.commit()


def links(conn: sqlite3.Connection, memory_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT related_id AS other, relation, score, 'out' AS direction FROM memory_links WHERE memory_id = ?
           UNION ALL
           SELECT memory_id AS other, relation, score, 'in' AS direction FROM memory_links WHERE related_id = ?""",
        (memory_id, memory_id),
    ).fetchall()
    return [dict(r) for r in rows]


def history(conn: sqlite3.Connection, memory_id: int) -> list[dict]:
    """Older versions this memory replaced, newest first."""
    out, seen = [], {memory_id}
    cur = get(conn, memory_id)
    while cur and cur["supersedes_id"] and cur["supersedes_id"] not in seen:
        seen.add(cur["supersedes_id"])
        cur = get(conn, cur["supersedes_id"])
        if cur:
            out.append(cur)
    return out


def replaced_by(conn: sqlite3.Connection, memory_id: int) -> list[dict]:
    rows = conn.execute(f"SELECT {COLUMNS} FROM memories WHERE supersedes_id = ?", (memory_id,)).fetchall()
    return [_row(r) for r in rows]  # type: ignore[misc]


def stats(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT category, status, COUNT(*) FROM memories GROUP BY category, status").fetchall()
    by_cat = {c: 0 for c in CATEGORIES}
    by_status = {s: 0 for s in STATUSES}
    for cat, status, n in rows:
        by_status[status] += n
        if status != "outdated":
            by_cat[cat] += n
    return {"by_category": by_cat, "by_status": by_status, "total": sum(by_status.values())}
