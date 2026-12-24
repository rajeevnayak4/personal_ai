"""Developer Centre routes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...ai_engine import ProviderError
from ...automation import codebase, sandbox
from ...core import activity
from ...core.settings import get_settings
from ...database import connect
from ...developer.assistant import MODES, DeveloperAssistant
from ...permissions import policy as pol
from ..deps import get_db

router = APIRouter(prefix="/developer", tags=["developer"])


def _policy(request: Request, conn: sqlite3.Connection) -> pol.Policy:
    return request.app.state.agents._policy(conn, get_settings(conn))


def _readable(request: Request, conn: sqlite3.Connection, value: str, want: str = "any") -> tuple[Path, pol.Root]:
    p = _policy(request, conn)
    try:
        path = p.resolve(value)
    except pol.PolicyError as exc:
        raise HTTPException(422, str(exc)) from exc
    a = p.read(path)
    root = p.root_of(path)
    if a.risk != "routine" or root is None:
        raise HTTPException(403, a.reason if a.risk == "blocked" else
                            "Add this folder in the Agent Centre (Approved folders) to use it here.")
    if want == "dir" and not path.is_dir():
        raise HTTPException(404, "Folder not found")
    if want == "file" and not path.is_file():
        raise HTTPException(404, "File not found")
    return path, root


def _assistant(request: Request) -> DeveloperAssistant:
    if not hasattr(request.app.state, "developer"):
        request.app.state.developer = DeveloperAssistant(request.app.state.provider)
    return request.app.state.developer


def _model(request: Request) -> str:
    conn = connect(request.app.state.config.db_path)
    try:
        return request.app.state.agents.model_for(get_settings(conn))
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        conn.close()


def _sse(request: Request, gen):
    chat = request.app.state.chat

    async def events():
        chat.writing += 1
        try:
            async for ev in gen:
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            chat.writing -= 1
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/modes")
def modes() -> dict:
    return MODES


@router.get("/tree")
def tree(request: Request, path: str = Query(..., max_length=1024), conn: sqlite3.Connection = Depends(get_db)) -> dict:
    folder, root = _readable(request, conn, path, "dir")
    return {"path": str(folder), "root": str(root.path), "root_access": root.access, "entries": codebase.tree(root.path, folder)}


@router.get("/file")
def read_file(request: Request, path: str = Query(..., max_length=1024), conn: sqlite3.Connection = Depends(get_db)) -> dict:
    f, root = _readable(request, conn, path, "file")
    size = f.stat().st_size
    if size > 512 * 1024:
        raise HTTPException(413, "This file is larger than 512 KB")
    data = f.read_bytes()
    if b"\x00" in data[:4096]:
        raise HTTPException(415, "This looks like a binary file")
    return {"path": str(f), "relative": str(f.relative_to(root.path)), "language": codebase.language_of(f),
            "content": data.decode("utf-8", "replace"), "size": size, "writable": root.access == "readwrite",
            "sha256": hashlib.sha256(data).hexdigest()}


@router.get("/analysis")
def analysis(request: Request, path: str = Query(..., max_length=1024), conn: sqlite3.Connection = Depends(get_db)) -> dict:
    folder, _ = _readable(request, conn, path, "dir")
    return codebase.analyse(folder)


class AskIn(BaseModel):
    project: str = Field(min_length=1, max_length=1024)
    question: str = Field(min_length=1, max_length=8000)
    mode: Literal["question", "explain", "debug", "refactor", "generate", "review", "sql", "git"] = "question"
    files: list[str] = Field(default_factory=list, max_length=8)
    history: list[dict] = Field(default_factory=list, max_length=20)


@router.post("/ask")
async def ask(body: AskIn, request: Request) -> StreamingResponse:
    conn = connect(request.app.state.config.db_path)
    try:
        root, _ = _readable(request, conn, body.project, "dir")
        files = [_readable(request, conn, f, "file")[0] for f in body.files]
    finally:
        conn.close()
    for f in files:
        if not f.is_relative_to(root):
            raise HTTPException(422, "Files must be inside the project")
    model = _model(request)
    return _sse(request, _assistant(request).ask(model, root, body.question, body.mode, files, body.history))


class ProposeIn(BaseModel):
    project: str = Field(min_length=1, max_length=1024)
    file: str = Field(min_length=1, max_length=1024)
    instruction: str = Field(min_length=3, max_length=4000)


@router.post("/propose")
async def propose(body: ProposeIn, request: Request) -> StreamingResponse:
    conn = connect(request.app.state.config.db_path)
    try:
        root, _ = _readable(request, conn, body.project, "dir")
        f, _ = _readable(request, conn, body.file, "file")
    finally:
        conn.close()
    if not f.is_relative_to(root):
        raise HTTPException(422, "The file must be inside the project")
    try:
        f.read_text(errors="strict")
    except UnicodeDecodeError as exc:
        raise HTTPException(415, "Only text files can be edited") from exc
    return _sse(request, _assistant(request).propose(_model(request), root, f, body.instruction))


class ApplyIn(BaseModel):
    proposal_id: str = Field(min_length=4, max_length=64)


@router.post("/apply")
def apply(body: ApplyIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Writes a proposed change. Pressing Apply is the user's approval for this one change."""
    prop = _assistant(request).proposals.get(body.proposal_id)
    if not prop:
        raise HTTPException(404, "This proposal has expired. Ask for the change again.")
    p = _policy(request, conn)
    path = Path(prop["path"])
    a = p.write(path, overwrite=True)
    root = p.root_of(path)
    if a.risk == "blocked" or root is None or root.access != "readwrite":
        raise HTTPException(403, a.reason if a.risk == "blocked" else
                            f"“{root.label if root else path.parent.name}” is approved for reading only. Change it to "
                            "read and write in the Agent Centre to apply changes.")
    current = path.read_bytes()
    if hashlib.sha256(current).hexdigest() != prop["base_sha"]:
        raise HTTPException(409, "The file changed since this was proposed. Ask for the change again.")
    history = p.workspace / ".history" / "developer"
    history.mkdir(parents=True, exist_ok=True)
    backup = history / f"{int(time.time())}-{path.name}"
    shutil.copy2(path, backup)
    tmp = path.with_name(f".{path.name}.pai-tmp")
    tmp.write_text(prop["content"])
    os.replace(tmp, path)
    ok = path.read_text() == prop["content"]
    conn.execute("""INSERT INTO approval_requests (action, risk_level, reason, detail, status, decided_at)
                    VALUES ('apply_code_change', 'sensitive', 'You pressed Apply in the Developer Centre', ?, 'approved',
                    strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))""",
                 (json.dumps({"path": str(path), "backup": str(backup), "instruction": prop["instruction"][:500]}),))
    conn.commit()
    activity.log(conn, "developer", "change_applied", {"file": prop["file"]})
    _assistant(request).proposals.pop(body.proposal_id, None)
    return {"applied": ok, "path": str(path), "backup": str(backup)}


