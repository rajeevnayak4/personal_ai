"""Daily, weekly and monthly planning.

``agenda`` gathers what's due, overdue, unscheduled and done for a period.
``PlanWriter`` asks the chat model to turn that list into a short plan; it is
told to use only the listed tasks, and the plan is saved for the user to edit.
"""

from __future__ import annotations

import calendar
import sqlite3
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from ..core import clock
from ..core.settings import get_settings
from ..database import connect
from . import projects as proj
from . import tasks as task_store

PERIODS = ("day", "week", "month")
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


def period_range(period: str, day: date) -> tuple[date, date]:
    if period == "day":
        return day, day
    if period == "week":
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    if period == "month":
        return day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])
    raise ValueError(period)


def get_plan(conn: sqlite3.Connection, period: str, start: date) -> dict | None:
    r = conn.execute("SELECT * FROM plans WHERE period = ? AND start_date = ?", (period, start.isoformat())).fetchone()
    return dict(r) if r else None


def save_plan(conn: sqlite3.Connection, period: str, start: date, focus: str | None = None,
              content: str | None = None, model: str | None = None) -> dict:
    existing = get_plan(conn, period, start)
    if existing is None:
        conn.execute("INSERT INTO plans (period, start_date, focus, content, model) VALUES (?, ?, ?, ?, ?)",
                     (period, start.isoformat(), (focus or "")[:4000], (content or "")[:50_000], model))
    else:
        fields = {}
        if focus is not None:
            fields["focus"] = focus[:4000]
        if content is not None:
            fields["content"] = content[:50_000]
        if model is not None:
            fields["model"] = model
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE plans SET {sets}, updated_at = {NOW} WHERE id = ?", [*fields.values(), existing["id"]])
    conn.commit()
    return get_plan(conn, period, start)  # type: ignore[return-value]


def agenda(conn: sqlite3.Connection, period: str, day: date) -> dict:
    start, end = period_range(period, day)
    today = clock.now().date()
    in_range = task_store.list_tasks(conn, "all", start=start, end=end)
    open_in_range = [t for t in in_range if t["status"] in task_store.OPEN]
    done = [dict(r) for r in conn.execute(
        """SELECT id, title, completed_at, project_id FROM tasks WHERE status = 'done'
           AND completed_at >= ? AND completed_at < ? ORDER BY completed_at""",
        (clock.to_utc_iso(clock.parse_iso(start.isoformat() + "T00:00:00")),
         clock.to_utc_iso(clock.parse_iso((end + timedelta(days=1)).isoformat() + "T00:00:00"))))]
    # Overdue from before this period; tasks due inside it are listed under their own day.
    overdue = [t for t in task_store.list_tasks(conn, "today")
               if t["overdue"] and t["due_date"] and t["due_date"] < start.isoformat()] if start <= today else []
    unscheduled = [t for t in task_store.list_tasks(conn, "someday") if t["priority"] in ("high", "medium")][:10]
    days = []
    d = start
    while d <= end:
        iso = d.isoformat()
        days.append({"date": iso, "tasks": [t for t in in_range if t["due_date"] == iso]})
        d += timedelta(days=1)
    goals = [g for g in proj.list_goals(conn, include_closed=False)
             if g["target_date"] and start.isoformat() <= g["target_date"] <= end.isoformat()]
    projects = [p for p in proj.list_projects(conn)
                if p["status"] == "active" and p["target_date"] and start.isoformat() <= p["target_date"] <= end.isoformat()]
    minutes = sum(t["estimate_minutes"] or 0 for t in open_in_range)
    return {
        "period": period, "start": start.isoformat(), "end": end.isoformat(), "today": today.isoformat(),
        "days": days, "overdue": overdue, "unscheduled": unscheduled, "completed": done,
        "goals_due": goals, "projects_due": projects,
        "stats": {"open": len(open_in_range), "done": len([t for t in in_range if t["status"] == "done"]),
                  "completed_in_period": len(done), "overdue": len(overdue), "estimated_minutes": minutes},
        "plan": get_plan(conn, period, start),
    }


