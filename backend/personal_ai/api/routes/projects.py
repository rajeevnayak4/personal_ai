"""Projects and goals."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ...core import activity
from ...productivity import projects as proj
from ..deps import get_db

router = APIRouter(tags=["projects"])

Priority = Literal["none", "low", "medium", "high"]


class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    priority: Priority = "none"
    target_date: str | None = None


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    description: str | None = None
    status: Literal["active", "paused", "completed", "archived"] | None = None
    priority: Priority | None = None
    target_date: str | None = None


class GoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    notes: str | None = None
    kind: Literal["tasks", "numeric"] = "tasks"
    target_value: float | None = None
    unit: str | None = None
    target_date: str | None = None
    project_id: int | None = None


class GoalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    notes: str | None = None
    kind: Literal["tasks", "numeric"] | None = None
    target_value: float | None = None
    unit: str | None = None
    target_date: str | None = None
    status: Literal["active", "achieved", "abandoned"] | None = None
    project_id: int | None = None


class ProgressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: float | None = None
    add: float | None = None
    note: str | None = Field(default=None, max_length=300)


def _run(fn):
    try:
        return fn()
    except KeyError as exc:
        raise HTTPException(404, "Not found") from exc
    except proj.PlanningError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects")
def list_projects(include_archived: bool = False, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return proj.list_projects(conn, include_archived)


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    p = _run(lambda: proj.create_project(conn, body.model_dump()))
    activity.log(conn, "projects", "project_created", {"id": p["id"]})
    return p


@router.get("/projects/{project_id}")
def get_project(project_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return _run(lambda: proj.project_detail(conn, project_id))


@router.patch("/projects/{project_id}")
def update_project(project_id: int, body: ProjectPatch, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return _run(lambda: proj.update_project(conn, project_id, body.model_dump(exclude_unset=True)))


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, delete_tasks: bool = False, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    result = _run(lambda: proj.delete_project(conn, project_id, delete_tasks))
    activity.log(conn, "projects", "project_deleted", {"id": project_id, **result})
    return result


@router.get("/goals")
def list_goals(conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return proj.list_goals(conn)


@router.post("/goals", status_code=201)
def create_goal(body: GoalIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    g = _run(lambda: proj.create_goal(conn, body.model_dump()))
    activity.log(conn, "projects", "goal_created", {"id": g["id"], "kind": g["kind"]})
    return g


@router.get("/goals/{goal_id}")
def get_goal(goal_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return _run(lambda: proj.goal_detail(conn, goal_id))


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: int, body: GoalPatch, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    g = _run(lambda: proj.update_goal(conn, goal_id, body.model_dump(exclude_unset=True)))
    if body.status == "achieved":
        activity.log(conn, "projects", "goal_achieved", {"id": goal_id})
    return g


@router.post("/goals/{goal_id}/progress")
def record_progress(goal_id: int, body: ProgressIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return _run(lambda: proj.record_progress(conn, goal_id, body.value, body.add, body.note))


@router.delete("/goals/{goal_id}", status_code=204)
def delete_goal(goal_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    _run(lambda: proj.delete_goal(conn, goal_id))