class RunIn(BaseModel):
    language: Literal["python", "javascript"]
    code: str = Field(min_length=1, max_length=100_000)
    project: str | None = Field(default=None, max_length=1024)
    stdin: str | None = Field(default=None, max_length=100_000)


@router.post("/run")
async def run(body: RunIn, request: Request) -> dict:
    """Runs code in the sandbox: no network, can't change your files, 20 seconds at most."""
    if not sandbox.available():
        raise HTTPException(503, "The macOS sandbox isn't available, so code can't be run safely.")
    conn = connect(request.app.state.config.db_path)
    try:
        read = [_readable(request, conn, body.project, "dir")[0]] if body.project else []
        workspace = _policy(request, conn).workspace
    finally:
        conn.close()
    run_dir = workspace / ".dev-runs" / time.strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    script = run_dir / ("main.py" if body.language == "python" else "main.js")
    script.write_text(body.code)
    argv = sandbox.python_argv(script) if body.language == "python" else sandbox.node_argv(script)
    if argv is None:
        raise HTTPException(409, "Node.js isn't installed")
    r = await asyncio.to_thread(sandbox.run, argv, run_dir=run_dir, read=read, timeout=20, stdin=body.stdin,
                                cwd=read[0] if read else None)
    made = [str(p.relative_to(run_dir)) for p in run_dir.rglob("*") if p.is_file()
            and p.name not in (script.name, ".sandbox.sb") and "tmp" not in p.relative_to(run_dir).parts]
    return {**r.to_dict(), "run_dir": str(run_dir), "files": made}