def agenda_for_model(a: dict) -> str:
    def line(t: dict) -> str:
        bits = [t["due_date"] or "no date"]
        if t.get("due_time"):
            bits.append(t["due_time"])
        if t["priority"] != "none":
            bits.append(f"{t['priority']} priority")
        if t.get("estimate_minutes"):
            bits.append(f"about {t['estimate_minutes']} min")
        if t.get("project_name"):
            bits.append(f"project: {t['project_name']}")
        if t.get("recurrence_text"):
            bits.append(t["recurrence_text"])
        if t["status"] == "done":
            bits.append("already done")
        return f"- {t['title']} ({', '.join(bits)})"

    parts = []
    if a["overdue"]:
        parts.append("OVERDUE:\n" + "\n".join(line(t) for t in a["overdue"]))
    for d in a["days"]:
        if d["tasks"]:
            label = date.fromisoformat(d["date"]).strftime("%A %-d %B")
            parts.append(f"{label}:\n" + "\n".join(line(t) for t in d["tasks"]))
    if a["unscheduled"]:
        parts.append("IMPORTANT BUT NOT SCHEDULED:\n" + "\n".join(line(t) for t in a["unscheduled"]))
    if a["goals_due"]:
        parts.append("GOALS WITH A TARGET DATE IN THIS PERIOD:\n" + "\n".join(
            f"- {g['title']} (target {g['target_date']}, {g['progress']['percent']}% done)" for g in a["goals_due"]))
    if a["projects_due"]:
        parts.append("PROJECTS DUE IN THIS PERIOD:\n" + "\n".join(
            f"- {p['name']} (due {p['target_date']}, {p['progress']['percent']}% of tasks done)" for p in a["projects_due"]))
    return "\n\n".join(parts) or "(no tasks in this period)"


PLAN_SYSTEM = """You help the user plan their {period_label}. You get their real task list.
Rules:
- Use ONLY the tasks, goals and projects listed. Never invent tasks, meetings, appointments or deadlines.
- Keep fixed times exactly as given. {day_rule}
- Put overdue and high-priority items first, and say plainly if there is more than fits.
- You may suggest splitting a big task into steps, marked as a suggestion.
- Write short Markdown: a one-line overview, then the plan. No introduction, no closing remarks."""
DAY_RULE = "Suggest rough time blocks around the fixed-time tasks, between 8 am and 6 pm unless the tasks say otherwise."
WEEK_RULE = "Group the work by day."
MONTH_RULE = "Group the work by week and name the main milestones."


class PlanWriter:
    def __init__(self, provider: AIProvider, db_path: Path):
        self.provider = provider
        self.db_path = db_path

    async def write(self, period: str, day: date, focus: str, model: str) -> AsyncIterator[dict]:
        conn = connect(self.db_path)
        try:
            a = agenda(conn, period, day)
            start = date.fromisoformat(a["start"])
            label = {"day": f"day ({start.strftime('%A %-d %B')})",
                     "week": f"week ({start.strftime('%-d %B')} to {date.fromisoformat(a['end']).strftime('%-d %B')})",
                     "month": f"month ({start.strftime('%B %Y')})"}[period]
            rule = {"day": DAY_RULE, "week": WEEK_RULE, "month": MONTH_RULE}[period]
            user = (f"Today is {clock.now().strftime('%A %-d %B %Y, %H:%M')}.\n\nMY TASKS:\n{agenda_for_model(a)}"
                    + (f"\n\nWHAT I WANT TO FOCUS ON:\n{focus.strip()}" if focus.strip() else ""))
            settings = get_settings(conn)
            yield {"type": "start", "model": model, "tasks": sum(len(d["tasks"]) for d in a["days"]) + len(a["overdue"])}
            parts: list[str] = []
            try:
                async for chunk in self.provider.chat_stream(model, [
                    ChatMessage("system", PLAN_SYSTEM.format(period_label=label, day_rule=rule)),
                    ChatMessage("user", user),
                ], GenerationOptions(temperature=min(settings.temperature, 0.4),
                                     context_length=max(settings.context_length, 4096),
                                     keep_alive=f"{settings.keep_alive_minutes}m", max_tokens=900)):
                    if chunk.content:
                        parts.append(chunk.content)
                        yield {"type": "token", "content": chunk.content}
            except ProviderError as exc:
                yield {"type": "error", "detail": str(exc)}
                return
            content = "".join(parts).strip()
            if not content:
                yield {"type": "error", "detail": "The model returned an empty plan. Try again."}
                return
            plan = save_plan(conn, period, start, focus=focus, content=content, model=model)
            yield {"type": "done", "plan": plan}
        finally:
            conn.close()
