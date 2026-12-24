"""Tasks, reminders, notifications and planning."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ...ai_engine import ProviderError
from ...core import activity, clock
from ...core.settings import get_settings
from ...database import connect
from ...productivity import planning, projects, reminders
from ...productivity import tasks as store
from ..deps import get_db

router = APIRouter(tags=["tasks"])

Priority = Literal["none", "low", "medium", "high"]


class TaskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    notes: str | None = None
    priority: Priority = "none"
    due_date: str | None = None
    due_time: str | None = None
    recurrence: str | None = None
    project_id: int | None = None
    goal_id: int | None = None
    estimate_minutes: int | None = None
    reminders: list[str] = Field(default_factory=list, max_length=10)
    remind_at_due: bool = False
    new_project: str | None = Field(default=None, max_length=120)  # create this project and link the task
    source: Literal["manual", "typed", "chat"] = "manual"


class TaskPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    notes: str | None = None
    priority: Priority | None = None
    status: Literal["todo", "in_progress", "done", "cancelled"] | None = None
    due_date: str | None = None
    due_time: str | None = None
    recurrence: str | None = None
    project_id: int | None = None
    goal_id: int | None = None
    estimate_minutes: int | None = None


class ParseIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class ReminderIn(BaseModel):
    remind_at: str


class SnoozeIn(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 14)
    until: str | None = None


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period: Literal["day", "week", "month"]
    date: str
    focus: str = Field(default="", max_length=4000)


class PlanPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    focus: str | None = Field(default=None, max_length=4000)
    content: str | None = Field(default=None, max_length=50_000)


def _err(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


def _require(conn: sqlite3.Connection, task_id: int) -> dict:
    task = store.get(conn, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return task


def _day(value: str | None) -> date:
    if not value:
        return clock.now().date()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(422, "Dates look like 2027-03-14") from exc


# ---- tasks ------------------------------------------------------------------------
@router.get("/tasks")
def list_tasks(view: Literal["open", "today", "upcoming", "someday", "done", "all"] = "open",
               project_id: int | None = None, goal_id: int | None = None, q: str | None = Query(None, max_length=200),
               start: str | None = None, end: str | None = None,
               conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return store.list_tasks(conn, view, project_id, goal_id, q, _day(start) if start else None,
                            _day(end) if end else None)


@router.get("/tasks/summary")
def summary(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    today = store.list_tasks(conn, "today")
    return {"today": len([t for t in today if not t["overdue"]]), "overdue": len([t for t in today if t["overdue"]]),
            "next_up": store.next_up(conn), "attention": reminders.attention(conn),
            "upcoming_reminders": reminders.upcoming(conn, 5), "timezone": clock.tz_name()}


@router.post("/tasks/parse")
def parse_task(body: ParseIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """How a typed task would be understood (nothing is saved)."""
    return store.preview(conn, body.text)


@router.post("/tasks", status_code=201)
def create_task(body: TaskIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    fields = body.model_dump(exclude={"reminders", "remind_at_due", "new_project", "source"})
    try:
        if body.new_project and not body.project_id:
            fields["project_id"] = projects.project_by_name(conn, body.new_project)["id"]
        at = list(body.reminders)
        if body.remind_at_due:
            if not body.due_date:
                raise store.TaskError("A reminder needs a date")
            when = datetime.combine(date.fromisoformat(body.due_date),
                                    store._hhmm(body.due_time) or store.default_time(conn), tzinfo=clock.local_tz())
            at.append(clock.to_utc_iso(when))
        task = store.create(conn, fields, at, source=body.source)
    except (store.TaskError, projects.PlanningError, ValueError) as exc:
        raise _err(exc) from exc
    activity.log(conn, "tasks", "task_created", {"id": task["id"], "source": body.source,
                                                 "repeats": bool(task["recurrence"]), "reminders": len(task["reminders"])})
    return task


@router.get("/tasks/{task_id}")
def get_task(task_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return _require(conn, task_id)


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, body: TaskPatch, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    _require(conn, task_id)
    try:
        return store.update(conn, task_id, body.model_dump(exclude_unset=True))
    except store.TaskError as exc:
        raise _err(exc) from exc


@router.post("/tasks/{task_id}/complete")
def complete_task(task_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    _require(conn, task_id)
    result = store.complete(conn, task_id)
    activity.log(conn, "tasks", "task_completed", {"id": task_id, "next": result["next"]["id"] if result["next"] else None})
    return result


@router.post("/tasks/{task_id}/reopen")
def reopen_task(task_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    _require(conn, task_id)
    return store.reopen(conn, task_id)


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    _require(conn, task_id)
    store.delete(conn, task_id)
    activity.log(conn, "tasks", "task_deleted", {"id": task_id})


@router.post("/tasks/{task_id}/reminders", status_code=201)
def add_reminder(task_id: int, body: ReminderIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    _require(conn, task_id)
    try:
        store.add_reminder(conn, task_id, body.remind_at)
    except store.TaskError as exc:
        raise _err(exc) from exc
    return store.get(conn, task_id)  # type: ignore[return-value]


# ---- reminders & notifications -----------------------------------------------------
@router.get("/reminders")
def list_reminders(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return {"upcoming": reminders.upcoming(conn, 50), "attention": reminders.attention(conn)}


@router.delete("/reminders/{reminder_id}", status_code=204)
def delete_reminder(reminder_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    if not store.delete_reminder(conn, reminder_id):
        raise HTTPException(404, "Reminder not found")


@router.post("/reminders/{reminder_id}/snooze")
def snooze(reminder_id: int, body: SnoozeIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    if (body.minutes is None) == (body.until is None):
        raise HTTPException(422, "Give minutes or until")
    try:
        until = clock.now() + timedelta(minutes=body.minutes) if body.minutes else clock.parse_iso(body.until)  # type: ignore[arg-type]
    except ValueError as exc:
        raise _err(exc) from exc
    try:
        return reminders.snooze(conn, reminder_id, until)
    except KeyError as exc:
        raise HTTPException(404, "Reminder not found") from exc


@router.post("/reminders/{reminder_id}/dismiss", status_code=204)
def dismiss(reminder_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    try:
        reminders.dismiss(conn, reminder_id)
    except KeyError as exc:
        raise HTTPException(404, "Reminder not found") from exc


@router.get("/notifications/pending")
def pending(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Polled by the desktop app. Checks for due reminders first, so nothing waits for the timer."""
    reminders.fire_due(conn)
    enabled = get_settings(conn).notifications_enabled
    items = reminders.pending_notifications(conn)
    if not enabled and items:  # keep them in the app, but don't pop up
        reminders.mark_shown(conn, [n["id"] for n in items])
        items = []
    return {"enabled": enabled, "notifications": items}


