"""FastAPI application factory."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .ai_engine import AIProvider, OllamaProvider
from .ai_engine.pulls import PullManager
from .ai_engine.runtime import OllamaRuntime
from .api.routes import router
from .config import LOOPBACK_HOSTS, Config, load_config
from .conversations.service import ChatService
from .core import activity
from .core.settings import get_settings
from .database import apply_migrations, connect
from .knowledge.generation import DocumentWriter
from .knowledge.service import KnowledgeService
from .memory.service import MemoryService
from .productivity.planning import PlanWriter
from .productivity.reminders import ReminderScheduler
from .agents.service import AgentService
from .memory.worker import MemoryWorker
from .security import TokenAuthMiddleware

log = logging.getLogger("personal_ai")


def _setup_logging(config: Config) -> None:
    if any(isinstance(h, RotatingFileHandler) for h in log.handlers):
        return
    handler = RotatingFileHandler(config.logs_dir / "backend.log", maxBytes=2_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def init_storage(config: Config) -> list[int]:
    config.ensure_dirs()
    conn = connect(config.db_path)
    try:
        applied = apply_migrations(conn)
        if applied:
            activity.log(conn, "database", "migrations_applied", {"versions": applied})
        activity.log(conn, "system", "backend_started", {"version": __version__})
    finally:
        conn.close()
    config.db_path.chmod(0o600)
    return applied


def _log_pull_result(config: Config, app_state):
    def on_finish(model: str, state: str, error: str | None) -> None:
        if state == "done":
            # A newly installed embedding model makes existing memories searchable.
            app_state.memory.forget_model_check()
            app_state.memory_worker.reindex()
            knowledge = app_state.knowledge
            app_state.memory_worker.submit("reindex_documents", knowledge.reindex)
        conn = connect(config.db_path)
        try:
            if state == "done":
                activity.log(conn, "ai", "model_downloaded", {"model": model})
            elif state == "failed":
                activity.log(conn, "ai", "model_download_failed", {"model": model, "error": error}, level="error")
        finally:
            conn.close()
    return on_finish


def create_app(config: Config | None = None, provider: AIProvider | None = None,
               manage_runtime: bool = True) -> FastAPI:
    config = config or load_config()
    provider = provider or OllamaProvider()
    runtime = OllamaRuntime(provider, config.logs_dir, config.data_dir / "ollama.pid")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_storage(config)
        _setup_logging(config)
        log.info("Backend %s started; data dir %s", __version__, config.data_dir)
        if manage_runtime:
            conn = connect(config.db_path)
            autostart = get_settings(conn).ollama_autostart
            conn.close()
            if autostart:
                def start():
                    try:
                        runtime.start()
                    except Exception as exc:  # not installed / failed: shown in the UI
                        log.warning("Ollama autostart: %s", exc)
                threading.Thread(target=start, daemon=True, name="ollama-start").start()
        app.state.memory_worker.start()
        app.state.memory_worker.reindex()
        app.state.memory_worker.submit("reindex_documents", app.state.knowledge.reindex)
        app.state.reminders.start()
        app.state.agents.start()
        yield
        app.state.agents.stop()
        app.state.reminders.stop()
        app.state.memory_worker.stop()
        if manage_runtime:
            runtime.stop()
        log.info("Backend stopping")

    app = FastAPI(title="My Personal AI", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.state.config = config
    app.state.provider = provider
    app.state.runtime = runtime
    app.state.pulls = PullManager(provider, on_finish=_log_pull_result(config, app.state))
    chat = ChatService(provider, config.db_path, config.attachments_dir)
    memory = MemoryService(provider, config.db_path)

    def resolve_model(conn):
        try:
            return chat.resolve_model(None, None, get_settings(conn))
        except Exception:
            return None

    worker = MemoryWorker(memory, provider, config.db_path, chat_busy=chat.any_busy, resolve_model=resolve_model)
    knowledge = KnowledgeService(provider, config.db_path, config.documents_dir, memory)
    knowledge.worker, knowledge.resolve_model = worker, resolve_model
    chat.memory, chat.memory_worker, chat.knowledge = memory, worker, knowledge
    app.state.chat, app.state.memory, app.state.memory_worker = chat, memory, worker
    app.state.knowledge = knowledge
    app.state.writer = DocumentWriter(provider, config.db_path, memory, knowledge)
    app.state.planner = PlanWriter(provider, config.db_path)
    app.state.reminders = ReminderScheduler(config.db_path)
    app_code = Path(__file__).resolve().parents[2]  # the project folder: readable, never writable by the agent
    app.state.agents = AgentService(provider, config.db_path, config.data_dir, config.workspace, memory, knowledge, chat,
                                    app_code=(app_code,))

    # Order: the last added runs first. Host check -> CORS -> token.
    app.add_middleware(TokenAuthMiddleware, token=config.api_token)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.allowed_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    # Rejects DNS-rebinding attempts that reach the port under a foreign hostname.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*LOOPBACK_HOSTS, "testserver"])

    app.include_router(router)
    return app
