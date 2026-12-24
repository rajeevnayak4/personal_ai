"""Projects (with linked tasks and progress) and goals (task-based or numeric, with history)."""

from __future__ import annotations

import sqlite3
from datetime import date

from ..core import clock
from . import tasks as task_store

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
PROJECT_STATUSES = ("active", "paused", "completed", "archived")
GOAL_STATUSES = ("active", "achieved", "abandoned")


class PlanningError(ValueError):
    pass


def _check_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise PlanningError("Dates look like 2027-03-14") from exc


def _progress(conn: sqlite3.Connection, column: str, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    today = clock.now().date().isoformat()
    rows = conn.execute(
        f"""SELECT {column} AS owner,
                   SUM(status != 'cancelled') AS total,
                   SUM(status = 'done') AS done,
                   SUM(status IN ('todo','in_progress') AND due_date IS NOT NULL AND due_date < ?) AS overdue,
                   MIN(CASE WHEN status IN ('todo','in_progress') THEN due_date END) AS next_due
            FROM tasks WHERE {column} IN ({marks}) GROUP BY {column}""", [today, *ids]).fetchall()
    out = {}
    for r in rows:
        total, done = r["total"] or 0, r["done"] or 0
        out[r["owner"]] = {"total": total, "done": done, "open": total - done, "overdue": r["overdue"] or 0,
                           "next_due": r["next_due"], "percent": round(100 * done / total) if total else 0}
    return out


EMPTY = {"total": 0, "done": 0, "open": 0, "overdue": 0, "next_due": None, "percent": 0}


# ---- projects ---------------------------------------------------------------------
def list_projects(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, description, status, priority, target_date, created_at, updated_at FROM projects"
        + ("" if include_archived else " WHERE status != 'archived'")
        + " ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 WHEN 'completed' THEN 2 ELSE 3 END, "
          "CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, name").fetchall()
    projects = [dict(r) for r in rows]
    prog = _progress(conn, "project_id", [p["id"] for p in projects])
    goals = {r[0]: r[1] for r in conn.execute(
        "SELECT project_id, COUNT(*) FROM goals WHERE project_id IS NOT NULL GROUP BY project_id")}
    for p in projects:
        p["progress"] = prog.get(p["id"], EMPTY)
        p["goal_count"] = goals.get(p["id"], 0)
    return projects


def get_project(conn: sqlite3.Connection, project_id: int) -> dict | None:
    row = conn.execute("SELECT id, name, description, status, priority, target_date, created_at, updated_at "
                       "FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        return None
    p = dict(row)
    p["progress"] = _progress(conn, "project_id", [project_id]).get(project_id, EMPTY)
    return p


def project_detail(conn: sqlite3.Connection, project_id: int) -> dict:
    p = get_project(conn, project_id)
    if not p:
        raise KeyError(project_id)
    return {**p, "tasks": task_store.list_tasks(conn, "all", project_id=project_id),
            "goals": list_goals(conn, project_id=project_id)}


def _project_fields(fields: dict) -> dict:
    out = {}
    if "name" in fields:
        name = " ".join(str(fields["name"] or "").split())
        if not 1 <= len(name) <= 120:
            raise PlanningError("A project needs a name (up to 120 characters)")
        out["name"] = name
    if "description" in fields:
        out["description"] = (fields["description"] or "").strip()[:4000] or None
    if "status" in fields:
        if fields["status"] not in PROJECT_STATUSES:
            raise PlanningError("Unknown project status")
        out["status"] = fields["status"]
    if "priority" in fields:
        if fields["priority"] not in task_store.PRIORITIES:
            raise PlanningError("Priority is none, low, medium or high")
        out["priority"] = fields["priority"]
    if "target_date" in fields:
        out["target_date"] = _check_date(fields["target_date"])
    return out


def create_project(conn: sqlite3.Connection, fields: dict) -> dict:
    data = _project_fields(fields)
    if "name" not in data:
        raise PlanningError("A project needs a name")
    if conn.execute("SELECT 1 FROM projects WHERE lower(name) = lower(?) AND status != 'archived'",
                    (data["name"],)).fetchone():
        raise PlanningError(f"There is already a project called “{data['name']}”")
    cols = list(data)
    cur = conn.execute(f"INSERT INTO projects ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       [data[c] for c in cols])
    conn.commit()
    return get_project(conn, cur.lastrowid)  # type: ignore[arg-type,return-value]


def update_project(conn: sqlite3.Connection, project_id: int, fields: dict) -> dict:
    if not get_project(conn, project_id):
        raise KeyError(project_id)
    data = _project_fields(fields)
    if "name" in data and conn.execute(
            "SELECT 1 FROM projects WHERE lower(name) = lower(?) AND id != ? AND status != 'archived'",
            (data["name"], project_id)).fetchone():
        raise PlanningError(f"There is already a project called “{data['name']}”")
    if data:
        sets = ", ".join(f"{k} = ?" for k in data)
        conn.execute(f"UPDATE projects SET {sets}, updated_at = {NOW} WHERE id = ?", [*data.values(), project_id])
        conn.commit()
    return get_project(conn, project_id)  # type: ignore[return-value]


def delete_project(conn: sqlite3.Connection, project_id: int, delete_tasks: bool = False) -> dict:
    if not get_project(conn, project_id):
        raise KeyError(project_id)
    removed = 0
    if delete_tasks:
        removed = conn.execute("DELETE FROM tasks WHERE project_id = ?", (project_id,)).rowcount
    conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))  # remaining tasks/goals keep, unlinked
    conn.commit()
    return {"deleted_tasks": removed}


def project_by_name(conn: sqlite3.Connection, name: str) -> dict:
    """An existing active project with this name, or a new one."""
    row = conn.execute("SELECT id FROM projects WHERE lower(name) = lower(?) AND status != 'archived'",
                       (name.strip(),)).fetchone()
    return get_project(conn, row[0]) if row else create_project(conn, {"name": name})  # type: ignore[return-value]


# ---- goals ------------------------------------------------------------------------
def _goal_row(conn: sqlite3.Connection, r: sqlite3.Row, prog: dict[int, dict]) -> dict:
    g = dict(r)
    if g["kind"] == "numeric":
        target = g["target_value"] or 0
        g["progress"] = {"current": g["current_value"], "target": target,
                         "percent": max(0, min(100, round(100 * g["current_value"] / target))) if target else 0}
        g["reached"] = bool(target) and g["current_value"] >= target
    else:
        p = prog.get(g["id"], EMPTY)
        g["progress"] = {**p}
        g["reached"] = p["total"] > 0 and p["done"] == p["total"]
    return g


GOAL_COLUMNS = ("g.id, g.title, g.notes, g.kind, g.target_value, g.current_value, g.unit, g.target_date, g.status, "
                "g.project_id, p.name AS project_name, g.created_at, g.updated_at")


def list_goals(conn: sqlite3.Connection, project_id: int | None = None, include_closed: bool = True) -> list[dict]:
    sql = f"SELECT {GOAL_COLUMNS} FROM goals g LEFT JOIN projects p ON p.id = g.project_id"
    where, args = [], []
    if project_id is not None:
        where.append("g.project_id = ?")
        args.append(project_id)
    if not include_closed:
        where.append("g.status = 'active'")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY g.status != 'active', g.target_date IS NULL, g.target_date, g.id"
    rows = conn.execute(sql, args).fetchall()
    prog = _progress(conn, "goal_id", [r["id"] for r in rows])
    return [_goal_row(conn, r, prog) for r in rows]


def get_goal(conn: sqlite3.Connection, goal_id: int) -> dict | None:
    r = conn.execute(f"SELECT {GOAL_COLUMNS} FROM goals g LEFT JOIN projects p ON p.id = g.project_id "
                     "WHERE g.id = ?", (goal_id,)).fetchone()
    if not r:
        return None
    return _goal_row(conn, r, _progress(conn, "goal_id", [goal_id]))


def goal_detail(conn: sqlite3.Connection, goal_id: int) -> dict:
    g = get_goal(conn, goal_id)
    if not g:
        raise KeyError(goal_id)
    history = [dict(r) for r in conn.execute(
        "SELECT id, value, note, created_at FROM goal_progress WHERE goal_id = ? ORDER BY created_at, id", (goal_id,))]
    return {**g, "history": history, "tasks": task_store.list_tasks(conn, "all", goal_id=goal_id)}


def _goal_fields(conn: sqlite3.Connection, fields: dict) -> dict:
    out = {}
    if "title" in fields:
        title = " ".join(str(fields["title"] or "").split())
        if not 1 <= len(title) <= 200:
            raise PlanningError("A goal needs a title (up to 200 characters)")
        out["title"] = title
    if "notes" in fields:
        out["notes"] = (fields["notes"] or "").strip()[:4000] or None
    if "kind" in fields:
        if fields["kind"] not in ("tasks", "numeric"):
            raise PlanningError("A goal is measured by its tasks or by a number")
        out["kind"] = fields["kind"]
    if "target_value" in fields:
        v = fields["target_value"]
        if v is not None and (not isinstance(v, (int, float)) or v <= 0):
            raise PlanningError("The target must be a positive number")
        out["target_value"] = v
    if "unit" in fields:
        out["unit"] = (fields["unit"] or "").strip()[:30] or None
    if "target_date" in fields:
        out["target_date"] = _check_date(fields["target_date"])
    if "status" in fields:
        if fields["status"] not in GOAL_STATUSES:
            raise PlanningError("Unknown goal status")
        out["status"] = fields["status"]
    if "project_id" in fields:
        v = fields["project_id"]
        if v is not None and not conn.execute("SELECT 1 FROM projects WHERE id = ?", (v,)).fetchone():
            raise PlanningError("Project not found")
        out["project_id"] = v
    return out


def create_goal(conn: sqlite3.Connection, fields: dict) -> dict:
    data = _goal_fields(conn, {"kind": "tasks", **fields})
    if "title" not in data:
        raise PlanningError("A goal needs a title")
    if data["kind"] == "numeric" and not data.get("target_value"):
        raise PlanningError("A numeric goal needs a target, e.g. 10 (km) or 5000 (dollars)")
    cols = list(data)
    cur = conn.execute(f"INSERT INTO goals ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       [data[c] for c in cols])
    conn.commit()
    return get_goal(conn, cur.lastrowid)  # type: ignore[arg-type,return-value]


def update_goal(conn: sqlite3.Connection, goal_id: int, fields: dict) -> dict:
    goal = get_goal(conn, goal_id)
    if not goal:
        raise KeyError(goal_id)
    data = _goal_fields(conn, fields)
    if data.get("kind", goal["kind"]) == "numeric" and not data.get("target_value", goal["target_value"]):
        raise PlanningError("A numeric goal needs a target")
    if data:
        sets = ", ".join(f"{k} = ?" for k in data)
        conn.execute(f"UPDATE goals SET {sets}, updated_at = {NOW} WHERE id = ?", [*data.values(), goal_id])
        conn.commit()
    return get_goal(conn, goal_id)  # type: ignore[return-value]


def record_progress(conn: sqlite3.Connection, goal_id: int, value: float | None = None, add: float | None = None,
                    note: str | None = None) -> dict:
    """Sets (``value``) or adds to (``add``) a numeric goal, keeping each step as history."""
    goal = get_goal(conn, goal_id)
    if not goal:
        raise KeyError(goal_id)
    if goal["kind"] != "numeric":
        raise PlanningError("This goal is measured by its tasks; complete tasks to make progress")
    if (value is None) == (add is None):
        raise PlanningError("Give either a new value or an amount to add")
    new = value if value is not None else goal["current_value"] + add  # type: ignore[operator]
    if new < 0:
        raise PlanningError("Progress can't be negative")
    conn.execute("INSERT INTO goal_progress (goal_id, value, note) VALUES (?, ?, ?)",
                 (goal_id, new, (note or "").strip()[:300] or None))
    conn.execute(f"UPDATE goals SET current_value = ?, updated_at = {NOW} WHERE id = ?", (new, goal_id))
    conn.commit()
    return goal_detail(conn, goal_id)


def delete_goal(conn: sqlite3.Connection, goal_id: int) -> None:
    if not get_goal(conn, goal_id):
        raise KeyError(goal_id)
    conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
    conn.commit()
