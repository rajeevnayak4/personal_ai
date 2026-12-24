from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ...core import activity
from ...core.profile import ProfileUpdate, get_profile, upsert_profile
from ..deps import get_db

router = APIRouter(tags=["profile"])


@router.get("/profile")
def read_profile(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Returns ``{"profile": null}`` until the user completes first-run setup."""
    return {"profile": get_profile(conn)}


@router.put("/profile")
def write_profile(body: ProfileUpdate, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    existed = get_profile(conn) is not None
    profile = upsert_profile(conn, body)
    activity.log(conn, "profile", "updated" if existed else "created")
    return {"profile": profile}
