"""Database health checks and backups."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .connection import connect
from .migrations import current_version

# Tables whose row counts are reported in the health check.
REPORTED_TABLES = (
    "users", "app_settings", "activity_logs", "conversations", "messages",
    "memories", "knowledge_documents", "document_chunks", "embeddings",
    "projects", "tasks", "reminders", "agent_executions", "approval_requests",
)


def health(conn: sqlite3.Connection, db_path: Path) -> dict:
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in REPORTED_TABLES}
    size = sum(
        p.stat().st_size
        for p in (db_path, db_path.with_name(db_path.name + "-wal"))
        if p.exists()
    )
    return {
        "integrity": integrity,
        "ok": integrity == "ok",
        "schema_version": current_version(conn),
        "size_bytes": size,
        "path": str(db_path),
        "row_counts": counts,
    }


def create_backup(conn: sqlite3.Connection, backups_dir: Path) -> dict:
    """Write a consistent snapshot using SQLite's online backup API."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = backups_dir / f"personal_ai-{stamp}.db"
    dest = connect(target)
    try:
        conn.backup(dest)
        check = dest.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dest.close()
    if check != "ok":
        target.unlink(missing_ok=True)
        raise RuntimeError(f"Backup failed integrity check: {check}")
    return _describe(target)


def list_backups(backups_dir: Path) -> list[dict]:
    if not backups_dir.exists():
        return []
    files = sorted(backups_dir.glob("personal_ai-*.db"), reverse=True)
    return [_describe(p) for p in files]


def _describe(path: Path) -> dict:
    st = path.stat()
    return {
        "filename": path.name,
        "path": str(path),
        "size_bytes": st.st_size,
        "created_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
    }
