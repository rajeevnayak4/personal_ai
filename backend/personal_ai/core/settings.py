"""Typed application settings persisted as JSON values in ``app_settings``."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AppSettings(BaseModel):
    """Every user-configurable setting with its default.

    Adding a field here is all that is needed to add a new setting.
    """

    model_config = ConfigDict(extra="forbid")

    # Appearance
    theme: Literal["light", "dark", "system"] = "system"
    accent_color: str = Field(default="#4f6bed", pattern=r"^#[0-9a-fA-F]{6}$")

    # Privacy. The internet research module (Phase 7) is off unless enabled.
    internet_research_enabled: bool = False

    # Local AI
    chat_model: str | None = Field(default=None, max_length=200)
    temperature: float = Field(default=0.7, ge=0, le=2)
    context_length: int = Field(default=4096, ge=1024, le=32768)
    keep_alive_minutes: int = Field(default=10, ge=0, le=120)
    thinking_enabled: bool = False
    custom_instructions: str = Field(default="", max_length=2000)
    ollama_autostart: bool = True

    # Memory
    memory_enabled: bool = True          # use memories when answering
    memory_auto_extract: bool = True     # learn new (unconfirmed) memories from chats
    embedding_model: str | None = Field(default="nomic-embed-text", max_length=200)
    knowledge_in_chat: bool = True       # search the Knowledge Base when answering

    # Tasks and reminders
    notifications_enabled: bool = True   # show reminders as macOS notifications
    default_reminder_time: str = Field(default="09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    date_order: Literal["dmy", "mdy"] = "dmy"  # how 3/4 is read: 3 April (dmy) or March 4 (mdy)

    # Agents and automation. "auto" runs routine actions of that kind inside approved
    # folders without asking; "ask" asks every time; "off" refuses them. Sensitive and
    # dangerous actions always ask, whatever these say.
    agent_model: str | None = Field(default="qwen2.5-coder:7b", max_length=200)
    perm_read: Literal["auto", "ask", "off"] = "auto"
    perm_write: Literal["auto", "ask", "off"] = "auto"
    perm_execute: Literal["auto", "ask", "off"] = "auto"
    perm_transmit: Literal["ask", "off"] = "ask"   # network use by agent steps always asks (or is off)
    perm_control: Literal["trust", "ask", "off"] = "trust"  # apps: ask once per app (trust), every time, or never
    agent_save_memory: bool = True       # offer each run's outcome as an unconfirmed memory


def get_settings(conn: sqlite3.Connection) -> AppSettings:
    stored = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM app_settings")}
    known = {k: v for k, v in stored.items() if k in AppSettings.model_fields}
    return AppSettings(**known)


def update_settings(conn: sqlite3.Connection, patch: dict[str, Any]) -> tuple[AppSettings, dict]:
    """Validate ``patch`` merged over current settings, then store the changed keys.

    Raises ``pydantic.ValidationError`` for unknown keys or invalid values.
    """
    current = get_settings(conn)
    merged = AppSettings.model_validate({**current.model_dump(), **patch})
    changes = {k: getattr(merged, k) for k in patch}
    for key, value in changes.items():
        conn.execute(
            """INSERT INTO app_settings (key, value) VALUES (?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value,
               updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
            (key, json.dumps(value)),
        )
    conn.commit()
    return merged, changes
