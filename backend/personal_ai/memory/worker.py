"""The background queue: memory learning, re-indexing and document indexing.

Runs one job at a time, and only while no chat reply is being generated, so
background work never slows down a conversation on a CPU-only machine. Long
jobs call ``pause()`` between steps to let a new chat reply go first.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..ai_engine import AIProvider, ProviderError
from ..core import activity
from ..core.settings import get_settings
from ..database import connect
from . import extraction
from .service import MemoryService

log = logging.getLogger("personal_ai.memory.worker")


@dataclass
class Job:
    kind: str  # "learn" | "reindex" | any kind given to submit()
    conversation_id: int | None = None
    message_id: int | None = None
    fn: Callable[[sqlite3.Connection, Callable[[], None]], dict] | None = None
    info: dict = field(default_factory=dict)
    queued_at: float = field(default_factory=time.time)


class MemoryWorker:
    def __init__(self, memory: MemoryService, provider: AIProvider, db_path: Path,
                 chat_busy: Callable[[], bool],
                 resolve_model: Callable[[sqlite3.Connection], str | None] | None = None):
        self.memory = memory
        self.provider = provider
        self.db_path = db_path
        self.chat_busy = chat_busy
        self.resolve_model = resolve_model
        self._q: queue.Queue[Job | None] = queue.Queue()
        self._current: Job | None = None
        self._last: dict | None = None
        self._thread: threading.Thread | None = None
        self._idle_since = time.monotonic()
        # Seconds without chat activity before memory work starts.
        self.idle_seconds = 1.0

    # ---- control -----------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="memory-worker")
            self._thread.start()

    def stop(self) -> None:
        if self._thread:
            self._q.put(None)
            self._thread.join(timeout=5)
            self._thread = None

    def learn(self, conversation_id: int, message_id: int) -> None:
        self._q.put(Job("learn", conversation_id, message_id))

    def reindex(self) -> None:
        self._q.put(Job("reindex"))

    def submit(self, kind: str, fn: Callable[[sqlite3.Connection, Callable[[], None]], dict], **info) -> None:
        """Queue any job: ``fn(conn, pause)`` returns a short report."""
        self._q.put(Job(kind, fn=fn, info=info))

    def pending(self, kind: str) -> list[dict]:
        jobs = list(self._q.queue)
        cur = self._current
        return [j.info for j in ([cur] if cur else []) + jobs if j and j.kind == kind]

    def status(self) -> dict:
        cur = self._current
        return {
            "queued": self._q.qsize(),
            "running": {"kind": cur.kind, "conversation_id": cur.conversation_id, **cur.info} if cur else None,
            "last": self._last,
        }

    def drain(self, timeout: float = 30) -> None:
        """Wait until the queue is empty (used by tests)."""
        end = time.monotonic() + timeout
        while (self._q.qsize() or self._current) and time.monotonic() < end:
            time.sleep(0.02)

    # ---- loop --------------------------------------------------------
    def _wait_for_idle(self) -> None:
        while True:
            if self.chat_busy():
                self._idle_since = time.monotonic()
            elif time.monotonic() - self._idle_since >= self.idle_seconds:
                return
            time.sleep(min(0.25, max(self.idle_seconds, 0.01)))

    def _run(self) -> None:
        while True:
            job = self._q.get()
            if job is None:
                return
            self._wait_for_idle()
            self._current = job
            try:
                self._last = {"kind": job.kind, **self._do(job), "at": time.time()}
            except Exception as exc:  # keep the worker alive
                log.exception("Memory job failed")
                self._last = {"kind": job.kind, "error": str(exc), "at": time.time()}
            finally:
                self._current = None

    def _do(self, job: Job) -> dict:
        conn = connect(self.db_path)
        try:
            if job.fn:
                return job.fn(conn, self._wait_for_idle)
            if job.kind == "reindex":
                return self.memory.reindex(conn)
            settings = get_settings(conn)
            if not settings.memory_auto_extract:
                return {"skipped": "auto-learning is off"}
            row = conn.execute("SELECT content, role FROM messages WHERE id = ?", (job.message_id,)).fetchone()
            if not row or row["role"] != "user":
                return {"skipped": "message not found"}
            model = self.resolve_model(conn) if self.resolve_model else settings.chat_model
            if not model:
                return {"skipped": "no chat model"}
            try:
                report = asyncio.run(extraction.learn_from_message(
                    self.memory, conn, self.provider, model, row["content"], job.conversation_id, job.message_id,
                ))
            except ProviderError as exc:
                return {"error": str(exc)}
            n_new, n_upd = len(report["added"]), len(report["proposed_updates"])
            if n_new or n_upd:
                activity.log(conn, "memory", "learned", {
                    "conversation_id": job.conversation_id, "added": n_new, "proposed_updates": n_upd,
                })
            return {"added": n_new, "proposed_updates": n_upd, "duplicates": report["duplicates"],
                    "rejected": len(report["rejected"]), "scanned": report["scanned"]}
        finally:
            conn.close()
