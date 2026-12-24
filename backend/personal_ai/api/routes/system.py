from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query

from ... import __version__
from ...config import Config
from ...core import activity
from ...core.system import system_status
from ..deps import get_config, get_db

router = APIRouter(tags=["system"])


@router.get("/health")
def health(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "version": __version__}


@router.get("/system/status")
def status(config: Config = Depends(get_config)) -> dict:
    return system_status(config.data_dir)


@router.get("/activity")
def list_activity(
    limit: int = Query(50, ge=1, le=500),
    category: str | None = None,
    conn: sqlite3.Connection = Depends(get_db),
) -> list[dict]:
    return activity.recent(conn, limit=limit, category=category)
