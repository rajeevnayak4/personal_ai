"""Developer Centre: a coding assistant that reads the user's projects.

Reading is limited to approved folders. Changes are only ever *proposed*: the
model writes a new version of one file, the user sees the diff, and the file
is written only when they press Apply (in a read-and-write approved folder;
the old version is kept). Code runs only in the sandbox.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import secrets
import time
from collections.abc import AsyncIterator
from pathlib import Path

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from ..automation import codebase

MODES = {
    "question": "Answer the question about this project.",
    "explain": "Explain what the code does, step by step, for someone new to it.",
    "debug": "Find the cause of the problem. Point to the exact file and line, explain why, and show the smallest fix.",
    "refactor": "Suggest a cleaner version without changing behaviour. Show the changed code and explain each change.",
    "generate": "Write the new code asked for, fitting the project's existing structure, style and libraries.",
    "review": "Review the code: bugs first, then risky patterns, then readability. Be specific.",
    "sql": "Help with the database: design tables or write SQL. Explain indexes and constraints.",
    "git": "Help with Git and GitHub: give the exact commands and explain what each does. Warn before anything "
           "that rewrites history or deletes work.",
}

SYSTEM = """You are a careful senior software developer helping the user with their own project "{name}".
{task}
Rules:
- Use the project facts and files below. Refer to files by their path (and line numbers when useful).
- Don't invent files, functions or libraries that aren't shown. If you need to see another file, say which one.
- Prefer the smallest change that works. Keep the project's existing structure, style and dependencies.
- Use fenced code blocks with the language name.
- You can't change files or run commands yourself: the user applies changes in the app.

PROJECT FACTS:
{facts}

FILES IN THE PROJECT (partial):
{outline}"""

EDIT_SYSTEM = """You edit one file of the user's project. Return the COMPLETE new contents of the file and nothing
else: no explanation, no code fences. Change only what the instruction needs; keep everything else exactly as it is
(formatting, comments, order)."""

MAX_CONTEXT_CHARS = 16_000
MAX_EDIT_CHARS = 24_000


def numbered(text: str) -> str:
    return "\n".join(f"{i:4} {line}" for i, line in enumerate(text.splitlines(), 1))


def strip_fences(text: str) -> str:
    t = text.strip("\n")
    m = re.match(r"^```[\w+-]*\n(.*?)\n?```\s*$", t, re.S)
    return m.group(1) + "\n" if m else text


def diff(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        fromfile=f"a/{name}", tofile=f"b/{name}", n=3))


class DeveloperAssistant:
    def __init__(self, provider: AIProvider):
        self.provider = provider
        self.proposals: dict[str, dict] = {}

    def context(self, root: Path, question: str, files: list[Path]) -> tuple[str, list[str]]:
        chosen = list(files) or codebase.relevant_files(root, question, 3)
        parts, used, total = [], [], 0
        for f in chosen:
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            room = MAX_CONTEXT_CHARS - total
            if room < 500:
                break
            snippet = text[: min(room, 8000)]
            rel = str(f.relative_to(root))
            parts.append(f"--- {rel} ---\n{numbered(snippet)}" + ("\n[…file continues]" if len(text) > len(snippet) else ""))
            used.append(rel)
            total += len(snippet)
        return "\n\n".join(parts), used

    async def ask(self, model: str, root: Path, question: str, mode: str, files: list[Path],
                  history: list[dict]) -> AsyncIterator[dict]:
        info = codebase.analyse(root)
        material, used = self.context(root, question, files)
        system = SYSTEM.format(name=root.name, task=MODES.get(mode, MODES["question"]),
                               facts=codebase.summary_text(info), outline=codebase.outline(root, 60))
        yield {"type": "context", "files": used, "auto": not files, "model": model}
        msgs = [ChatMessage("system", system)]
        for h in history[-6:]:
            if h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
                msgs.append(ChatMessage(h["role"], h["content"][:4000]))
        msgs.append(ChatMessage("user", (f"FILES:\n{material}\n\n" if material else "") + f"REQUEST ({mode}):\n{question}"))
        try:
            async for c in self.provider.chat_stream(model, msgs, GenerationOptions(
                    temperature=0.2, context_length=8192, max_tokens=1800, keep_alive="15m")):
                if c.content:
                    yield {"type": "token", "content": c.content}
        except ProviderError as exc:
            yield {"type": "error", "detail": str(exc)}
            return
        yield {"type": "done"}

    async def propose(self, model: str, root: Path, file: Path, instruction: str) -> AsyncIterator[dict]:
        old = file.read_text(errors="strict")
        if len(old) > MAX_EDIT_CHARS:
            yield {"type": "error", "detail": "This file is too long to rewrite safely with the local model "
                                              f"(over {MAX_EDIT_CHARS:,} characters). Ask for the change instead."}
            return
        rel = str(file.relative_to(root))
        yield {"type": "start", "file": rel, "model": model}
        parts: list[str] = []
        try:
            async for c in self.provider.chat_stream(model, [
                ChatMessage("system", EDIT_SYSTEM),
                ChatMessage("user", f"FILE {rel}:\n{old}\n\nINSTRUCTION:\n{instruction}"),
            ], GenerationOptions(temperature=0.1, context_length=16384, max_tokens=8000, keep_alive="15m")):
                if c.content:
                    parts.append(c.content)
                    yield {"type": "token", "content": c.content}
        except ProviderError as exc:
            yield {"type": "error", "detail": str(exc)}
            return
        new = strip_fences("".join(parts))
        if old.endswith("\n") and not new.endswith("\n"):
            new += "\n"
        d = diff(old, new, rel)
        if not d:
            yield {"type": "error", "detail": "The model didn't change anything."}
            return
        pid = secrets.token_hex(8)
        self.proposals[pid] = {"id": pid, "path": str(file), "root": str(root), "file": rel, "content": new,
                               "base_sha": hashlib.sha256(old.encode()).hexdigest(), "created": time.time(),
                               "instruction": instruction}
        for k in sorted(self.proposals, key=lambda k: self.proposals[k]["created"])[:-20]:
            self.proposals.pop(k, None)
        added = sum(1 for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in d.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        yield {"type": "done", "proposal": {"id": pid, "file": rel, "diff": d, "added": added, "removed": removed,
                                            "shrunk": len(new) < len(old) * 0.6}}
