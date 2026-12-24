"""Agent Centre: tasks, approvals, approved folders and trusted apps."""

from __future__ import annotations

import sqlite3
import subprocess
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...agents.service import AgentError, AgentService
from ...ai_engine import ProviderError
from ...automation import desktop, sandbox, tools
from ...core import activity
from ...core.settings import get_settings
from ...permissions import policy as pol
from ..deps import get_db

router = APIRouter(tags=["agents"])


def _agents(request: Request) -> AgentService:
    return request.app.state.agents


def _policy(request: Request, conn: sqlite3.Connection) -> pol.Policy:
    a = _agents(request)
    return a._policy(conn, get_settings(conn))


class RunIn(BaseModel):
    instruction: str = Field(min_length=3, max_length=4000)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "deny"]
    always: bool = False   # also trust this app from now on (only offered for app steps)


class RootIn(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    access: Literal["read", "readwrite"] = "read"
    label: str | None = Field(default=None, max_length=80)


class RootPatch(BaseModel):
    access: Literal["read", "readwrite"] | None = None
    label: str | None = Field(default=None, max_length=80)


class RevealIn(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


@router.get("/agents/status")
def status(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    settings = get_settings(conn)
    a = _agents(request)
    try:
        model = a.model_for(settings)
        model_error = None
    except ProviderError as exc:
        model, model_error = None, str(exc)
    return {"model": model, "preferred_model": settings.agent_model,
            "using_preferred": model == settings.agent_model, "model_error": model_error,
            "sandbox": sandbox.available(), "accessibility": desktop.accessibility_enabled(),
            "workspace": str(a.workspace), "current": a.current,
            "permissions": {k: getattr(settings, f"perm_{k}") for k in ("read", "write", "execute", "transmit", "control")},
            "pending_approvals": conn.execute("SELECT COUNT(*) FROM approval_requests WHERE status = 'pending'").fetchone()[0]}


@router.get("/agents/tools")
def tool_catalog() -> list[dict]:
    return tools.catalog()


@router.get("/agents")
def list_runs(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return _agents(request).list(conn)


@router.post("/agents", status_code=202)
def start_run(body: RunIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        return _agents(request).create(conn, body.instruction)
    except AgentError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/agents/{eid}")
def get_run(eid: int, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    run = _agents(request).get(conn, eid)
    if not run:
        raise HTTPException(404, "Task not found")
    return run


@router.post("/agents/{eid}/cancel")
def cancel_run(eid: int, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        return _agents(request).cancel(conn, eid)
    except KeyError as exc:
        raise HTTPException(404, "Task not found") from exc


@router.delete("/agents/{eid}", status_code=204)
def delete_run(eid: int, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> None:
    if not _agents(request).get(conn, eid):
        raise HTTPException(404, "Task not found")
    try:
        _agents(request).delete(conn, eid)
    except AgentError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/approvals")
def approvals(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return _agents(request).pending_approvals(conn)


@router.post("/approvals/{aid}")
def decide(aid: int, body: DecisionIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        return _agents(request).decide(conn, aid, body.decision, body.always)
    except KeyError as exc:
        raise HTTPException(404, "Approval not found") from exc
    except AgentError as exc:
        raise HTTPException(409, str(exc)) from exc


# ---- approved folders and trusted apps --------------------------------------------
@router.get("/workspace/roots")
def roots(conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return pol.list_roots(conn)


@router.post("/workspace/roots", status_code=201)
def add_root(body: RootIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        r = pol.add_root(conn, _policy(request, conn), body.path, body.access, body.label)
    except pol.PolicyError as exc:
        raise HTTPException(422, str(exc)) from exc
    activity.log(conn, "agents", "folder_approved", {"path": r["path"], "access": r["access"]})
    return r


@router.patch("/workspace/roots/{rid}")
def update_root(rid: int, body: RootPatch, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        return pol.update_root(conn, rid, body.access, body.label, _policy(request, conn))
    except KeyError as exc:
        raise HTTPException(404, "Folder not found") from exc
    except pol.PolicyError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/workspace/roots/{rid}", status_code=204)
def remove_root(rid: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    try:
        pol.remove_root(conn, rid)
    except KeyError as exc:
        raise HTTPException(404, "Folder not found") from exc
    except pol.PolicyError as exc:
        raise HTTPException(422, str(exc)) from exc
    activity.log(conn, "agents", "folder_removed", {"id": rid})


@router.post("/workspace/reveal", status_code=204)
def reveal(body: RevealIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> None:
    """Shows a file in Finder, if it's inside an approved folder."""
    p = _policy(request, conn)
    try:
        path = p.resolve(body.path)
    except pol.PolicyError as exc:
        raise HTTPException(422, str(exc)) from exc
    if p.read(path).risk != "routine" or not path.exists():
        raise HTTPException(403, "Only files inside approved folders can be shown")
    subprocess.run(["/usr/bin/open", "-R", str(path)], timeout=10, check=False)


@router.get("/apps/trusted")
def trusted(conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return desktop.list_trust(conn)


@router.delete("/apps/trusted/{app}", status_code=204)
def untrust(app: str, conn: sqlite3.Connection = Depends(get_db)) -> None:
    desktop.untrust(conn, app)
    activity.log(conn, "agents", "app_untrusted", {"app": app})


@router.post("/apps/accessibility/open", status_code=204)
def open_accessibility() -> None:
    """Opens the Accessibility page of System Settings so the user can turn the permission on."""
    subprocess.run(["/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
                   timeout=10, check=False)
