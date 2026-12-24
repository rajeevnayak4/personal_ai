"""The agent's tools.

Each tool declares its parameters and has three parts:

* ``assess(args, ctx)``: what it would touch and how risky that is (see permissions.policy),
* ``run(args, ctx)``: does it, returning ``{"text": ..., **details}``,
* ``verify(args, output, ctx)``: checks the result really happened (file exists with the
  right content, spreadsheet opens, program exited cleanly…).

Tools never call each other's internals to get around a check: every file path goes
through the policy, and code and commands only run inside the sandbox.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions
from ..core.settings import AppSettings
from ..permissions.policy import Assessment, Policy, PolicyError
from . import codebase, desktop, sandbox

TEXT_LIMIT = 12_000      # characters of a file the agent reads at once
OUTPUT_TEXT = 6_000      # characters of a step's output passed on to later steps
MAX_WRITE = 2 * 1024 * 1024


class ToolError(Exception):
    """The tool ran but couldn't do what was asked (reported, never hidden)."""


@dataclass
class Param:
    type: str              # string | boolean | integer | array | object
    description: str
    required: bool = False
    default: Any = None


@dataclass
class ToolContext:
    conn: sqlite3.Connection
    policy: Policy
    settings: AppSettings
    run_dir: Path
    provider: AIProvider | None = None
    model: str | None = None
    memory: Any = None
    knowledge: Any = None
    execution_id: int | None = None
    step: int = 0
    approved: bool = False                                # the user approved this step
    created: set[str] = field(default_factory=set)       # paths this run created (safe to replace)
    windows: dict[str, dict] = field(default_factory=dict)  # last read_window result per app
    history_dir: Path | None = None                       # backups of files this run replaced


@dataclass
class Tool:
    name: str
    summary: str
    params: dict[str, Param]
    assess: Callable[[dict, ToolContext], Assessment]
    run: Callable[[dict, ToolContext], dict]
    verify: Callable[[dict, dict, ToolContext], tuple[bool, str]] | None = None
    retry_safe: bool = False   # read-only: may be retried after an error

    def prepare(self, args: Any) -> dict:
        """Checks and fills in arguments. Unknown arguments are dropped."""
        if not isinstance(args, dict):
            raise ToolError("Arguments must be an object")
        out = {}
        for key, p in self.params.items():
            v = args.get(key, p.default)
            if v is None:
                if p.required:
                    raise ToolError(f"“{key}” is required")
                out[key] = None
                continue
            if p.type == "string":
                if isinstance(v, (int, float)):
                    v = str(v)
                if not isinstance(v, str):
                    raise ToolError(f"“{key}” must be text")
            elif p.type == "boolean":
                if isinstance(v, str):
                    v = v.strip().lower() in ("true", "yes", "1")
                v = bool(v)
            elif p.type == "integer":
                try:
                    v = int(v)
                except (TypeError, ValueError) as exc:
                    raise ToolError(f"“{key}” must be a whole number") from exc
            elif p.type == "array" and not isinstance(v, list):
                raise ToolError(f"“{key}” must be a list")
            out[key] = v
        return out


def _ok(text: str, **extra) -> dict:
    return {"text": text, **extra}


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _path(ctx: ToolContext, value: str | None, default: str | None = None) -> Path:
    try:
        return ctx.policy.resolve(value if value not in (None, "") else (default or "."))
    except PolicyError as exc:
        raise ToolError(str(exc)) from exc


def _rel(ctx: ToolContext, p: Path) -> str:
    """A short label for a path: relative to its approved folder when possible."""
    root = ctx.policy.root_of(p)
    if root:
        rel = p.relative_to(root.path)
        return f"{root.label or root.path.name}/{rel}" if str(rel) != "." else (root.label or root.path.name)
    home = Path.home()
    return f"~/{p.relative_to(home)}" if p.is_relative_to(home) else str(p)


def _replacing(ctx: ToolContext, p: Path) -> bool:
    """Writing here replaces an existing file the user had (not one this run made)."""
    return p.exists() and str(p) not in ctx.created


def _backup(ctx: ToolContext, p: Path) -> str | None:
    """Keeps a copy of a file before it's replaced, so the change can be undone."""
    if not p.is_file() or ctx.history_dir is None:
        return None
    dest = ctx.history_dir / f"{int(time.time())}-{p.name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, dest)
    return str(dest)


def _model(ctx: ToolContext, system: str, user: str, max_tokens: int = 1500, temperature: float = 0.3) -> str:
    if not ctx.provider or not ctx.model:
        raise ToolError("No AI model is available")
    opts = GenerationOptions(temperature=temperature, context_length=8192, max_tokens=max_tokens,
                             keep_alive=f"{ctx.settings.keep_alive_minutes}m")
    return asyncio.run(ctx.provider.complete(ctx.model, [ChatMessage("system", system), ChatMessage("user", user)], opts))


# ---- reading -----------------------------------------------------------------------
def _assess_read(key: str = "path", default: str = "."):
    def assess(a: dict, ctx: ToolContext) -> Assessment:
        return ctx.policy.read(_path(ctx, a.get(key), default))
    return assess


def run_list_folder(a: dict, ctx: ToolContext) -> dict:
    base = _path(ctx, a["path"])
    if not base.is_dir():
        raise ToolError(f"{_rel(ctx, base)} is not a folder")
    entries = []
    walker = codebase.walk(base, 500) if a["recursive"] else (base / n for n in sorted(os.listdir(base)))
    for p in walker:
        if p.name.startswith(".") or ctx.policy.blocked_reason(p):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entries.append({"name": str(p.relative_to(base)), "path": str(p), "type": "folder" if p.is_dir() else "file",
                        "size": st.st_size, "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")})
        if len(entries) >= 500:
            break
    lines = [f"{'[folder]' if e['type'] == 'folder' else _size(e['size']):>9}  {e['modified']}  {e['name']}" for e in entries]
    return _ok(f"{_rel(ctx, base)} ({len(entries)} items):\n" + ("\n".join(lines) or "(empty)"), entries=entries,
               folder=str(base))


def run_search_files(a: dict, ctx: ToolContext) -> dict:
    base = _path(ctx, a["folder"])
    if not base.is_dir():
        raise ToolError(f"{_rel(ctx, base)} is not a folder")
    q = a["query"].strip().lower()
    if not q:
        raise ToolError("Nothing to search for")
    matches = []
    for p in codebase.walk(base, 5000):
        if ctx.policy.blocked_reason(p):
            continue
        hit = None
        if q in p.name.lower():
            hit = "name"
        elif a["content"] and codebase.is_text(p):
            try:
                if p.stat().st_size <= 1024 * 1024:
                    for n, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                        if q in line.lower():
                            hit = f"line {n}: {line.strip()[:120]}"
                            break
            except OSError:
                pass
        if hit:
            matches.append({"path": str(p), "match": hit})
            if len(matches) >= 50:
                break
    text = "\n".join(f"{_rel(ctx, Path(m['path']))} ({m['match']})" for m in matches) or "No matches."
    return _ok(f"Search for “{a['query']}” in {_rel(ctx, base)}: {len(matches)} found\n{text}", matches=matches)


