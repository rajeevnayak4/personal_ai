from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from ...config import Config
from ...core import activity
from ...database import maintenance
from ..deps import get_config, get_db

router = APIRouter(prefix="/database", tags=["database"])


@router.get("/health")
def db_health(conn: sqlite3.Connection = Depends(get_db), config: Config = Depends(get_config)) -> dict:
    return maintenance.health(conn, config.db_path)


@router.get("/backups")
def backups(config: Config = Depends(get_config)) -> list[dict]:
    return maintenance.list_backups(config.backups_dir)


@router.post("/backups", status_code=201)
def make_backup(conn: sqlite3.Connection = Depends(get_db), config: Config = Depends(get_config)) -> dict:
    try:
        backup = maintenance.create_backup(conn, config.backups_dir)
    except Exception as exc:
        activity.log(conn, "database", "backup_failed", {"error": str(exc)}, level="error")
        raise HTTPException(status_code=500, detail=f"Backup failed: {exc}") from exc
    activity.log(conn, "database", "backup_created", {"filename": backup["filename"]})
    return backup
