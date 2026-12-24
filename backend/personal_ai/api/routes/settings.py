from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import ValidationError

from ...core import activity
from ...core.settings import AppSettings, get_settings, update_settings
from ..deps import get_db

router = APIRouter(tags=["settings"])


@router.get("/settings")
def read_settings(conn: sqlite3.Connection = Depends(get_db)) -> AppSettings:
    return get_settings(conn)


@router.patch("/settings")
def patch_settings(request: Request, body: dict[str, Any] = Body(...),
                   conn: sqlite3.Connection = Depends(get_db)) -> AppSettings:
    try:
        settings, changes = update_settings(conn, body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=[
            {"loc": e["loc"], "msg": f"{'.'.join(map(str, e['loc']))}: {e['msg']}"} for e in exc.errors()
        ]) from exc
    if changes:
        activity.log(conn, "settings", "changed", {"keys": sorted(changes)})
    if "embedding_model" in changes and hasattr(request.app.state, "memory_worker"):
        request.app.state.memory.forget_model_check()
        request.app.state.memory_worker.reindex()
    return settings
