"""Restricted execution using the macOS sandbox (``sandbox-exec``).

Code and commands run with:

* no network access (unless a step that needs it was explicitly approved),
* writes allowed only to the run's own folder (plus, for approved commands, the
  approved read-and-write folders),
* reads of the home folder limited to the approved folders and the language
  runtimes, so code can't read your other files, keys or the app's data,
* a time limit, a CPU limit, a file-size limit and capped output,
* a minimal environment (``HOME`` points at the run folder).

If ``sandbox-exec`` is missing, nothing runs: there is no unsandboxed fallback.
"""

from __future__ import annotations

import os
import resource
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
MAX_OUTPUT = 64_000
HOME = Path.home()


class SandboxUnavailable(RuntimeError):
    pass


@dataclass
class RunResult:
    exit_code: int | None
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool
    truncated: bool

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def available() -> bool:
    return os.path.exists(SANDBOX_EXEC)


def _quote(p: Path | str) -> str:
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def runtime_paths() -> list[Path]:
    """Folders under the home folder that interpreters need to read."""
    paths = [Path(sys.prefix), Path(os.path.realpath(sys.executable)).parent.parent, HOME / ".local"]
    node = shutil.which("node", path=_path_env())
    if node:
        paths.append(Path(os.path.realpath(node)).parent.parent)
    return [Path(os.path.realpath(p)) for p in paths]


def profile(run_dir: Path, read: list[Path], write: list[Path], network: bool) -> str:
    """The sandbox policy. Later rules win, so the allows after each deny are the exceptions."""
    lines = ["(version 1)", "(allow default)"]
    if not network:
        lines.append("(deny network*)")
    lines.append(f"(deny file-read-data (subpath {_quote(os.path.realpath(HOME))}))")
    for p in [run_dir, *read, *runtime_paths()]:
        lines.append(f"(allow file-read-data (subpath {_quote(p)}))")
    lines.append("(deny file-write*)")
    for p in [run_dir, *write]:
        lines.append(f"(allow file-write* (subpath {_quote(p)}))")
    lines.append('(allow file-write* (literal "/dev/null") (literal "/dev/stdout") (literal "/dev/stderr") (literal "/dev/tty"))')
    return "\n".join(lines) + "\n"


def _path_env() -> str:
    return os.pathsep.join([str(HOME / ".local" / "bin"), "/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin",
                            "/usr/sbin", "/sbin"])


def run(argv: list[str], *, run_dir: Path, cwd: Path | None = None, read: list[Path] = (), write: list[Path] = (),
        network: bool = False, timeout: float = 20, stdin: str | None = None) -> RunResult:
    if not available():
        raise SandboxUnavailable("The macOS sandbox isn't available, so nothing can be run.")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "tmp").mkdir(exist_ok=True)
    real_run = Path(os.path.realpath(run_dir))
    prof = real_run / ".sandbox.sb"
    prof.write_text(profile(real_run, [Path(os.path.realpath(p)) for p in read],
                            [Path(os.path.realpath(p)) for p in write], network))
    env = {"PATH": _path_env(), "HOME": str(real_run), "TMPDIR": str(real_run / "tmp"), "LANG": "en_US.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "NO_COLOR": "1", "TERM": "dumb"}
    cpu = int(timeout) + 2

    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_FSIZE, (50 * 1024 * 1024, 50 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    started = time.monotonic()
    proc = subprocess.Popen([SANDBOX_EXEC, "-f", str(prof), *argv], cwd=str(cwd or real_run), env=env,
                            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                            preexec_fn=limits)
    timed_out = False
    try:
        out, err = proc.communicate(stdin.encode() if stdin is not None else None, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
    seconds = round(time.monotonic() - started, 2)
    so, se = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    truncated = len(so) > MAX_OUTPUT or len(se) > MAX_OUTPUT
    return RunResult(None if timed_out else proc.returncode, so[:MAX_OUTPUT], se[:MAX_OUTPUT], seconds, timed_out,
                     truncated)


def python_argv(script: Path) -> list[str]:
    return [sys.executable, "-I", str(script)]


def node_argv(script: Path) -> list[str] | None:
    node = shutil.which("node", path=_path_env())
    return [node, str(script)] if node else None