class ShownIn(BaseModel):
    ids: list[int] = Field(max_length=200)


@router.post("/notifications/shown", status_code=204)
def shown(body: ShownIn, conn: sqlite3.Connection = Depends(get_db)) -> None:
    reminders.mark_shown(conn, body.ids)


# ---- planning ------------------------------------------------------------------------
@router.get("/planning")
def get_planning(period: Literal["day", "week", "month"] = "day", date_: str | None = Query(None, alias="date"),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return planning.agenda(conn, period, _day(date_))


@router.patch("/planning")
def edit_plan(body: PlanPatch, period: Literal["day", "week", "month"] = "day",
              date_: str | None = Query(None, alias="date"), conn: sqlite3.Connection = Depends(get_db)) -> dict:
    start, _ = planning.period_range(period, _day(date_))
    return planning.save_plan(conn, period, start, focus=body.focus, content=body.content)


@router.post("/planning/write")
async def write_plan(body: PlanIn, request: Request) -> StreamingResponse:
    chat = request.app.state.chat
    writer: planning.PlanWriter = request.app.state.planner
    conn = connect(request.app.state.config.db_path)
    try:
        model = chat.resolve_model(None, None, get_settings(conn))
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        conn.close()
    day = _day(body.date)

    async def events():
        chat.writing += 1
        try:
            await asyncio.to_thread(chat.unload_others, model)
            async for ev in writer.write(body.period, day, body.focus, model):
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            chat.writing -= 1

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
