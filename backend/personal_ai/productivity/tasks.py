"""Tasks: storage, views, completion (with repetition) and reminders."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, time, timedelta
from typing import Any

from ..core import clock
from ..core.settings import get_settings
from . import recurrence
from .parser import Parsed, parse

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
PRIORITIES = ("none", "low", "medium", "high")
STATUSES = ("todo", "in_progress", "done", "cancelled")
OPEN = ("todo", "in_progress")
PRIORITY_WEIGHT = {"high": 3, "medium": 2, "low": 1, "none": 0}
COLUMNS = ("t.id, t.title, t.notes, t.status, t.priority, t.due_date, t.due_at, t.recurrence, t.project_id, "
           "t.goal_id, t.estimate_minutes, t.source, t.previous_id, t.completed_at, t.created_at, t.updated_at, "
           "p.name AS project_name, g.title AS goal_title")
FROM = "FROM tasks t LEFT JOIN projects p ON p.id = t.project_id LEFT JOIN goals g ON g.id = t.goal_id"


class TaskError(ValueError):
    pass


def _hhmm(value: str | None) -> time | None:
    if not value:
        return None
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value)
    if not m:
        raise TaskError("Times look like 09:30")
    return time(int(m.group(1)), int(m.group(2)))


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise TaskError("Dates look like 2027-03-14") from exc


def default_time(conn: sqlite3.Connection) -> time:
    return _hhmm(get_settings(conn).default_reminder_time) or time(9)


def _decorate(conn: sqlite3.Connection, rows: list[sqlite3.Row], today: date | None = None) -> list[dict]:
    today = today or clock.now().date()
    tasks = [dict(r) for r in rows]
    if not tasks:
        return []
    ids = [t["id"] for t in tasks]
    marks = ",".join("?" * len(ids))
    reminders: dict[int, list[dict]] = {}
    for r in conn.execute(f"SELECT id, task_id, remind_at, delivered, dismissed, fired_at FROM reminders "
                          f"WHERE task_id IN ({marks}) ORDER BY remind_at", ids):
        reminders.setdefault(r["task_id"], []).append(
            {"id": r["id"], "remind_at": r["remind_at"], "delivered": bool(r["delivered"]),
             "dismissed": bool(r["dismissed"]), "fired_at": r["fired_at"]})
    for t in tasks:
        local = clock.parse_iso(t["due_at"]) if t["due_at"] else None
        t["due_time"] = local.strftime("%H:%M") if local else None
        t["recurrence_text"] = recurrence.describe(t["recurrence"])
        t["reminders"] = reminders.get(t["id"], [])
        due = date.fromisoformat(t["due_date"]) if t["due_date"] else None
        open_ = t["status"] in OPEN
        if local is not None:
            t["overdue"] = open_ and local < clock.now()
        else:
            t["overdue"] = open_ and due is not None and due < today
        t["score"] = score(t, today)
    return tasks


def score(t: dict, today: date) -> int:
    """How much a task needs attention: priority plus closeness of its due date."""
    s = PRIORITY_WEIGHT.get(t["priority"], 0)
    if t["due_date"]:
        days = (date.fromisoformat(t["due_date"]) - today).days
        s += 4 if days < 0 else 3 if days == 0 else 2 if days == 1 else 1 if days <= 7 else 0
    return s


def get(conn: sqlite3.Connection, task_id: int) -> dict | None:
    rows = conn.execute(f"SELECT {COLUMNS} {FROM} WHERE t.id = ?", (task_id,)).fetchall()
    out = _decorate(conn, rows)
    return out[0] if out else None


def list_tasks(conn: sqlite3.Connection, view: str = "open", project_id: int | None = None,
               goal_id: int | None = None, q: str | None = None, start: date | None = None,
               end: date | None = None, limit: int = 500) -> list[dict]:
    today = clock.now().date()
    where, args = [], []
    if view == "today":
        where.append("t.status IN ('todo','in_progress') AND t.due_date IS NOT NULL AND t.due_date <= ?")
        args.append(today.isoformat())
    elif view == "upcoming":
        where.append("t.status IN ('todo','in_progress') AND t.due_date > ?")
        args.append(today.isoformat())
    elif view == "someday":
        where.append("t.status IN ('todo','in_progress') AND t.due_date IS NULL")
    elif view == "done":
        where.append("t.status IN ('done','cancelled')")
    elif view == "all":
        pass
    else:  # open
        where.append("t.status IN ('todo','in_progress')")
    if project_id is not None:
        where.append("t.project_id = ?")
        args.append(project_id)
    if goal_id is not None:
        where.append("t.goal_id = ?")
        args.append(goal_id)
    if q:
        where.append("(t.title LIKE ? OR t.notes LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    if start:
        where.append("t.due_date >= ?")
        args.append(start.isoformat())
    if end:
        where.append("t.due_date <= ?")
        args.append(end.isoformat())
    order = ("t.completed_at DESC, t.id DESC" if view == "done"
             else "t.due_date IS NULL, t.due_date, t.due_at IS NULL, t.due_at, t.id")
    sql = f"SELECT {COLUMNS} {FROM}" + (f" WHERE {' AND '.join(where)}" if where else "") + f" ORDER BY {order} LIMIT ?"
    return _decorate(conn, conn.execute(sql, [*args, limit]).fetchall(), today)


def next_up(conn: sqlite3.Connection, limit: int = 5) -> list[dict]:
    tasks = list_tasks(conn, "open")
    tasks.sort(key=lambda t: (-t["score"], t["due_date"] or "9999", t["id"]))
    return [t for t in tasks if t["score"] > 0][:limit]


# ---- writing ------------------------------------------------------------------
def _validate(conn: sqlite3.Connection, fields: dict) -> dict:
    out: dict[str, Any] = {}
    if "title" in fields:
        title = " ".join(str(fields["title"] or "").split())
        if not 1 <= len(title) <= 300:
            raise TaskError("A task needs a title (up to 300 characters)")
        out["title"] = title
    if "notes" in fields:
        out["notes"] = (fields["notes"] or "").strip()[:5000] or None
    if "priority" in fields:
        if fields["priority"] not in PRIORITIES:
            raise TaskError("Priority is none, low, medium or high")
        out["priority"] = fields["priority"]
    if "status" in fields:
        if fields["status"] not in STATUSES:
            raise TaskError("Unknown status")
        out["status"] = fields["status"]
    if "recurrence" in fields:
        rule = fields["recurrence"] or None
        if not recurrence.valid(rule):
            raise TaskError("Unsupported repeat rule")
        out["recurrence"] = rule
    if "estimate_minutes" in fields:
        v = fields["estimate_minutes"]
        if v is not None and not (isinstance(v, int) and 1 <= v <= 24 * 60):
            raise TaskError("Estimates are 1–1440 minutes")
        out["estimate_minutes"] = v
    for key, table in (("project_id", "projects"), ("goal_id", "goals")):
        if key in fields:
            v = fields[key]
            if v is not None and not conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (v,)).fetchone():
                raise TaskError(f"{table[:-1].title()} not found")
            out[key] = v
    if "due_date" in fields or "due_time" in fields:
        d = _date(fields.get("due_date"))
        tm = _hhmm(fields.get("due_time"))
        if tm and not d:
            raise TaskError("A time needs a date")
        out["due_date"] = d.isoformat() if d else None
        out["due_at"] = clock.to_utc_iso(datetime.combine(d, tm, tzinfo=clock.local_tz())) if d and tm else None
    if out.get("recurrence") and "due_date" in out and not out["due_date"]:
        raise TaskError("A repeating task needs a first date")
    return out


def create(conn: sqlite3.Connection, fields: dict, reminders: list[str] | None = None, source: str = "manual") -> dict:
    data = _validate(conn, {"priority": "none", **fields})
    if "title" not in data:
        raise TaskError("A task needs a title")
    data["source"] = source if source in ("manual", "typed", "chat") else "manual"
    cols = list(data)
    cur = conn.execute(f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       [data[c] for c in cols])
    task_id = cur.lastrowid
    for at in reminders or []:
        add_reminder(conn, task_id, at, commit=False)
    conn.commit()
    return get(conn, task_id)  # type: ignore[arg-type,return-value]


def update(conn: sqlite3.Connection, task_id: int, fields: dict) -> dict:
    task = get(conn, task_id)
    if not task:
        raise KeyError(task_id)
    if ("due_date" in fields) != ("due_time" in fields):
        # Changing only one half keeps the other.
        fields = {"due_date": task["due_date"], "due_time": task["due_time"], **fields}
    data = _validate(conn, fields)
    if "recurrence" not in data and task["recurrence"] and data.get("due_date", task["due_date"]) is None:
        raise TaskError("A repeating task needs a first date")
    if data.get("status") in ("done", "cancelled") and task["status"] in OPEN:
        data["completed_at"] = clock.utc_now_iso()
    elif data.get("status") in OPEN:
        data["completed_at"] = None
    if data:
        sets = ", ".join(f"{k} = ?" for k in data)
        conn.execute(f"UPDATE tasks SET {sets}, updated_at = {NOW} WHERE id = ?", [*data.values(), task_id])
        if "due_date" in data or "due_at" in data:
            _shift_reminders(conn, task, data)
        conn.commit()
    return get(conn, task_id)  # type: ignore[return-value]


def _due_dt(task: dict, fallback: time) -> datetime | None:
    if task.get("due_at"):
        return clock.parse_iso(task["due_at"])
    if task.get("due_date"):
        return datetime.combine(date.fromisoformat(task["due_date"]), fallback, tzinfo=clock.local_tz())
    return None


def _shift_reminders(conn: sqlite3.Connection, old: dict, new: dict) -> None:
    """Moving a task moves its pending reminders by the same amount."""
    fallback = default_time(conn)
    before = _due_dt(old, fallback)
    after = _due_dt({**old, **new}, fallback)
    if not before or not after or before == after:
        return
    delta = after - before
    for r in old["reminders"]:
        if not r["delivered"]:
            at = clock.parse_iso(r["remind_at"]) + delta
            conn.execute("UPDATE reminders SET remind_at = ? WHERE id = ?", (clock.to_utc_iso(at), r["id"]))


def complete(conn: sqlite3.Connection, task_id: int) -> dict:
    """Marks a task done. A repeating task gets its next occurrence (with its reminders)."""
    task = get(conn, task_id)
    if not task:
        raise KeyError(task_id)
    if task["status"] not in OPEN:
        return {"task": task, "next": None}
    conn.execute(f"UPDATE tasks SET status = 'done', completed_at = {NOW}, updated_at = {NOW} WHERE id = ?",
                 (task_id,))
    # Reminders for a finished task are no longer needed.
    conn.execute("UPDATE reminders SET delivered = 1, dismissed = 1 WHERE task_id = ? AND delivered = 0", (task_id,))
    nxt = None
    if task["recurrence"] and task["due_date"]:
        now = clock.now()
        due = date.fromisoformat(task["due_date"])
        at = _hhmm(task["due_time"])
        new_date = recurrence.following(task["recurrence"], due, at, now)
        fields = {k: task[k] for k in ("title", "notes", "priority", "recurrence", "project_id", "goal_id",
                                       "estimate_minutes")}
        fields.update(due_date=new_date.isoformat(), due_time=task["due_time"])
        data = _validate(conn, fields)
        data.update(source=task["source"], previous_id=task_id)
        cols = list(data)
        cur = conn.execute(f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                           [data[c] for c in cols])
        old_due = _due_dt(task, default_time(conn))
        new_due = _due_dt({"due_at": data["due_at"], "due_date": data["due_date"]}, default_time(conn))
        for r in task["reminders"]:
            offset = clock.parse_iso(r["remind_at"]) - old_due  # e.g. "30 minutes before"
            add_reminder(conn, cur.lastrowid, clock.to_utc_iso(new_due + offset), commit=False)
        nxt = cur.lastrowid
    conn.commit()
    return {"task": get(conn, task_id), "next": get(conn, nxt) if nxt else None}


def reopen(conn: sqlite3.Connection, task_id: int) -> dict:
    return update(conn, task_id, {"status": "todo"})


def delete(conn: sqlite3.Connection, task_id: int) -> None:
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()


# ---- reminders ------------------------------------------------------------------
def add_reminder(conn: sqlite3.Connection, task_id: int, remind_at: str, commit: bool = True) -> dict:
    title = conn.execute("SELECT title FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not title:
        raise TaskError("Task not found")
    try:
        at = clock.parse_iso(remind_at)
    except ValueError as exc:
        raise TaskError("Reminder times look like 2027-03-14T09:00") from exc
    cur = conn.execute("INSERT INTO reminders (title, remind_at, task_id) VALUES (?, ?, ?)",
                       (title[0], clock.to_utc_iso(at), task_id))
    if commit:
        conn.commit()
    return dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone())


def delete_reminder(conn: sqlite3.Connection, reminder_id: int) -> bool:
    cur = conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
    conn.commit()
    return cur.rowcount > 0


# ---- natural language -------------------------------------------------------------
def preview(conn: sqlite3.Connection, text: str, now: datetime | None = None) -> dict:
    """What a typed task would become, ready to send to ``create`` unchanged."""
    settings = get_settings(conn)
    now = now or clock.now()
    p: Parsed = parse(text, now, default_time(conn), day_first=settings.date_order == "dmy")
    project = None
    if p.project:
        row = conn.execute("SELECT id, name FROM projects WHERE lower(name) = lower(?) AND status != 'archived'",
                           (p.project,)).fetchone()
        project = {"id": row["id"], "name": row["name"], "new": False} if row else {"id": None, "name": p.project.title(),
                                                                                     "new": True}
    task = {
        "title": p.title, "priority": p.priority,
        "due_date": p.due_date.isoformat() if p.due_date else None,
        "due_time": p.due_time.strftime("%H:%M") if p.due_time else None,
        "recurrence": p.recurrence, "estimate_minutes": p.estimate_minutes,
        "project_id": project["id"] if project else None,
    }
    return {
        "task": task,
        "reminders": [clock.to_utc_iso(p.reminder_at)] if p.reminder_at else [],
        "recurrence_text": p.recurrence_text,
        "project": project,
        "matched": p.matched,
        "warnings": p.warnings,
        "intent": "reminder" if p.remind else "task",
    }


CHAT_INTENT = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:remind me|set a reminder|don'?t let me forget|"
                         r"add (?:a )?(?:task|to-?do)|add .{1,80} to my (?:to-?do|task) list|todo:|task:)\b", re.I)


def chat_suggestion(conn: sqlite3.Connection, text: str) -> dict | None:
    """A task the user seems to be asking for in chat (only offered; never created by itself)."""
    if not CHAT_INTENT.match(text) or len(text) > 400:
        return None
    clean = re.sub(r"^\s*(?:please\s+)?add\s+(.{1,80}?)\s+to my (?:to-?do|task) list\b", r"add a task \1", text,
                   flags=re.I)
    return preview(conn, clean)


def agenda_text(conn: sqlite3.Connection, limit: int = 12) -> str:
    """A compact list of what's due, for the chat model when the user asks about their plans."""
    today = clock.now().date()
    tasks = list_tasks(conn, "open", end=today + timedelta(days=7))
    undated = [t for t in next_up(conn, 10) if not t["due_date"]][:3]
    lines = []
    for t in (tasks + undated)[:limit]:
        when = "no date"
        if t["due_date"]:
            d = date.fromisoformat(t["due_date"])
            label = "today" if d == today else "tomorrow" if d == today + timedelta(days=1) else d.strftime("%a %-d %b")
            when = f"{'OVERDUE, was ' if t['overdue'] else ''}{label}{' ' + t['due_time'] if t['due_time'] else ''}"
        extra = [f"priority {t['priority']}"] if t["priority"] != "none" else []
        if t["project_name"]:
            extra.append(f"project {t['project_name']}")
        if t["recurrence_text"]:
            extra.append(t["recurrence_text"])
        lines.append(f"- {t['title']} ({when}{'; ' + '; '.join(extra) if extra else ''})")
    if not lines:
        return "The user has no open tasks due in the next 7 days."
    return "The user's open tasks for the next 7 days (from their task list):\n" + "\n".join(lines)
