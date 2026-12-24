"""Starts and stops a local Ollama server on behalf of the app.

Ollama is started with cloud features disabled and bound to loopback. If an
Ollama server is already running (e.g. the user's own), it is used as is and
never stopped by this app.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from .base import AIProvider

log = logging.getLogger("personal_ai.runtime")

CANDIDATE_BINARIES = (
    Path.home() / ".local" / "share" / "ollama" / "ollama",
    Path("/Applications/Ollama.app/Contents/Resources/ollama"),
    Path.home() / "Applications" / "Ollama.app" / "Contents" / "Resources" / "ollama",
)


def find_ollama_binary() -> Path | None:
    override = os.environ.get("PAI_OLLAMA_BIN")
    if override:
        return Path(override) if Path(override).exists() else None
    for p in CANDIDATE_BINARIES:
        if p.exists():
            return p
    found = shutil.which("ollama")
    return Path(found) if found else None


class OllamaRuntime:
    def __init__(self, provider: AIProvider, logs_dir: Path, pid_file: Path):
        self.provider = provider
        self.logs_dir = logs_dir
        self.pid_file = pid_file
        self._proc: subprocess.Popen | None = None
        self._adopted_pid: int | None = None

    @property
    def managed(self) -> bool:
        return self._proc is not None or self._adopted_pid is not None

    def info(self) -> dict:
        binary = find_ollama_binary()
        return {
            **self.provider.status(),
            "installed": binary is not None,
            "binary": str(binary) if binary else None,
            "managed_by_app": self.managed,
        }

    def _previous_pid(self) -> int | None:
        """PID of an Ollama server this app started in an earlier session."""
        try:
            pid = int(self.pid_file.read_text().strip())
            os.kill(pid, 0)
            out = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True).stdout
            return pid if "ollama" in out else None
        except Exception:
            return None

    def start(self, wait_s: float = 15) -> dict:
        if self.provider.status()["reachable"]:
            if not self.managed:
                self._adopted_pid = self._previous_pid()
            return self.info()
        binary = find_ollama_binary()
        if binary is None:
            raise RuntimeError("Ollama is not installed")
        env = {
            **os.environ,
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_NO_CLOUD": "1",
        }
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        logf = open(self.logs_dir / "ollama.log", "ab")
        self._proc = subprocess.Popen(
            [str(binary), "serve"], env=env, stdout=logf, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
        self.pid_file.write_text(str(self._proc.pid))
        log.info("Started Ollama (pid %s) from %s", self._proc.pid, binary)
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(f"Ollama exited with code {self._proc.returncode}; see logs/ollama.log")
            if self.provider.status()["reachable"]:
                return self.info()
            time.sleep(0.25)
        raise RuntimeError("Ollama did not start in time; see logs/ollama.log")

    def stop(self) -> None:
        pid = self._proc.pid if self._proc else self._adopted_pid
        if pid is None:
            return
        try:
            os.kill(pid, signal.SIGTERM)
            if self._proc:
                self._proc.wait(timeout=5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            if self._proc and self._proc.poll() is None:
                self._proc.kill()
        log.info("Stopped Ollama (pid %s)", pid)
        self._proc = None
        self._adopted_pid = None
        self.pid_file.unlink(missing_ok=True)
