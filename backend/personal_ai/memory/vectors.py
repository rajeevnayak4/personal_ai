"""Embedding storage and in-memory cosine search.

Vectors are stored in the ``embeddings`` table as little-endian float32 BLOBs,
L2-normalised so that a dot product is the cosine similarity. A matrix of all
vectors for the active model is cached in memory and rebuilt after writes;
that is fast up to tens of thousands of memories.
"""

from __future__ import annotations

import sqlite3
import threading

import numpy as np


def pack(vector: list[float]) -> tuple[bytes, int]:
    v = np.asarray(vector, dtype="<f4")
    norm = float(np.linalg.norm(v))
    if norm > 0:
        v = v / norm
    return v.astype("<f4").tobytes(), int(v.shape[0])


def unpack(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4")


class VectorIndex:
    def __init__(self, owner_type: str = "memory"):
        self.owner_type = owner_type
        self._lock = threading.Lock()
        self._cache: tuple[str, list[int], np.ndarray] | None = None

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None

    def put(self, conn: sqlite3.Connection, owner_id: int, model: str, vector: list[float]) -> None:
        blob, dims = pack(vector)
        conn.execute(
            """INSERT INTO embeddings (owner_type, owner_id, model, dimensions, vector) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(owner_type, owner_id, model) DO UPDATE SET vector = excluded.vector,
               dimensions = excluded.dimensions""",
            (self.owner_type, owner_id, model, dims, blob),
        )
        conn.commit()
        self.invalidate()

    def missing(self, conn: sqlite3.Connection, model: str, table: str = "memories") -> list[int]:
        rows = conn.execute(
            f"""SELECT t.id FROM {table} t WHERE NOT EXISTS (
                    SELECT 1 FROM embeddings e WHERE e.owner_type = ? AND e.owner_id = t.id AND e.model = ?)""",
            (self.owner_type, model),
        ).fetchall()
        return [r[0] for r in rows]

    def count(self, conn: sqlite3.Connection, model: str) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM embeddings WHERE owner_type = ? AND model = ?", (self.owner_type, model)
        ).fetchone()[0]

    def _matrix(self, conn: sqlite3.Connection, model: str) -> tuple[list[int], np.ndarray]:
        with self._lock:
            if self._cache and self._cache[0] == model:
                return self._cache[1], self._cache[2]
            rows = conn.execute(
                "SELECT owner_id, vector FROM embeddings WHERE owner_type = ? AND model = ?",
                (self.owner_type, model),
            ).fetchall()
            ids = [r[0] for r in rows]
            mat = np.vstack([unpack(r[1]) for r in rows]) if rows else np.zeros((0, 1), dtype="<f4")
            self._cache = (model, ids, mat)
            return ids, mat

    def search(self, conn: sqlite3.Connection, model: str, query: list[float], k: int = 10,
               allowed: set[int] | None = None) -> list[tuple[int, float]]:
        """Top-k ``(owner_id, cosine)`` pairs, best first."""
        ids, mat = self._matrix(conn, model)
        if not ids:
            return []
        q = unpack(pack(query)[0])
        if q.shape[0] != mat.shape[1]:
            return []  # vectors from a different model size; reindex pending
        scores = mat @ q
        order = np.argsort(-scores)
        out = []
        for i in order:
            if allowed is not None and ids[i] not in allowed:
                continue
            out.append((ids[i], float(scores[i])))
            if len(out) >= k:
                break
        return out
