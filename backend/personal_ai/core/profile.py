"""The single local user's profile.

Only what the user enters is stored; nothing personal is hardcoded.
"""

from __future__ import annotations

import sqlite3

from pydantic import BaseModel, ConfigDict, field_validator

USER_ID = 1  # one local user per installation


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str

    @field_validator("display_name")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = " ".join(v.split())
        if not 1 <= len(v) <= 80:
            raise ValueError("Name must be between 1 and 80 characters")
        return v


def get_profile(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT display_name, created_at, updated_at FROM users WHERE id = ?", (USER_ID,)
    ).fetchone()
    return dict(row) if row else None


def upsert_profile(conn: sqlite3.Connection, update: ProfileUpdate) -> dict:
    conn.execute(
        """INSERT INTO users (id, display_name) VALUES (?, ?)
           ON CONFLICT(id) DO UPDATE SET display_name = excluded.display_name,
           updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
        (USER_ID, update.display_name),
    )
    conn.commit()
    return get_profile(conn)  # type: ignore[return-value]
