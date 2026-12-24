from __future__ import annotations

import sqlite3

import psutil
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...ai_engine import ProviderError, ProviderUnavailable, is_cloud_model
from ...ai_engine.catalog import GB, fit_for, recommendations
from ...core import activity
from ...core.settings import get_settings, update_settings
from ..deps import get_db

router = APIRouter(tags=["models"])


class PullIn(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._\-/:]*$")


@router.get("/runtime")
def runtime_info(request: Request) -> dict:
    return request.app.state.runtime.info()


@router.post("/runtime/start")
def runtime_start(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        info = request.app.state.runtime.start()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    activity.log(conn, "ai", "runtime_started")
    return info


@router.get("/models")
def list_models(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    provider = request.app.state.provider
    chat = request.app.state.chat
    settings = get_settings(conn)
    runtime = request.app.state.runtime.info()
    if not runtime["reachable"]:
        return {"runtime": runtime, "installed": [], "running": [], "default_model": settings.chat_model}
    try:
        running = {m["name"]: m for m in provider.running_models()}
        total = psutil.virtual_memory().total / GB
        installed = []
        for m in provider.list_models():
            caps = chat.capabilities(m.name)
            est = round(m.size_bytes / GB * 1.2 + 0.8, 1)
            installed.append({
                **m.to_dict(), "capabilities": caps, "loaded": m.name in running,
                "loaded_bytes": running.get(m.name, {}).get("size_bytes"),
                "est_ram_gb": est, "fit": fit_for(est, total),
            })
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"runtime": runtime, "installed": installed, "running": list(running.values()),
            "default_model": settings.chat_model}


@router.get("/models/catalog")
def catalog(request: Request) -> dict:
    try:
        installed = {m.name for m in request.app.state.provider.list_models()}
    except ProviderUnavailable:
        installed = set()
    mem = psutil.virtual_memory()
    return {"total_ram_bytes": mem.total, "available_ram_bytes": mem.available,
            "models": recommendations(mem.total, installed)}


@router.get("/models/pulls")
def pulls(request: Request) -> list[dict]:
    return request.app.state.pulls.jobs()


@router.post("/models/pulls", status_code=202)
def start_pull(body: PullIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    if is_cloud_model(body.name):
        raise HTTPException(422, "Cloud models are not allowed. Only local models can be downloaded.")
    if not request.app.state.provider.status()["reachable"]:
        raise HTTPException(409, "Ollama is not running")
    activity.log(conn, "ai", "model_download_started", {"model": body.name})
    return request.app.state.pulls.start(body.name)


@router.delete("/models/pulls/{name:path}")
def cancel_pull(name: str, request: Request) -> dict:
    mgr = request.app.state.pulls
    cancelled = mgr.cancel(name)
    mgr.dismiss(name)
    return {"cancelled": cancelled}


@router.post("/models/unload/{name:path}")
def unload(name: str, request: Request) -> dict:
    try:
        request.app.state.provider.unload_model(name)
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"unloaded": name}


@router.get("/models/details/{name:path}")
def details(name: str, request: Request) -> dict:
    try:
        return request.app.state.provider.model_details(name)
    except ProviderError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete("/models/{name:path}")
def delete_model(name: str, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Permanently removes a model's files. The UI asks for confirmation first."""
    try:
        request.app.state.provider.delete_model(name)
    except ProviderError as exc:
        raise HTTPException(404, str(exc)) from exc
    request.app.state.chat.forget_model(name)
    if get_settings(conn).chat_model == name:
        update_settings(conn, {"chat_model": None})
    activity.log(conn, "ai", "model_deleted", {"model": name})
    return {"deleted": name}