def run_read_file(a: dict, ctx: ToolContext) -> dict:
    from ..knowledge.extract import ExtractionError, as_text, extract
    p = _path(ctx, a["path"])
    if not p.is_file():
        raise ToolError(f"{_rel(ctx, p)} doesn't exist or isn't a file")
    if p.stat().st_size > 50 * 1024 * 1024:
        raise ToolError("The file is larger than 50 MB")
    data = p.read_bytes()
    if codebase.is_text(p) and p.suffix.lower() not in (".csv",):
        text = data.decode("utf-8", "replace")
    else:
        try:
            text = as_text(extract(data, p.name))
        except ExtractionError as exc:
            raise ToolError(str(exc)) from exc
    cut = len(text) > TEXT_LIMIT
    return _ok(f"{_rel(ctx, p)}:\n{text[:TEXT_LIMIT]}" + ("\n[…cut: the file continues]" if cut else ""),
               path=str(p), chars=len(text), truncated=cut)


def run_file_info(a: dict, ctx: ToolContext) -> dict:
    p = _path(ctx, a["path"])
    if not p.exists():
        raise ToolError(f"{_rel(ctx, p)} doesn't exist")
    st = p.stat()
    kind = "folder" if p.is_dir() else "file"
    return _ok(f"{_rel(ctx, p)}: {kind}, {_size(st.st_size)}, modified {datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M}",
               path=str(p), type=kind, size=st.st_size)


# ---- changing files --------------------------------------------------------------
def assess_create_folder(a: dict, ctx: ToolContext) -> Assessment:
    return ctx.policy.write(_path(ctx, a["path"]))


def run_create_folder(a: dict, ctx: ToolContext) -> dict:
    p = _path(ctx, a["path"])
    if p.is_dir():
        return _ok(f"{_rel(ctx, p)} already exists", path=str(p), changed=[])
    if p.exists():
        raise ToolError(f"{_rel(ctx, p)} exists and is a file")
    p.mkdir(parents=True)
    ctx.created.add(str(p))
    return _ok(f"Created folder {_rel(ctx, p)}", path=str(p), changed=[{"path": str(p), "action": "created"}])


