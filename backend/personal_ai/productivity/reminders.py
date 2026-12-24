"""Firing reminders.

A background thread checks every few seconds for reminders that are due and
turns each into a notification. The desktop app collects pending
notifications and shows them in macOS Notification Centre. Reminders that
fell due while the app wasn't running are delivered on the next start,
marked as missed.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

from ..core import activity, clock
from ..database import connect

log = logging.getLogger("personal_ai.reminders")

LATE = timedelta(minutes=10)  # later than this counts as missed


def _fmt(dt: datetime) -> str:
    today = clock.now().date()
    t = dt.strftime("%-I:%M %p").lower().replace(":00 ", " ")
    if dt.date() == today:
        return t
    if dt.date() == today - timedelta(days=1):
        return f"yesterday {t}"
    return f"{dt.strftime('%a %-d %b')} {t}"


def fire_due(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """Turns due reminders into notifications. Returns the notifications created."""
    now = now or clock.now()
    rows = conn.execute(
        """SELECT r.id, r.remind_at, r.task_id, t.title, t.status, t.due_at, t.due_date
           FROM reminders r LEFT JOIN tasks t ON t.id = r.task_id
           WHERE r.delivered = 0 AND r.remind_at <= ? ORDER BY r.remind_at""",
        (clock.to_utc_iso(now),),
    ).fetchall()
    created = []
    for r in rows:
        if r["task_id"] is None or r["status"] not in ("todo", "in_progress"):
            conn.execute("UPDATE reminders SET delivered = 1, dismissed = 1, fired_at = ? WHERE id = ?",
                         (clock.to_utc_iso(now), r["id"]))
            continue
        at = clock.parse_iso(r["remind_at"])
        if now - at > LATE:
            body = f"Missed reminder from {_fmt(at)} (the app wasn't running)."
        elif r["due_at"]:
            due = clock.parse_iso(r["due_at"])
            body = "Due now" if abs((due - at).total_seconds()) < 60 else f"Due {_fmt(due)}"
        elif r["due_date"]:
            body = "Due today" if r["due_date"] == now.date().isoformat() else f"Due {r['due_date']}"
        else:
            body = "Reminder"
        cur = conn.execute("INSERT INTO notifications (kind, title, body, reminder_id, task_id) VALUES (?, ?, ?, ?, ?)",
                           ("reminder", r["title"], body, r["id"], r["task_id"]))
        conn.execute("UPDATE reminders SET delivered = 1, fired_at = ? WHERE id = ?", (clock.to_utc_iso(now), r["id"]))
        created.append({"id": cur.lastrowid, "title": r["title"], "body": body, "task_id": r["task_id"]})
    if rows:
        conn.commit()
    if created:
        activity.log(conn, "tasks", "reminders_fired", {"count": len(created)})
    return created


def pending_notifications(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, kind, title, body, task_id, created_at FROM notifications WHERE shown_at IS NULL ORDER BY id")]


def mark_shown(conn: sqlite3.Connection, ids: list[int]) -> None:
    if ids:
        conn.execute(f"UPDATE notifications SET shown_at = ? WHERE id IN ({','.join('?' * len(ids))})",
                     [clock.utc_now_iso(), *ids])
        conn.commit()


def attention(conn: sqlite3.Connection) -> list[dict]:
    """Reminders that went off and haven't been dealt with (snooze, done or dismiss)."""
    rows = conn.execute(
        """SELECT r.id, r.remind_at, r.fired_at, r.task_id, t.title, t.due_date, t.due_at, t.priority
           FROM reminders r JOIN tasks t ON t.id = r.task_id
           WHERE r.delivered = 1 AND r.dismissed = 0 AND t.status IN ('todo','in_progress')
           ORDER BY r.remind_at DESC LIMIT 50""").fetchall()
    return [dict(r) for r in rows]


def upcoming(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        """SELECT r.id, r.remind_at, r.task_id, t.title FROM reminders r JOIN tasks t ON t.id = r.task_id
           WHERE r.delivered = 0 ORDER BY r.remind_at LIMIT ?""", (limit,)).fetchall()
    return [dict(r) for r in rows]


def snooze(conn: sqlite3.Connection, reminder_id: int, until: datetime) -> dict:
    if not conn.execute("SELECT 1 FROM reminders WHERE id = ?", (reminder_id,)).fetchone():
        raise KeyError(reminder_id)
    conn.execute("UPDATE reminders SET remind_at = ?, delivered = 0, dismissed = 0, fired_at = NULL WHERE id = ?",
                 (clock.to_utc_iso(until), reminder_id))
    conn.commit()
    return dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone())


def dismiss(conn: sqlite3.Connection, reminder_id: int) -> None:
    if not conn.execute("SELECT 1 FROM reminders WHERE id = ?", (reminder_id,)).fetchone():
        raise KeyError(reminder_id)
    conn.execute("UPDATE reminders SET dismissed = 1, delivered = 1 WHERE id = ?", (reminder_id,))
    conn.commit()


class ReminderScheduler:
    def __init__(self, db_path: Path, interval: float = 5.0):
        self.db_path = db_path
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="reminders")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None

    def check(self) -> list[dict]:
        conn = connect(self.db_path)
        try:
            return fire_due(conn)
        finally:
            conn.close()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:  # keep the scheduler alive
                log.exception("Reminder check failed")
            self._stop.wait(self.interval)
