"""Forward-only SQL migrations.

Each migration is a file named ``NNNN_description.sql`` in this directory.
Applied versions are recorded in ``schema_migrations``; each file runs once,
inside a transaction, in numeric order.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent
_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


def _discover() -> list[tuple[int, str, Path]]:
    found = []
    for path in MIGRATIONS_DIR.glob("*.sql"):
        m = _NAME.match(path.name)
        if not m:
            raise RuntimeError(f"Badly named migration file: {path.name}")
        found.append((int(m.group(1)), m.group(2), path))
    found.sort()
    versions = [v for v, _, _ in found]
    if len(versions) != len(set(versions)):
        raise RuntimeError("Duplicate migration version numbers")
    return found


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
               version    INTEGER PRIMARY KEY,
               name       TEXT NOT NULL,
               applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
           )"""
    )


def current_version(conn: sqlite3.Connection) -> int:
    _ensure_table(conn)
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0])


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """Apply all pending migrations. Returns the versions applied."""
    _ensure_table(conn)
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    newly_applied = []
    for version, name, path in _discover():
        if version in applied:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            # executescript() commits implicitly, so wrap explicitly to keep
            # each migration atomic.
            conn.executescript(
                f"BEGIN;\n{sql}\n"
                f"INSERT INTO schema_migrations (version, name) VALUES ({version}, '{name}');\n"
                "COMMIT;"
            )
        except Exception:
            conn.rollback()
            raise
        newly_applied.append(version)
    return newly_applied
