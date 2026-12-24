"""Background model downloads, so a download survives page changes."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .base import AIProvider


class PullManager:
    def __init__(self, provider: AIProvider, on_finish: Callable[[str, str, str | None], None] | None = None):
        self.provider = provider
        self.on_finish = on_finish
        self._jobs: dict[str, dict] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def jobs(self) -> list[dict]:
        with self._lock:
            return [dict(j) for j in self._jobs.values()]

    def start(self, model: str) -> dict:
        with self._lock:
            job = self._jobs.get(model)
            if job and job["state"] == "running":
                return dict(job)
            job = {"model": model, "state": "running", "status": "starting", "completed": 0, "total": 0,
                   "error": None, "started_at": time.time()}
            self._jobs[model] = job
            self._cancel[model] = threading.Event()
        threading.Thread(target=self._run, args=(model,), daemon=True, name=f"pull-{model}").start()
        return dict(job)

    def cancel(self, model: str) -> bool:
        ev = self._cancel.get(model)
        if ev:
            ev.set()
        return ev is not None

    def dismiss(self, model: str) -> None:
        with self._lock:
            if self._jobs.get(model, {}).get("state") != "running":
                self._jobs.pop(model, None)

    def _update(self, model: str, **kw) -> None:
        with self._lock:
            self._jobs[model].update(kw)

    def _run(self, model: str) -> None:
        cancel = self._cancel[model]
        # Ollama reports progress per layer; track the largest layer (the weights).
        layers: dict[str, tuple[int, int]] = {}
        try:
            for ev in self.provider.pull_model(model):
                if cancel.is_set():
                    self._update(model, state="cancelled", status="cancelled")
                    self._finish(model, "cancelled", None)
                    return
                if ev.get("digest") and ev.get("total"):
                    layers[ev["digest"]] = (ev.get("completed", 0), ev["total"])
                completed = sum(c for c, _ in layers.values())
                total = sum(t for _, t in layers.values())
                self._update(model, status=ev.get("status", ""), completed=completed, total=total)
                if ev.get("status") == "success":
                    self._update(model, state="done", completed=total, status="success")
                    self._finish(model, "done", None)
                    return
            self._update(model, state="done", status="success")
            self._finish(model, "done", None)
        except Exception as exc:
            self._update(model, state="failed", status="failed", error=str(exc))
            self._finish(model, "failed", str(exc))

    def _finish(self, model: str, state: str, error: str | None) -> None:
        if self.on_finish:
            try:
                self.on_finish(model, state, error)
            except Exception:
                pass