def verify_exists_dir(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    return (Path(out["path"]).is_dir(), "Folder exists" if Path(out["path"]).is_dir() else "Folder not found")


def assess_write_file(a: dict, ctx: ToolContext) -> Assessment:
    p = _path(ctx, a["path"])
    if p.is_dir():
        return Assessment("blocked", "write", "That path is a folder")
    return ctx.policy.write(p, overwrite=_replacing(ctx, p))


def _write(ctx: ToolContext, p: Path, data: bytes) -> dict:
    if len(data) > MAX_WRITE:
        raise ToolError("That's more than 2 MB to write")
    existed = p.exists()
    backup = _backup(ctx, p) if existed and str(p) not in ctx.created else None
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.pai-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    if not existed:
        ctx.created.add(str(p))
    return {"path": str(p), "sha256": hashlib.sha256(data).hexdigest(), "backup": backup,
            "changed": [{"path": str(p), "action": "replaced" if existed else "created"}]}


def run_write_file(a: dict, ctx: ToolContext) -> dict:
    p = _path(ctx, a["path"])
    info = _write(ctx, p, a["content"].encode())
    verb = "Replaced" if info["changed"][0]["action"] == "replaced" else "Created"
    return _ok(f"{verb} {_rel(ctx, p)} ({len(a['content'])} characters)"
               + (" — the old version was kept in the workspace history folder" if info["backup"] else ""), **info)


def verify_sha(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    p = Path(out["path"])
    if not p.is_file():
        return False, "The file isn't there"
    return (_sha(p) == out["sha256"], "Contents match" if _sha(p) == out["sha256"] else "Contents differ from what was written")


def _move_target(ctx: ToolContext, a: dict) -> tuple[Path, Path]:
    src = _path(ctx, a["source"])
    dst = _path(ctx, a["destination"])
    if dst.is_dir() and src.parent != dst:
        dst = dst / src.name
    return src, dst


def assess_move(a: dict, ctx: ToolContext) -> Assessment:
    src, dst = _move_target(ctx, a)
    if not src.exists():
        return Assessment("routine", "write", "The source doesn't exist yet (checked again when the step runs)")
    root = ctx.policy.root_of(src)
    if root and src == root.path:
        return Assessment("blocked", "write", "An approved folder itself can't be moved.")
    out = ctx.policy.write(src).worse(ctx.policy.write(dst, overwrite=_replacing(ctx, dst)))
    return out


def run_move(a: dict, ctx: ToolContext, copy: bool = False) -> dict:
    src, dst = _move_target(ctx, a)
    if not src.exists():
        raise ToolError(f"{_rel(ctx, src)} doesn't exist")
    if dst == src:
        return _ok("Nothing to do: source and destination are the same", path=str(dst), source=str(src), changed=[])
    if dst.is_relative_to(src):
        raise ToolError("Can't move a folder into itself")
    backup = None
    if dst.exists():
        if dst.is_dir():
            raise ToolError(f"{_rel(ctx, dst)} already exists as a folder")
        backup = _backup(ctx, dst) if str(dst) not in ctx.created else None
    dst.parent.mkdir(parents=True, exist_ok=True)
    if copy:
        (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
        ctx.created.add(str(dst))
        return _ok(f"Copied {_rel(ctx, src)} to {_rel(ctx, dst)}", path=str(dst), source=str(src),
                   changed=[{"path": str(dst), "action": "created"}])
    shutil.move(str(src), str(dst))
    if str(src) in ctx.created:
        ctx.created.add(str(dst))
    return _ok(f"Moved {_rel(ctx, src)} to {_rel(ctx, dst)}", path=str(dst), source=str(src), backup=backup,
               changed=[{"path": str(dst), "action": "moved", "from": str(src)}])


def verify_move(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    if not out.get("changed"):
        return True, "Nothing needed moving"
    there, gone = Path(out["path"]).exists(), not Path(out["source"]).exists()
    return (there and gone, "In its new place" if there and gone else "The move didn't complete")


def verify_copy(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    return (Path(out["path"]).exists() and Path(out["source"]).exists(), "Both copies exist")


def assess_copy(a: dict, ctx: ToolContext) -> Assessment:
    src, dst = _move_target(ctx, a)
    return ctx.policy.read(src).worse(ctx.policy.write(dst, overwrite=_replacing(ctx, dst)))


def assess_trash(a: dict, ctx: ToolContext) -> Assessment:
    p = _path(ctx, a["path"])
    return ctx.policy.write(p, removing=True)


def run_trash(a: dict, ctx: ToolContext) -> dict:
    p = _path(ctx, a["path"])
    if not p.exists():
        raise ToolError(f"{_rel(ctx, p)} doesn't exist")
    trash = Path.home() / ".Trash"
    dest = trash / p.name
    n = 1
    while dest.exists():
        dest = trash / f"{p.stem} {n}{p.suffix}"
        n += 1
    shutil.move(str(p), str(dest))
    return _ok(f"Moved {_rel(ctx, p)} to the Trash (you can put it back from there)", path=str(p), trash=str(dest),
               changed=[{"path": str(p), "action": "trashed"}])


def verify_trash(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    ok = not Path(out["path"]).exists() and Path(out["trash"]).exists()
    return ok, "In the Trash" if ok else "It wasn't moved to the Trash"


def _with_ext(p: Path, default: str, allowed: tuple[str, ...]) -> Path:
    if p.suffix.lower() not in allowed:
        p = p.with_name(p.name + default)
    return p


def assess_document(a: dict, ctx: ToolContext) -> Assessment:
    p = _with_ext(_path(ctx, a["path"]), ".docx", (".docx", ".md", ".txt"))
    return ctx.policy.write(p, overwrite=_replacing(ctx, p))


def run_document(a: dict, ctx: ToolContext) -> dict:
    from ..knowledge.generation import to_docx
    p = _with_ext(_path(ctx, a["path"]), ".docx", (".docx", ".md", ".txt"))
    title = (a["title"] or p.stem).strip()
    if p.suffix.lower() == ".docx":
        data = to_docx(title, a["content"])
    else:
        data = (f"# {title}\n\n" if p.suffix.lower() == ".md" and not a["content"].lstrip().startswith("#") else "").encode() \
            + a["content"].encode()
    info = _write(ctx, p, data)
    return _ok(f"Wrote the document {_rel(ctx, p)}", **info)


def verify_document(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    p = Path(out["path"])
    if not p.is_file():
        return False, "The document isn't there"
    if p.suffix.lower() == ".docx":
        try:
            import docx
            n = len(docx.Document(str(p)).paragraphs)
            return n > 0, f"Opens in Word format ({n} paragraphs)"
        except Exception as exc:  # noqa: BLE001
            return False, f"The Word file doesn't open: {exc}"
    return verify_sha(a, out, ctx)


def _rows(value: Any) -> list[list]:
    if not isinstance(value, list):
        raise ToolError("rows must be a list of rows")
    out = []
    for r in value:
        if isinstance(r, dict):
            r = list(r.values())
        if not isinstance(r, list):
            r = [r]
        out.append([_cell(c) for c in r])
    return out


NUMBER = re.compile(r"-?(0|[1-9]\d{0,14})(\.\d+)?")


def _cell(c: Any) -> Any:
    """Numbers written as text become numbers (so sums work); codes like 007 stay text."""
    if isinstance(c, bool):
        return str(c).upper()
    if isinstance(c, (int, float)) or c is None:
        return c
    s = str(c)
    t = s.strip().replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", s.strip()) else s.strip()
    if NUMBER.fullmatch(t):
        return float(t) if "." in t else int(t)
    return s


def assess_spreadsheet(a: dict, ctx: ToolContext) -> Assessment:
    p = _with_ext(_path(ctx, a["path"]), ".xlsx", (".xlsx", ".csv"))
    return ctx.policy.write(p, overwrite=_replacing(ctx, p))


def run_spreadsheet(a: dict, ctx: ToolContext) -> dict:
    p = _with_ext(_path(ctx, a["path"]), ".xlsx", (".xlsx", ".csv"))
    sheets = a.get("sheets") or [{"name": "Sheet1", "rows": a.get("rows") or []}]
    sheets = [{"name": str(s.get("name") or f"Sheet{i + 1}")[:31], "rows": _rows(s.get("rows") or [])}
              for i, s in enumerate(sheets) if isinstance(s, dict)]
    if not any(s["rows"] for s in sheets):
        raise ToolError("There are no rows to write")
    if p.suffix.lower() == ".csv":
        buf = io.StringIO()
        csv.writer(buf).writerows(sheets[0]["rows"])
        data = buf.getvalue().encode()
    else:
        import openpyxl
        from openpyxl.styles import Font
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for s in sheets:
            ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "-", s["name"]) or "Sheet")
            for r in s["rows"]:
                ws.append(r)
            if s["rows"]:
                for c in ws[1]:
                    c.font = Font(bold=True)
                for col in ws.columns:
                    width = max(len(str(c.value or "")) for c in col)
                    ws.column_dimensions[col[0].column_letter].width = min(60, max(10, width + 2))
        buf = io.BytesIO()
        wb.save(buf)
        data = buf.getvalue()
    info = _write(ctx, p, data)
    total = sum(len(s["rows"]) for s in sheets)
    return _ok(f"Wrote the spreadsheet {_rel(ctx, p)} ({total} rows)", rows=total, **info)


def verify_spreadsheet(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    p = Path(out["path"])
    if not p.is_file():
        return False, "The spreadsheet isn't there"
    if p.suffix.lower() == ".csv":
        n = len(list(csv.reader(io.StringIO(p.read_text()))))
    else:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(str(p), read_only=True)
            n = sum(ws.max_row or 0 for ws in wb.worksheets)
        except Exception as exc:  # noqa: BLE001
            return False, f"The spreadsheet doesn't open: {exc}"
    return n == out["rows"], f"Opens with {n} rows"


# ---- running code and commands ---------------------------------------------------------
def assess_code(a: dict, ctx: ToolContext) -> Assessment:
    if not sandbox.available():
        return Assessment("blocked", "execute", "The macOS sandbox isn't available, so code can't be run safely.")
    return Assessment("routine", "execute", "Runs in the sandbox: no network, can't change your files, "
                                            "writes only to its own run folder.")


def _run_code(ctx: ToolContext, code: str, lang: str) -> dict:
    step_dir = ctx.run_dir / f"step-{ctx.step}"
    step_dir.mkdir(parents=True, exist_ok=True)
    script = step_dir / ("main.py" if lang == "python" else "main.js")
    script.write_text(code)
    argv = sandbox.python_argv(script) if lang == "python" else sandbox.node_argv(script)
    if argv is None:
        raise ToolError("Node.js isn't installed")
    r = sandbox.run(argv, run_dir=step_dir, read=ctx.policy.readable_roots(), timeout=30)
    made = [str(p) for p in step_dir.rglob("*") if p.is_file() and p.name not in ("main.py", "main.js", ".sandbox.sb")
            and "tmp" not in p.relative_to(step_dir).parts]
    status = "timed out after 30 s" if r.timed_out else f"exit code {r.exit_code}"
    text = f"{lang} program, {status}, {r.seconds}s\n--- output ---\n{r.stdout[:4000]}"
    if r.stderr.strip():
        text += f"\n--- errors ---\n{r.stderr[-2000:]}"
    if made:
        text += "\nFiles it wrote: " + ", ".join(_rel(ctx, Path(m)) for m in made)
    return _ok(text, **r.to_dict(), folder=str(step_dir), files=made,
               changed=[{"path": m, "action": "created"} for m in made])


def verify_exit(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    if out.get("timed_out"):
        return False, "It didn't finish in time"
    return out.get("exit_code") == 0, f"Exited with code {out.get('exit_code')}"


READ_ONLY_PROGRAMS = {"ls", "cat", "head", "tail", "wc", "file", "stat", "du", "pwd", "echo", "date", "grep", "egrep",
                      "fgrep", "find", "sort", "uniq", "cut", "diff", "which", "uname", "sw_vers", "uptime", "tree",
                      "md5", "shasum", "basename", "dirname", "realpath", "cal", "whoami", "df"}
READ_ONLY_GIT = {"status", "log", "diff", "show", "branch", "ls-files", "blame", "rev-parse", "describe", "shortlog",
                 "remote", "tag", "config"}
VERSION_ONLY = {"python3", "python", "node", "npm", "git", "java", "javac", "go", "cargo", "rustc", "ruby", "php", "swift"}
NETWORK_PROGRAMS = {"curl", "wget", "ssh", "scp", "sftp", "rsync", "nc", "ncat", "ftp", "telnet", "ping", "pip", "pip3",
                    "npm", "npx", "yarn", "pnpm", "brew", "gem", "cargo", "uv", "uvx", "pipx", "conda", "port",
                    "mas", "softwareupdate", "open", "dig", "nslookup", "host", "mail", "sendmail"}
NETWORK_GIT = {"clone", "fetch", "pull", "push", "ls-remote", "submodule"}
BLOCKED_PROGRAMS = {"sudo", "su", "doas", "passwd", "launchctl", "csrutil", "nvram", "diskutil", "shutdown", "reboot",
                    "halt", "kextload", "kextunload", "spctl", "dscl", "security", "osascript", "systemsetup",
                    "networksetup", "pmset", "tccutil", "chflags", "sandbox-exec", "crontab", "at", "defaults",
                    "killall", "pkill", "kill", "bash", "sh", "zsh", "fish", "csh", "tcsh", "env", "xargs", "eval",
                    "exec", "nohup", "screen", "tmux", "dd", "mkfs", "fdisk", "installer", "hdiutil", "codesign",
                    "xattr", "profiles", "scutil", "socketfilterfw", "fdesetup"}
FILE_CHANGERS = {"rm", "rmdir", "mv", "cp", "ln", "mkdir", "touch", "chmod", "chown", "chgrp", "truncate", "sed",
                 "perl", "tee", "install", "unzip", "tar", "zip", "gzip", "gunzip", "patch", "rsync", "make"}
SHELL_SYNTAX = re.compile(r"[|;&<>`]|\$\(|\$\{")


def _argv(a: dict) -> list[str]:
    try:
        argv = shlex.split(a["command"])
    except ValueError as exc:
        raise ToolError(f"Can't read the command: {exc}") from exc
    if not argv:
        raise ToolError("Empty command")
    return argv


def assess_command(a: dict, ctx: ToolContext) -> Assessment:
    if not sandbox.available():
        return Assessment("blocked", "execute", "The macOS sandbox isn't available, so commands can't be run safely.")
    try:
        argv = _argv(a)
    except ToolError as exc:
        return Assessment("blocked", "execute", str(exc))
    if SHELL_SYNTAX.search(a["command"]):
        return Assessment("blocked", "execute", "Pipes, redirection, chaining and $(…) aren't supported. "
                                                "Use separate steps instead.")
    prog = os.path.basename(argv[0])
    cwd = _path(ctx, a.get("cwd"))
    base = ctx.policy.read(cwd)
    if prog in BLOCKED_PROGRAMS or prog.startswith("python") and len(argv) > 1 and argv[1] == "-c":
        return Assessment("blocked", "execute", f"“{prog}” can change the system or run other programs unchecked, "
                                                "so the agent may not use it. Use run_python for code.")
    sub = argv[1] if len(argv) > 1 else ""
    if prog in NETWORK_PROGRAMS or (prog == "git" and sub in NETWORK_GIT):
        return Assessment("dangerous", "transmit", f"“{' '.join(argv[:2])}” uses the network (downloads, installs or "
                                                   "sends data).")
    paths = [x for x in argv[1:] if not x.startswith("-") and ("/" in x or x.startswith("~") or x == "..")]
    reads = [ctx.policy.read(_path(ctx, x, None) if x.startswith(("/", "~")) else ctx.policy.resolve(x, base=cwd))
             for x in paths]
    read_only = (prog in READ_ONLY_PROGRAMS and not (prog == "find" and any(
        x in ("-exec", "-execdir", "-delete", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls") for x in argv))) \
        or (prog == "git" and sub in READ_ONLY_GIT and not (sub == "config" and any(not x.startswith("--get") and x not in ("-l", "--list") for x in argv[2:]))
            and not (sub in ("branch", "tag", "remote") and any(x in ("-d", "-D", "--delete", "-m", "add", "remove", "rm", "rename", "set-url") for x in argv[2:]))) \
        or (prog in VERSION_ONLY and argv[1:] in (["--version"], ["-v"], ["version"], ["-V"]))
    writes = bool(a.get("changes_files")) or prog in FILE_CHANGERS or (prog == "git" and not read_only) \
        or (prog == "find" and not read_only)
    if read_only:
        out = Assessment("routine", "execute", "A read-only command, run in the sandbox without network access.")
    elif not writes:
        out = Assessment("routine", "execute", f"Runs “{prog}” in the sandbox: it can read your approved folders but "
                                               "can't change any of your files or use the network.")
    else:
        out = Assessment("dangerous", "execute", f"“{prog}” changes files. It runs in the sandbox, where it can only "
                                                 "write to your read-and-write approved folders, with no network.")
    for r in [base, *reads]:
        out = out.worse(r)
    return out


def run_command(a: dict, ctx: ToolContext, assessment: Assessment | None = None) -> dict:
    argv = _argv(a)
    cwd = _path(ctx, a.get("cwd"))
    if not cwd.is_dir():
        raise ToolError(f"{_rel(ctx, cwd)} isn't a folder")
    exe = shutil.which(argv[0], path=sandbox._path_env())
    if not exe:
        raise ToolError(f"“{argv[0]}” isn't installed")
    a2 = assessment or assess_command(a, ctx)
    # Only an approved (non-routine) command gets write access to the read-and-write folders.
    read_only = a2.risk == "routine"
    # Approved commands may also read what they were approved for (outside the folders).
    extra_read = [cwd] if not ctx.policy.root_of(cwd) else []
    step_dir = ctx.run_dir / f"step-{ctx.step}"
    r = sandbox.run([exe, *argv[1:]], run_dir=step_dir, cwd=cwd, read=ctx.policy.readable_roots() + extra_read,
                    write=[] if read_only else ctx.policy.writable_roots(), network=a2.capability == "transmit",
                    timeout=60)
    status = "timed out after 60 s" if r.timed_out else f"exit code {r.exit_code}"
    text = f"$ {a['command']}  ({_rel(ctx, cwd)}, {status})\n{r.stdout[:5000]}"
    if r.stderr.strip():
        text += f"\n--- errors ---\n{r.stderr[-2000:]}"
    return _ok(text, **r.to_dict())


def assess_open(a: dict, ctx: ToolContext) -> Assessment:
    if a.get("path"):
        r = ctx.policy.read(_path(ctx, a["path"]))
        if r.risk == "blocked":
            return r
        return Assessment("sensitive", "control", "Opens a file in its app on your desktop.")
    return desktop.assess_app(ctx.conn, ctx.settings, a.get("app") or "", f"Open {a.get('app')}")


def run_open(a: dict, ctx: ToolContext) -> dict:
    argv = ["/usr/bin/open", str(_path(ctx, a["path"]))] if a.get("path") else ["/usr/bin/open", "-a", a["app"]]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise ToolError(r.stderr.strip() or "It couldn't be opened")
    return _ok(f"Opened {a.get('app') or _rel(ctx, Path(a['path']))}", exit_code=0)


# ---- the app's own information -------------------------------------------------------
def none_routine(why: str):
    return lambda a, ctx: Assessment("routine", "none", why)


COMPOSE_SYSTEM = """You write text for the user's computer tasks (reports, summaries, notes, file contents).
Use ONLY the material given. Never invent names, numbers, dates or facts. If something needed is missing,
write [missing: what]. Write the finished text only: no introduction, no closing remarks, no code fences
unless code was asked for."""


def run_compose(a: dict, ctx: ToolContext) -> dict:
    text = _model(ctx, COMPOSE_SYSTEM, f"TASK:\n{a['instructions']}\n\nMATERIAL:\n{(a['material'] or '(none)')[:14000]}")
    text = re.sub(r"^```\w*\n(.*)\n```$", r"\1", text.strip(), flags=re.S)
    if not text:
        raise ToolError("The model returned nothing")
    return _ok(text, chars=len(text))


def assess_recall(a: dict, ctx: ToolContext) -> Assessment:
    if a.get("include_sensitive"):
        return Assessment("sensitive", "read", "Reads memories you marked as sensitive (restricted personal information).")
    return Assessment("routine", "read", "Reads your confirmed, non-sensitive memories.")


def run_recall(a: dict, ctx: ToolContext) -> dict:
    hits = ctx.memory.search(ctx.conn, a["query"], limit=15) if ctx.memory else []
    keep = [m for m in hits if m["status"] == "confirmed" and (a.get("include_sensitive") or not m["is_sensitive"])]
    text = "\n".join(f"- {m['content']}" for m in keep) or "No confirmed memories match."
    return _ok(f"Memories about “{a['query']}”:\n{text}", count=len(keep))


def run_knowledge(a: dict, ctx: ToolContext) -> dict:
    hits = ctx.knowledge.search(ctx.conn, a["query"], limit=6) if ctx.knowledge else []
    text = "\n\n".join(f"[{h['title']}{', ' + h['location'] if h.get('location') else ''}]\n{h['text'][:1200]}" for h in hits)
    return _ok(f"Knowledge Base results for “{a['query']}”:\n{text or 'Nothing found.'}", count=len(hits))


def run_list_tasks(a: dict, ctx: ToolContext) -> dict:
    from ..productivity import tasks as store
    view = a["view"] if a["view"] in ("open", "today", "upcoming", "someday", "done", "all") else "open"
    items = store.list_tasks(ctx.conn, view)[:60]
    lines = [f"- {t['title']} ({t['due_date'] or 'no date'}{' ' + t['due_time'] if t['due_time'] else ''}"
             f"{', ' + t['priority'] + ' priority' if t['priority'] != 'none' else ''}"
             f"{', OVERDUE' if t['overdue'] else ''}{', ' + t['project_name'] if t['project_name'] else ''})"
             for t in items]
    return _ok(f"Tasks ({view}): {len(items)}\n" + ("\n".join(lines) or "None."), count=len(items))


def run_create_task(a: dict, ctx: ToolContext) -> dict:
    from ..productivity import tasks as store
    try:
        t = store.create(ctx.conn, {k: a[k] for k in ("title", "due_date", "due_time", "priority", "notes") if a.get(k)},
                         [], source="agent")
    except store.TaskError as exc:
        raise ToolError(str(exc)) from exc
    return _ok(f"Added the task “{t['title']}”" + (f" for {t['due_date']}" if t["due_date"] else ""), task_id=t["id"])


def verify_task(a: dict, out: dict, ctx: ToolContext) -> tuple[bool, str]:
    ok = ctx.conn.execute("SELECT 1 FROM tasks WHERE id = ?", (out["task_id"],)).fetchone() is not None
    return ok, "The task is in your list" if ok else "The task wasn't saved"


def run_activity(a: dict, ctx: ToolContext) -> dict:
    days = max(1, min(int(a["days"] or 7), 90))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    c = ctx.conn
    convs = [r[0] for r in c.execute("SELECT title FROM conversations WHERE updated_at >= ? ORDER BY updated_at DESC LIMIT 15", (since,))]
    done = [r[0] for r in c.execute("SELECT title FROM tasks WHERE completed_at >= ? ORDER BY completed_at DESC LIMIT 20", (since,))]
    added = c.execute("SELECT COUNT(*) FROM tasks WHERE created_at >= ?", (since,)).fetchone()[0]
    docs = [r[0] for r in c.execute("SELECT title FROM knowledge_documents WHERE created_at >= ? LIMIT 15", (since,))]
    written = [r[0] for r in c.execute("SELECT title FROM generated_documents WHERE created_at >= ? LIMIT 15", (since,))]
    mems = c.execute("SELECT COUNT(*) FROM memories WHERE created_at >= ?", (since,)).fetchone()[0]
    runs = [f"{r[0]} ({r[1]})" for r in c.execute("SELECT instruction, status FROM agent_executions WHERE created_at >= ? "
                                                   "AND id != ? ORDER BY id DESC LIMIT 10", (since, ctx.execution_id or 0))]
    parts = [f"Activity in the last {days} days:",
             f"Conversations ({len(convs)}): " + ("; ".join(convs) or "none"),
             f"Tasks completed ({len(done)}): " + ("; ".join(done) or "none") + f". Tasks added: {added}.",
             f"Documents imported ({len(docs)}): " + ("; ".join(docs) or "none"),
             f"Documents written ({len(written)}): " + ("; ".join(written) or "none"),
             f"New memories: {mems}.", f"Agent runs ({len(runs)}): " + ("; ".join(runs) or "none")]
    return _ok("\n".join(parts))


def run_remember(a: dict, ctx: ToolContext) -> dict:
    if not ctx.memory:
        raise ToolError("Memory isn't available")
    r = ctx.memory.add(ctx.conn, content=a["content"], category="conversational",
                       source=f"agent:{ctx.execution_id}", status="unconfirmed", confidence=0.6)
    dup = r["duplicate_of"] is not None
    return _ok(("Already remembered: " if dup else "Saved for your review (unconfirmed): ") + r["memory"]["content"],
               memory_id=r["memory"]["id"])


def run_analyse(a: dict, ctx: ToolContext) -> dict:
    root = _path(ctx, a["path"])
    if not root.is_dir():
        raise ToolError(f"{_rel(ctx, root)} isn't a folder")
    info = codebase.analyse(root)
    return _ok(codebase.summary_text(info) + "\n\nFiles:\n" + codebase.outline(root, 80), analysis=info)


# ---- controlling apps and the screen -----------------------------------------------------
def _need_accessibility() -> None:
    if not desktop.accessibility_enabled():
        raise ToolError(desktop.ACCESSIBILITY_HELP)


def _desk(fn):
    """Runs a desktop action, turning its errors into reported tool errors."""
    def wrapped(a: dict, ctx: ToolContext) -> dict:
        try:
            return fn(a, ctx)
        except desktop.DesktopError as exc:
            raise ToolError(str(exc)) from exc
    return wrapped


MESSAGING = {"messages", "mail", "outlook", "microsoft outlook", "slack", "discord", "whatsapp", "telegram", "signal",
             "microsoft teams", "teams", "messenger", "skype", "zoom", "facetime", "wechat", "line", "viber"}


def _app(a: dict) -> str:
    return (a.get("app") or "").strip()


def _element(ctx: ToolContext, a: dict) -> dict | None:
    """The element a step refers to, by number from the last read of that app's window, or by label."""
    data = ctx.windows.get(desktop._norm(_app(a)))
    if not data:
        return None
    els = data.get("elements", [])
    if a.get("element"):
        return next((e for e in els if e["n"] == a["element"]), None)
    if a.get("label"):
        want = a["label"].strip().lower()
        exact = [e for e in els if e["label"].lower() == want]
        return (exact or [e for e in els if want in e["label"].lower()] or [None])[0]
    return None


def assess_read_window(a: dict, ctx: ToolContext) -> Assessment:
    return desktop.assess_app(ctx.conn, ctx.settings, _app(a), f"Read what's in the {_app(a)} window")


def run_read_window(a: dict, ctx: ToolContext) -> dict:
    _need_accessibility()
    data = desktop.read_window(_app(a))
    ctx.windows[desktop._norm(_app(a))] = data
    return _ok(desktop.describe_window(data), window=data)


def assess_click(a: dict, ctx: ToolContext) -> Assessment:
    e = _element(ctx, a)
    label = (e["label"] if e else "") or a.get("label") or ""
    what = f"Click “{label}”" if label else f"Click element {a.get('element')}"
    out = desktop.assess_app(ctx.conn, ctx.settings, _app(a), f"{what} in {_app(a)}", critical_text=label)
    if not e and ctx.windows.get(desktop._norm(_app(a))) is None and out.risk == "routine":
        # Not read yet: the label (and whether it's critical) is checked again when the step runs.
        out = Assessment("routine", out.capability, out.reason + " (checked again before clicking)")
    return out


def run_click(a: dict, ctx: ToolContext) -> dict:
    _need_accessibility()
    if not ctx.windows.get(desktop._norm(_app(a))):
        ctx.windows[desktop._norm(_app(a))] = desktop.read_window(_app(a))
    e = _element(ctx, a)
    if not e:
        raise ToolError("That element wasn't found. Read the window first and use an element number from it.")
    if desktop.CRITICAL.search(e["label"] or "") and not ctx.approved:
        raise ToolError(f"“{e['label']}” needs your approval; the step will be asked again.")
    if e["role"] == "AXSecureTextField":
        raise ToolError("That's a password field; the agent never handles passwords.")
    desktop.click(_app(a), e["path"])
    ctx.windows.pop(desktop._norm(_app(a)), None)  # the window has probably changed
    return _ok(f"Clicked “{e['label'] or e['role']}” in {_app(a)}", element=e)


def assess_type(a: dict, ctx: ToolContext) -> Assessment:
    app = _app(a)
    if desktop._norm(app) in MESSAGING and "\n" in (a.get("text") or ""):
        return desktop.assess_app(ctx.conn, ctx.settings, app, f"Type text in {app}", critical_text="send")
    e = _element(ctx, a)
    if e and e["role"] == "AXSecureTextField":
        return Assessment("blocked", "control", "That's a password field; the agent never types passwords.")
    return desktop.assess_app(ctx.conn, ctx.settings, app, f"Type {len(a.get('text') or '')} characters in {app}")


def run_type(a: dict, ctx: ToolContext) -> dict:
    _need_accessibility()
    e = _element(ctx, a) if (a.get("element") or a.get("label")) else None
    if (a.get("element") or a.get("label")) and not e:
        raise ToolError("That element wasn't found. Read the window first.")
    desktop.type_text(_app(a), a["text"], e["path"] if e else None)
    ctx.windows.pop(desktop._norm(_app(a)), None)
    return _ok(f"Typed {len(a['text'])} characters in {_app(a)}" + (f" into “{e['label']}”" if e and e["label"] else ""))


def assess_keys(a: dict, ctx: ToolContext) -> Assessment:
    app, keys = _app(a), (a.get("keys") or "").lower()
    critical = "send" if (desktop._norm(app) in MESSAGING and keys.split("+")[-1] in ("return", "enter")) else \
        "delete" if desktop.is_critical_key(keys) else ""
    return desktop.assess_app(ctx.conn, ctx.settings, app, f"Press {a.get('keys')} in {app}", critical_text=critical)


def run_keys(a: dict, ctx: ToolContext) -> dict:
    _need_accessibility()
    desktop.press(_app(a), a["keys"])
    ctx.windows.pop(desktop._norm(_app(a)), None)
    return _ok(f"Pressed {a['keys']} in {_app(a)}")


def assess_menu(a: dict, ctx: ToolContext) -> Assessment:
    return desktop.assess_app(ctx.conn, ctx.settings, _app(a), f"Choose {a.get('menu')} in {_app(a)}",
                              critical_text=a.get("menu") or "")


def _menu_path(a: dict) -> list[str]:
    parts = [x.strip() for x in re.split(r">|→", a.get("menu") or "") if x.strip()]
    if len(parts) < 2:
        raise ToolError("Write the menu like “File > New Window”")
    return parts


def run_menu(a: dict, ctx: ToolContext) -> dict:
    _need_accessibility()
    desktop.menu(_app(a), _menu_path(a))
    ctx.windows.pop(desktop._norm(_app(a)), None)
    return _ok(f"Chose {' > '.join(_menu_path(a))} in {_app(a)}")


def run_list_apps(a: dict, ctx: ToolContext) -> dict:
    apps = desktop.running_apps()
    return _ok("Open apps: " + ", ".join(f"{x['name']}{' (in front)' if x['frontmost'] else ''}" for x in apps), apps=apps)


def run_note(a: dict, ctx: ToolContext) -> dict:
    nid = desktop.notes_create(a["title"], a["body"])
    return _ok(f"Created the note “{a['title']}” in Notes", note_id=nid)


def run_event(a: dict, ctx: ToolContext) -> dict:
    out = desktop.calendar_add(a["title"], a["start"], a.get("end"), a.get("calendar"), a.get("notes"))
    cal, _, uid = out.partition("|")
    return _ok(f"Added “{a['title']}” to the {cal} calendar on {a['start']}", event_id=uid, calendar=cal)


def run_events(a: dict, ctx: ToolContext) -> dict:
    days = max(1, min(int(a["days"] or 7), 31))
    events = desktop.calendar_events(days)
    lines = [f"- {e['start'].replace('T', ' ')[:16]}  {e['title']} ({e['calendar']})" for e in events]
    return _ok(f"Calendar, next {days} days: {len(events)} events\n" + ("\n".join(lines) or "Nothing."), events=events)


EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def assess_mail(send: bool):
    def assess(a: dict, ctx: ToolContext) -> Assessment:
        if not EMAIL.match(a.get("to") or ""):
            return Assessment("blocked", "control", "Give one email address to write to.")
        if send:
            out = desktop.assess_app(ctx.conn, ctx.settings, "Mail", f"Send an email to {a.get('to')}",
                                     critical_text="send", capability="transmit")
            return out
        return desktop.assess_app(ctx.conn, ctx.settings, "Mail", f"Write an email draft to {a.get('to')} (not sent)")
    return assess


def run_mail(send: bool):
    def run(a: dict, ctx: ToolContext) -> dict:
        r = desktop.mail_message(a["to"], a["subject"], a["body"], send)
        return _ok(("Sent the email" if r == "sent" else "Opened a draft in Mail (not sent)") + f" to {a['to']}: “{a['subject']}”",
                   state=r)
    return run


def assess_website(a: dict, ctx: ToolContext) -> Assessment:
    url = a.get("url") or ""
    if not re.match(r"^https?://[^\s/$.?#].[^\s]*$", url, re.I):
        return Assessment("blocked", "transmit", "Give a full web address starting with https://")
    return Assessment("sensitive", "transmit", f"Opens {url[:80]} in Safari: your Mac contacts that website.")


def run_website(a: dict, ctx: ToolContext) -> dict:
    desktop.safari_open(a["url"])
    return _ok(f"Opened {a['url']} in Safari")


def verify_value(key: str, note: str):
    return lambda a, out, ctx: (bool(out.get(key)), note if out.get(key) else "The app didn't confirm it")


P = Param
TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("list_folder", "List what's in a folder.", {
        "path": P("string", "folder (relative paths are inside the Workspace)", default="."),
        "recursive": P("boolean", "include subfolders", default=False)},
        _assess_read(), run_list_folder, retry_safe=True),
    Tool("search_files", "Find files by name or by text inside them.", {
        "query": P("string", "text to look for", required=True),
        "folder": P("string", "where to search", default="."),
        "content": P("boolean", "also search inside text files", default=True)},
        _assess_read("folder"), run_search_files, retry_safe=True),
    Tool("read_file", "Read a file's text (text, code, PDF, Word, Excel, CSV).", {
        "path": P("string", "file to read", required=True)}, _assess_read(), run_read_file, retry_safe=True),
    Tool("file_info", "Size, type and date of a file or folder.", {
        "path": P("string", "file or folder", required=True)}, _assess_read(), run_file_info, retry_safe=True),
    Tool("create_folder", "Create a folder.", {"path": P("string", "folder to create", required=True)},
         assess_create_folder, run_create_folder, verify_exists_dir),
    Tool("write_file", "Write a text file (code, Markdown, notes).", {
        "path": P("string", "file to write", required=True), "content": P("string", "full contents", required=True)},
        assess_write_file, run_write_file, verify_sha),
    Tool("move", "Move or rename a file or folder.", {
        "source": P("string", "what to move", required=True),
        "destination": P("string", "new path, or an existing folder to move it into", required=True)},
        assess_move, run_move, verify_move),
    Tool("copy", "Copy a file or folder.", {
        "source": P("string", "what to copy", required=True), "destination": P("string", "where to", required=True)},
        assess_copy, lambda a, ctx: run_move(a, ctx, copy=True), verify_copy),
    Tool("trash", "Move a file or folder to the Trash.", {"path": P("string", "what to remove", required=True)},
         assess_trash, run_trash, verify_trash),
    Tool("create_document", "Write a Word (.docx) or Markdown document from Markdown text.", {
        "path": P("string", "file name, .docx or .md", required=True), "title": P("string", "document title"),
        "content": P("string", "the text, in Markdown", required=True)},
        assess_document, run_document, verify_document),
    Tool("create_spreadsheet", "Write an Excel (.xlsx) or CSV file from rows; the first row is the header.", {
        "path": P("string", "file name, .xlsx or .csv", required=True),
        "rows": P("array", "list of rows, each a list of cells"),
        "sheets": P("array", "or several sheets: [{name, rows}]")},
        assess_spreadsheet, run_spreadsheet, verify_spreadsheet),
    Tool("run_python", "Run Python 3 code in the sandbox (no network; files it writes go to its run folder).", {
        "code": P("string", "the program", required=True)},
        assess_code, lambda a, ctx: _run_code(ctx, a["code"], "python"), verify_exit),
    Tool("run_javascript", "Run JavaScript (Node.js) in the sandbox.", {"code": P("string", "the program", required=True)},
         assess_code, lambda a, ctx: _run_code(ctx, a["code"], "javascript"), verify_exit),
    Tool("run_command", "Run one terminal command (no pipes) in the sandbox, e.g. ls, git status, python -m pytest. "
         "It can read your approved folders; set changes_files only if it must change files there (then it asks).", {
        "command": P("string", "the command", required=True), "cwd": P("string", "folder to run it in", default="."),
        "changes_files": P("boolean", "the command must create or change files in the folder", default=False)},
        assess_command, run_command, verify_exit),
    Tool("open_app", "Open (or bring to the front) an app, or open a file in its app.", {
        "app": P("string", "app name, e.g. Calculator"), "path": P("string", "or a file to open")},
        assess_open, run_open),
    Tool("list_apps", "List the apps that are open.", {},
         lambda a, ctx: Assessment("routine", "read", "Lists the names of open apps."), _desk(run_list_apps), retry_safe=True),
    Tool("read_window", "Read the buttons, fields and text in an app's window; elements get numbers to click.", {
        "app": P("string", "app name as shown in the menu bar", required=True)},
        assess_read_window, _desk(run_read_window), verify_value("window", "Window read"), retry_safe=True),
    Tool("click", "Click a button, link or item: by its number from read_window, or by its label.", {
        "app": P("string", "app", required=True), "element": P("integer", "element number from read_window"),
        "label": P("string", "or the element's label")}, assess_click, _desk(run_click)),
    Tool("type_text", "Type text into an app (into the focused field, or an element number).", {
        "app": P("string", "app", required=True), "text": P("string", "what to type", required=True),
        "element": P("integer", "field number from read_window"), "label": P("string", "or the field's label")},
        assess_type, _desk(run_type)),
    Tool("press_keys", "Press a key or shortcut in an app, e.g. “return”, “cmd+n”, “cmd+shift+s”.", {
        "app": P("string", "app", required=True), "keys": P("string", "the keys", required=True)},
        assess_keys, _desk(run_keys)),
    Tool("choose_menu", "Choose a menu item, written “File > New Window”.", {
        "app": P("string", "app", required=True), "menu": P("string", "menu path", required=True)},
        assess_menu, _desk(run_menu)),
    Tool("create_note", "Create a note in Apple Notes.", {
        "title": P("string", "title", required=True), "body": P("string", "text", required=True)},
        lambda a, ctx: desktop.assess_app(ctx.conn, ctx.settings, "Notes", "Create a note"), _desk(run_note),
        verify_value("note_id", "Notes confirmed the new note")),
    Tool("add_calendar_event", "Add an event to Apple Calendar.", {
        "title": P("string", "event", required=True), "start": P("string", "YYYY-MM-DDTHH:MM", required=True),
        "end": P("string", "YYYY-MM-DDTHH:MM (default: one hour)"), "calendar": P("string", "calendar name"),
        "notes": P("string", "details")},
        lambda a, ctx: desktop.assess_app(ctx.conn, ctx.settings, "Calendar", f"Add “{a.get('title')}” to your calendar"),
        _desk(run_event), verify_value("event_id", "Calendar confirmed the event")),
    Tool("list_calendar_events", "Read upcoming events from Apple Calendar.", {"days": P("integer", "how many days", default=7)},
         lambda a, ctx: desktop.assess_app(ctx.conn, ctx.settings, "Calendar", "Read your calendar"), _desk(run_events),
         retry_safe=True),
    Tool("draft_email", "Open a new email draft in Apple Mail (it is NOT sent).", {
        "to": P("string", "address", required=True), "subject": P("string", "subject", required=True),
        "body": P("string", "text", required=True)}, assess_mail(False), _desk(run_mail(False)),
        verify_value("state", "Mail opened the draft")),
    Tool("send_email", "Send an email with Apple Mail (always asks you first).", {
        "to": P("string", "address", required=True), "subject": P("string", "subject", required=True),
        "body": P("string", "text", required=True)}, assess_mail(True), _desk(run_mail(True)),
        verify_value("state", "Mail reported it sent")),
    Tool("open_website", "Open a web page in Safari (asks first: your Mac contacts the site).", {
        "url": P("string", "https://…", required=True)}, assess_website, _desk(run_website)),
    Tool("music", "Control Apple Music: play, pause, next, previous.", {"action": P("string", "play, pause, next, previous", required=True)},
         lambda a, ctx: desktop.assess_app(ctx.conn, ctx.settings, "Music", f"{(a.get('action') or '').capitalize()} music"),
         _desk(lambda a, ctx: _ok(f"Music: {a['action']}", state=desktop.music(a["action"]) or "ok"))),
    Tool("quit_app", "Quit an app (asks first: unsaved work could be lost).", {"app": P("string", "app", required=True)},
         lambda a, ctx: desktop.assess_app(ctx.conn, ctx.settings, _app(a), f"Quit {_app(a)}",
                                           always_ask="Quitting an app can lose unsaved work."),
         _desk(lambda a, ctx: (desktop.quit_app(_app(a)), _ok(f"Quit {_app(a)}"))[1])),
    Tool("compose", "Have the AI write text (a report, summary, list) from material, e.g. an earlier step's output.", {
        "instructions": P("string", "what to write", required=True),
        "material": P("string", "facts to use, e.g. {{step 1}}", default="")},
        none_routine("Writing text with the local model; nothing leaves this Mac."), run_compose),
    Tool("recall_memories", "Look up what you know about the user (confirmed memories).", {
        "query": P("string", "topic", required=True), "include_sensitive": P("boolean", "include sensitive ones", default=False)},
        assess_recall, run_recall, retry_safe=True),
    Tool("search_knowledge", "Search the user's Knowledge Base documents.", {"query": P("string", "question or topic", required=True)},
         lambda a, ctx: Assessment("routine", "read", "Searches your imported documents."), run_knowledge, retry_safe=True),
    Tool("list_tasks", "List the user's tasks.", {"view": P("string", "today, upcoming, open, done or all", default="today")},
         lambda a, ctx: Assessment("routine", "read", "Reads your task list."), run_list_tasks, retry_safe=True),
    Tool("create_task", "Add a task to the user's task list.", {
        "title": P("string", "task", required=True), "due_date": P("string", "YYYY-MM-DD"), "due_time": P("string", "HH:MM"),
        "priority": P("string", "none, low, medium or high", default="none"), "notes": P("string", "details")},
        none_routine("Adds a task to your list (you can edit or delete it)."), run_create_task, verify_task),
    Tool("recent_activity", "Summarise what the user did in the app recently.", {"days": P("integer", "how many days", default=7)},
         lambda a, ctx: Assessment("routine", "read", "Reads your recent app activity."), run_activity, retry_safe=True),
    Tool("remember", "Save something to memory for the user to confirm.", {"content": P("string", "the fact", required=True)},
         none_routine("Saved as unconfirmed: you confirm it in the Memory Centre."), run_remember),
    Tool("analyse_project", "Describe a code project: languages, frameworks, structure, git state.", {
        "path": P("string", "project folder", required=True)}, _assess_read(), run_analyse, retry_safe=True),
]}


def catalog() -> list[dict]:
    return [{"name": t.name, "summary": t.summary,
             "params": {k: {"type": p.type, "description": p.description, "required": p.required} for k, p in t.params.items()}}
            for t in TOOLS.values()]


def assess(tool: Tool, args: dict, ctx: ToolContext) -> Assessment:
    try:
        a = tool.assess(args, ctx)
    except (ToolError, PolicyError) as exc:
        return Assessment("blocked", "none", str(exc))
    return ctx.policy.apply_settings(a)
