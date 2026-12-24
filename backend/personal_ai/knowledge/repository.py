"""Persistence for the document library."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from ..memory.safety import STOPWORDS

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
CATEGORIES = ("personal", "work", "study", "finance", "health", "legal", "technical", "reference", "other")
COLUMNS = ("id, title, original_name, file_path, file_type, mime_type, sha256, size_bytes, category, "
           "category_source, summary, status, error, page_count, char_count, chunk_count, near_duplicate_of, "
           "near_duplicate_score, created_at, updated_at")


def _doc(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row else None


def get(conn: sqlite3.Connection, doc_id: int) -> dict | None:
    return _doc(conn.execute(f"SELECT {COLUMNS} FROM knowledge_documents WHERE id = ?", (doc_id,)).fetchone())


def get_many(conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT {COLUMNS} FROM knowledge_documents WHERE id IN ({marks})", ids).fetchall()
    return {r["id"]: dict(r) for r in rows}


def by_sha(conn: sqlite3.Connection, sha: str) -> dict | None:
    return _doc(conn.execute(f"SELECT {COLUMNS} FROM knowledge_documents WHERE sha256 = ?", (sha,)).fetchone())


def list_documents(conn: sqlite3.Connection, category: str | None = None, limit: int = 500) -> list[dict]:
    sql = f"SELECT {COLUMNS} FROM knowledge_documents"
    args: list[Any] = []
    if category:
        sql += " WHERE category = ?"
        args.append(category)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    args.append(limit)
    return [dict(r) for r in conn.execute(sql, args)]


def insert(conn: sqlite3.Connection, **fields: Any) -> dict:
    keys = list(fields)
    cur = conn.execute(
        f"INSERT INTO knowledge_documents ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
        [fields[k] for k in keys],
    )
    conn.commit()
    return get(conn, cur.lastrowid)  # type: ignore[arg-type,return-value]


def update(conn: sqlite3.Connection, doc_id: int, **fields: Any) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE knowledge_documents SET {sets}, updated_at = {NOW} WHERE id = ?",
                 [*fields.values(), doc_id])
    conn.commit()


def delete(conn: sqlite3.Connection, doc_id: int) -> None:
    conn.execute("DELETE FROM knowledge_documents WHERE id = ?", (doc_id,))
    conn.commit()


def replace_chunks(conn: sqlite3.Connection, doc_id: int, chunks: list) -> None:
    with conn:
        conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
        conn.executemany(
            "INSERT INTO document_chunks (document_id, chunk_index, content, page, location, token_count) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(doc_id, i, c.content, c.page, c.location, max(1, len(c.content) // 4)) for i, c in enumerate(chunks)],
        )


def chunks(conn: sqlite3.Connection, doc_id: int, offset: int = 0, limit: int = 1000) -> list[dict]:
    rows = conn.execute(
        "SELECT id, document_id, chunk_index, content, page, location FROM document_chunks "
        "WHERE document_id = ? ORDER BY chunk_index LIMIT ? OFFSET ?", (doc_id, limit, offset),
    ).fetchall()
    return [dict(r) for r in rows]


def chunks_by_id(conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, document_id, chunk_index, content, page, location FROM document_chunks WHERE id IN ({marks})",
        ids,
    ).fetchall()
    return {r["id"]: dict(r) for r in rows}


def chunk_ids(conn: sqlite3.Connection, doc_ids: list[int] | None = None) -> set[int]:
    if doc_ids is None:
        return {r[0] for r in conn.execute("SELECT id FROM document_chunks")}
    if not doc_ids:
        return set()
    marks = ",".join("?" * len(doc_ids))
    return {r[0] for r in conn.execute(f"SELECT id FROM document_chunks WHERE document_id IN ({marks})", doc_ids)}


def missing_embeddings(conn: sqlite3.Connection, model: str, doc_id: int | None = None) -> list[int]:
    sql = """SELECT c.id FROM document_chunks c WHERE NOT EXISTS (
                 SELECT 1 FROM embeddings e WHERE e.owner_type = 'chunk' AND e.owner_id = c.id AND e.model = ?)"""
    args: list[Any] = [model]
    if doc_id is not None:
        sql += " AND c.document_id = ?"
        args.append(doc_id)
    return [r[0] for r in conn.execute(sql + " ORDER BY c.id", args)]


def embedded_counts(conn: sqlite3.Connection, model: str | None) -> dict[int, int]:
    if not model:
        return {}
    rows = conn.execute(
        """SELECT c.document_id, COUNT(*) FROM document_chunks c JOIN embeddings e
           ON e.owner_type = 'chunk' AND e.owner_id = c.id AND e.model = ? GROUP BY c.document_id""", (model,),
    ).fetchall()
    return {r[0]: r[1] for r in rows}


def fts_query(text: str) -> str | None:
    """Meaningful words of a question as an FTS5 OR-query (stopwords dropped)."""
    words = [w for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS and len(w) > 1][:16]
    if not words:
        return None
    return " OR ".join(f'"{w}"*' for w in dict.fromkeys(words))


def keyword_search(conn: sqlite3.Connection, text: str, limit: int = 30,
                   doc_ids: list[int] | None = None) -> list[tuple[int, float]]:
    q = fts_query(text)
    if not q:
        return []
    sql = """WITH hits AS MATERIALIZED (
                 SELECT rowid AS id, bm25(chunks_fts) AS rank FROM chunks_fts WHERE chunks_fts MATCH ?
             )
             SELECT h.id, h.rank FROM hits h JOIN document_chunks c ON c.id = h.id"""
    args: list[Any] = [q]
    if doc_ids is not None:
        if not doc_ids:
            return []
        sql += f" WHERE c.document_id IN ({','.join('?' * len(doc_ids))})"
        args += doc_ids
    sql += " ORDER BY h.rank LIMIT ?"
    args.append(limit)
    return [(r[0], float(r[1])) for r in conn.execute(sql, args)]


def fingerprints(conn: sqlite3.Connection, exclude: int) -> list[tuple[int, list[int]]]:
    rows = conn.execute(
        "SELECT id, fingerprint FROM knowledge_documents WHERE fingerprint IS NOT NULL AND id != ?", (exclude,),
    ).fetchall()
    return [(r[0], json.loads(r[1])) for r in rows]


def stats(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0), COALESCE(SUM(chunk_count), 0) FROM knowledge_documents"
    ).fetchone()
    by_status = {s: 0 for s in ("pending", "indexing", "indexed", "failed")}
    for r in conn.execute("SELECT status, COUNT(*) FROM knowledge_documents GROUP BY status"):
        by_status[r[0]] = r[1]
    by_category = {r[0] or "uncategorised": r[1] for r in conn.execute(
        "SELECT category, COUNT(*) FROM knowledge_documents GROUP BY category")}
    return {"documents": row[0], "bytes": row[1], "chunks": row[2], "by_status": by_status,
            "by_category": by_category}


# ---- conversation focus -------------------------------------------------
def focus(conn: sqlite3.Connection, conv_id: int) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT document_id FROM conversation_documents WHERE conversation_id = ? ORDER BY document_id", (conv_id,))]


def set_focus(conn: sqlite3.Connection, conv_id: int, doc_ids: list[int]) -> None:
    with conn:
        conn.execute("DELETE FROM conversation_documents WHERE conversation_id = ?", (conv_id,))
        conn.executemany("INSERT OR IGNORE INTO conversation_documents (conversation_id, document_id) VALUES (?, ?)",
                         [(conv_id, d) for d in doc_ids])
