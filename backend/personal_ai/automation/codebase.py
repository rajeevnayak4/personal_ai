"""Understanding a code folder without changing it: structure, languages, frameworks,
git state, and finding the files that matter for a question."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", ".nuxt",
             "target", ".idea", ".vscode", ".pytest_cache", ".mypy_cache", ".ruff_cache", "coverage", ".gradle",
             ".tox", "Pods", ".cache", ".turbo", "out", ".parcel-cache", ".svelte-kit", "vendor"}
LANGUAGES = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".java": "Java", ".kt": "Kotlin", ".swift": "Swift",
    ".c": "C", ".h": "C", ".cpp": "C++", ".cc": "C++", ".hpp": "C++", ".cs": "C#", ".go": "Go", ".rs": "Rust",
    ".rb": "Ruby", ".php": "PHP", ".sql": "SQL", ".sh": "Shell", ".zsh": "Shell", ".html": "HTML",
    ".css": "CSS", ".scss": "CSS", ".vue": "Vue", ".svelte": "Svelte", ".dart": "Dart", ".r": "R",
    ".scala": "Scala", ".lua": "Lua", ".m": "Objective-C",
}
TEXT_EXTS = set(LANGUAGES) | {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".env.example",
                              ".gradle", ".properties", ".csv", ".rst", ".lock", ".dockerfile", ".graphql", ".prisma"}
TEXT_NAMES = {"Dockerfile", "Makefile", "Procfile", "Gemfile", "LICENSE", "README", ".gitignore", "requirements.txt"}
MANIFESTS = ("package.json", "pyproject.toml", "requirements.txt", "setup.py", "pom.xml", "build.gradle",
             "build.gradle.kts", "Cargo.toml", "go.mod", "Gemfile", "composer.json", "pubspec.yaml", "Package.swift")
FRAMEWORK_HINTS = {
    "react": "React", "next": "Next.js", "vue": "Vue", "svelte": "Svelte", "@angular/core": "Angular",
    "express": "Express", "fastify": "Fastify", "electron": "Electron", "vite": "Vite", "typescript": "TypeScript",
    "jest": "Jest", "vitest": "Vitest", "tailwindcss": "Tailwind", "fastapi": "FastAPI", "django": "Django",
    "flask": "Flask", "pytest": "pytest", "numpy": "NumPy", "pandas": "pandas", "sqlalchemy": "SQLAlchemy",
    "spring-boot": "Spring Boot", "torch": "PyTorch", "streamlit": "Streamlit",
}
MAX_FILE = 512 * 1024


def is_text(path: Path) -> bool:
    return path.suffix.lower() in TEXT_EXTS or path.name in TEXT_NAMES


def language_of(path: Path) -> str | None:
    if path.name == "Dockerfile":
        return "Docker"
    return LANGUAGES.get(path.suffix.lower())


def walk(root: Path, limit: int = 5000):
    """Files under ``root``, skipping dependencies, build output and hidden folders."""
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith(".") and name not in (".gitignore", ".env.example"):
                continue
            yield Path(dirpath) / name
            count += 1
            if count >= limit:
                return


def tree(root: Path, path: Path | None = None) -> list[dict]:
    """One folder level, folders first."""
    base = path or root
    out = []
    try:
        entries = sorted(os.scandir(base), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
    except OSError:
        return []
    for e in entries:
        if e.name.startswith(".") and e.name not in (".gitignore", ".env.example"):
            continue
        if e.is_dir(follow_symlinks=False):
            if e.name in SKIP_DIRS:
                continue
            out.append({"name": e.name, "path": e.path, "type": "folder"})
        elif e.is_file(follow_symlinks=False):
            p = Path(e.path)
            out.append({"name": e.name, "path": e.path, "type": "file", "size": e.stat().st_size,
                        "language": language_of(p), "text": is_text(p)})
    return out


def git(root: Path, *args: str) -> str | None:
    if not (root / ".git").exists():
        return None
    try:
        r = subprocess.run(["git", "-C", str(root), "--no-pager", *args], capture_output=True, text=True, timeout=10,
                           env={"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "HOME": str(root)})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def analyse(root: Path) -> dict:
    """Facts about a project, found by reading files (no AI involved)."""
    langs: Counter[str] = Counter()
    lines: Counter[str] = Counter()
    files = 0
    biggest: list[tuple[int, str]] = []
    for p in walk(root):
        files += 1
        lang = language_of(p)
        if not lang:
            continue
        langs[lang] += 1
        try:
            size = p.stat().st_size
            if size <= MAX_FILE:
                n = p.read_bytes().count(b"\n")
                lines[lang] += n
                biggest.append((n, str(p.relative_to(root))))
        except OSError:
            continue
    manifests = [m for m in MANIFESTS if (root / m).is_file()]
    frameworks: set[str] = set()
    deps: dict[str, list[str]] = {}
    if (root / "package.json").is_file():
        try:
            pkg = json.loads((root / "package.json").read_text())
            names = list((pkg.get("dependencies") or {}).keys()) + list((pkg.get("devDependencies") or {}).keys())
            deps["package.json"] = names[:60]
            frameworks |= {v for k, v in FRAMEWORK_HINTS.items() if k in names}
        except (ValueError, OSError):
            pass
    for f in ("pyproject.toml", "requirements.txt"):
        if (root / f).is_file():
            text = (root / f).read_text(errors="ignore")[:20000].lower()
            names = sorted(set(re.findall(r"^\s*\"?([a-z0-9_.\-]+)\s*(?:[<>=~!\[;\"]|$)", text, re.M)))
            deps[f] = names[:60]
            frameworks |= {v for k, v in FRAMEWORK_HINTS.items() if re.search(rf"\b{re.escape(k)}\b", text)}
    if (root / "pom.xml").is_file() or any((root / g).is_file() for g in ("build.gradle", "build.gradle.kts")):
        text = " ".join((root / g).read_text(errors="ignore")[:20000] for g in ("pom.xml", "build.gradle", "build.gradle.kts")
                        if (root / g).is_file())
        frameworks |= {v for k, v in FRAMEWORK_HINTS.items() if k in text}
    readme = next((root / n for n in ("README.md", "README.rst", "README.txt", "README") if (root / n).is_file()), None)
    entry = [str(p.relative_to(root)) for p in (root / n for n in (
        "main.py", "app.py", "manage.py", "src/main.py", "index.js", "src/index.js", "src/index.ts", "src/main.ts",
        "src/main.tsx", "src/App.tsx", "server.js", "src/main/java")) if p.exists()]
    git_info = None
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch is not None:
        status = git(root, "status", "--porcelain") or ""
        git_info = {"branch": branch, "changed_files": len([ln for ln in status.splitlines() if ln.strip()]),
                    "recent_commits": (git(root, "log", "-5", "--pretty=format:%h %ad %s", "--date=short") or "").splitlines()}
    tests = sum(1 for p in walk(root) if re.search(r"(^test_|_test\.|\.test\.|\.spec\.|Test\.java$)", p.name))
    return {
        "path": str(root), "name": root.name, "files": files, "languages": dict(langs.most_common()),
        "lines": dict(lines.most_common()), "manifests": manifests, "frameworks": sorted(frameworks),
        "dependencies": deps, "readme": str(readme.relative_to(root)) if readme else None, "entry_points": entry,
        "largest_files": [{"path": p, "lines": n} for n, p in sorted(biggest, reverse=True)[:8]],
        "test_files": tests, "git": git_info,
    }


def summary_text(a: dict) -> str:
    parts = [f"Project {a['name']}: {a['files']} files."]
    if a["languages"]:
        parts.append("Languages: " + ", ".join(f"{k} ({v} files, {a['lines'].get(k, 0)} lines)" for k, v in a["languages"].items()) + ".")
    if a["frameworks"]:
        parts.append("Frameworks/tools: " + ", ".join(a["frameworks"]) + ".")
    if a["manifests"]:
        parts.append("Manifests: " + ", ".join(a["manifests"]) + ".")
    if a["entry_points"]:
        parts.append("Likely entry points: " + ", ".join(a["entry_points"]) + ".")
    parts.append(f"Test files: {a['test_files']}.")
    if a["git"]:
        g = a["git"]
        parts.append(f"Git branch {g['branch']}, {g['changed_files']} changed files. Recent commits: " + "; ".join(g["recent_commits"]))
    return " ".join(parts)


def outline(root: Path, max_lines: int = 120) -> str:
    """An indented file list for the model."""
    out = []
    for p in walk(root, 2000):
        rel = p.relative_to(root)
        out.append(str(rel))
        if len(out) >= max_lines:
            out.append("…")
            break
    return "\n".join(out)


WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
STOP = {"the", "and", "for", "this", "that", "with", "what", "does", "how", "why", "where", "which", "code", "file",
        "function", "explain", "fix", "bug", "error", "make", "add", "use", "can", "you", "are", "into", "from", "there",
        "when", "should", "would", "could", "please", "about", "work", "works", "project", "write", "change"}


def relevant_files(root: Path, question: str, limit: int = 4) -> list[Path]:
    """Files whose names or contents mention the question's words (a keyword search, not AI)."""
    words = {w.lower() for w in WORD.findall(question)} - STOP
    if not words:
        return []
    scored = []
    for p in walk(root, 3000):
        if not is_text(p) or p.suffix.lower() in (".lock", ".csv"):
            continue
        try:
            if p.stat().st_size > MAX_FILE:
                continue
            text = p.read_text(errors="ignore").lower()
        except OSError:
            continue
        name = p.name.lower()
        score = sum(5 for w in words if w in name) + sum(min(text.count(w), 5) for w in words)
        if score:
            scored.append((score, p))
    scored.sort(key=lambda x: -x[0])
    return [p for _, p in scored[:limit]]
