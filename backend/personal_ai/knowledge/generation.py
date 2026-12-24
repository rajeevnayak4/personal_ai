"""Writing documents (resumes, cover letters, reports, emails) from the user's own information.

The model gets only: confirmed memories, passages from documents the user
picked, and the user's instructions. Anything a document needs but the facts
don't contain must become a visible ``[placeholder]``. Afterwards two checks
that don't depend on the model list what the user should verify: names and
numbers that appear in none of those sources, and statements made mostly of
words the sources never use.
"""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from ..core.profile import get_profile
from ..core.settings import get_settings
from ..database import connect
from ..memory import repository as mem_repo
from ..memory.safety import STOPWORDS
from ..memory.service import RELEVANT, MemoryService
from . import repository as kb_repo
from .service import KnowledgeService

log = logging.getLogger("personal_ai.writer")

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
KINDS = {
    "resume": ("Resume", "A resume/CV in Markdown: name as the title, a short profile, then sections such as "
               "Experience, Education, Skills and Projects, with the most relevant facts first. Use bullet points. "
               "Leave out sections you have no facts for, except contact details, which use placeholders."),
    "cover_letter": ("Cover letter", "A one-page cover letter: greeting, three or four short paragraphs linking the "
                     "user's real experience to what the instructions ask for, and a sign-off with the user's name."),
    "report": ("Report", "A structured report with a title, a short summary, headed sections and, if useful, a "
               "conclusion. Base every statement on the facts or passages; cite passages as [1], [2]."),
    "email": ("Email", "An email: a line starting 'Subject:', a greeting, a concise body and a sign-off with the "
              "user's name. Keep it short and polite."),
    "other": ("Document", "The document described in the instructions."),
}
MAX_FACTS = 80
MAX_PASSAGE_CHARS = 6000
MIN_CONTEXT = 8192  # facts + passages + a job advert don't fit in 4096 tokens

SYSTEM = """You write documents for the user, using ONLY the information given to you.
Rules:
1. Never invent anything about the user: no names, employers, job titles, dates, numbers, grades, qualifications,
   courses, tools, skills, duties, achievements or contact details that are not in the FACTS or PASSAGES. Don't pad
   with generic claims such as "collaborated with cross-functional teams" unless a fact says so.
2. If the document needs something that isn't given, write a placeholder in square brackets that says what is
   missing, e.g. [Your phone number], [Company name], [Date you started at Xero]. Never fill it in yourself.
3. The INSTRUCTIONS may include a job advert or a brief. Use it to choose and tailor what to include, but never
   claim the user has a skill or experience only because the advert mentions it.
4. You may rephrase, organise, summarise and choose which facts to use.
5. Write in Markdown. Output only the document itself, with no introduction or comments before or after it.

What to write: {guide}"""

PLACEHOLDER = re.compile(r"\[[^\]\n]{2,80}\]")


class WriterError(ValueError):
    pass


# ---- the check that doesn't depend on the model --------------------------
@lru_cache(maxsize=1)
def _common_words() -> frozenset[str]:
    """Ordinary English words (lowercase entries of the system dictionary)."""
    words = set(STOPWORDS)
    path = Path("/usr/share/dict/words")
    if path.exists():
        for line in path.read_text(errors="ignore").splitlines():
            if line and line[0].islower():
                words.add(line.strip())
    words.update("""dear sincerely regards experience education skills summary profile objective references
        projects certifications languages interests contact professional employment history achievements
        responsibilities subject hello hi thanks best kind yours faithfully introduction conclusion background
        findings overview results next steps email phone address linkedin github portfolio cv resume
        bachelor master degree university college school ltd inc pty""".split())
    return frozenset(words)


def _stem(word: str) -> str:
    return word.lower()[:5]


def _is_common(word: str, common: frozenset[str]) -> bool:
    """Dictionary word, allowing for plurals and -ed/-ing/-ly forms."""
    w = re.sub(r"'s$", "", word.lower())
    if w in common:
        return True
    for suffix, repl in (("ies", "y"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("d", ""), ("ing", ""),
                         ("ing", "e"), ("ly", ""), ("er", ""), ("ers", "")):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            base = w[: -len(suffix)] + repl
            if base in common or (len(base) > 3 and base[-1] == base[-2] and base[:-1] in common):
                return True
    return False


LETTER_WORDS = {"dear", "hiring", "manager", "sir", "madam", "team", "recruiter", "recruitment", "kind", "regards",
                "best", "yours", "sincerely", "faithfully", "warm", "wishes", "hello", "hi", "thank", "you"}
LETTER_LINE = re.compile(r"^(dear|hi|hello|to whom|kind regards|best regards|regards|yours|sincerely|thank you|"
                         r"thanks|warm regards|best wishes)\b", re.I)


# A statement is "supported" when at least this share of its meaningful words
# appear somewhere in the user's facts, chosen passages or instructions.
SUPPORTED_SHARE = 0.4


def unsupported_statements(text: str, sources: str) -> list[str]:
    """Sentences and bullet points whose content isn't found in the sources.

    The model may phrase things freely, but a statement made mostly of words
    the sources never use ("Collaborated with cross-functional teams…") is
    probably invented, so it is listed for the user to check.
    """
    known = {w.lower()[:4] for w in re.findall(r"[A-Za-z]{3,}", sources)}
    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith(("#", "|", "Subject:")) or re.fullmatch(r"[-*_]{3,}", line):
            continue
        body = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line)
        if LETTER_LINE.match(body):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", body):
            plain = PLACEHOLDER.sub(" ", sentence)
            words = [w for w in re.findall(r"[A-Za-z][a-z'-]{3,}|[A-Z][A-Za-z]{2,}", plain)
                     if w.lower() not in STOPWORDS]
            if len(words) < 4:
                continue  # greetings, sign-offs, labels
            share = sum(w.lower()[:4] in known for w in words) / len(words)
            if share < SUPPORTED_SHARE:
                out.append(sentence.strip()[:300])
    return out[:30]


def unverified_details(text: str, sources: str) -> list[str]:
    """Names and numbers in ``text`` that none of the sources mention.

    A capitalised word in the middle of a sentence is treated as a name even
    if it is also a dictionary word ("Redux", "Data Structures"); at the start
    of a sentence or in a heading only non-dictionary words count.
    """
    text = PLACEHOLDER.sub(" ", text)
    known_words = {_stem(w) for w in re.findall(r"[A-Za-z][\w'&-]*", sources)}
    known_numbers = set(re.findall(r"\d+", sources))
    common = _common_words()
    found: dict[str, None] = {}
    for line in text.split("\n"):
        heading = line.lstrip().startswith("#")
        body = re.sub(r"^\s*(?:#+|[-*+]|\d+[.)])\s+", "", line)
        for m in re.finditer(r"\d[\d,.:/%-]*\d%?|\d%?|[A-Z][\w'&-]*(?:[ \t]+[A-Z][\w'&-]*)*", body):
            token = m.group(0).strip(".,:-'")
            if not token:
                continue
            if token[0].isdigit():
                if len(token) > 1 and not all(d in known_numbers for d in re.findall(r"\d+", token)):
                    found[token] = None
                continue
            before = body[:m.start()].rstrip()
            sentence_start = not before or before[-1] in ".!?(\"“"
            unknown = []
            for i, w in enumerate(token.split()):
                if len(w) < 2 or _stem(w) in known_words:
                    continue
                if (heading or (sentence_start and i == 0)) and _is_common(w, common):
                    continue
                if w.lower() in STOPWORDS or w.lower() in LETTER_WORDS or w in ("I", "I'm", "I've", "I'd", "I'll"):
                    continue
                unknown.append(w)
            if unknown:
                found[token if len(token.split()) <= 4 else " ".join(unknown)] = None
    return list(found)[:40]


def placeholders(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0) for m in PLACEHOLDER.finditer(text)
                              if not re.fullmatch(r"\[\d+\]", m.group(0))))[:40]


# ---- storage -------------------------------------------------------------
def _row(r: sqlite3.Row | None) -> dict | None:
    if not r:
        return None
    d = dict(r)
    d["sources"] = json.loads(d["sources"]) if d.get("sources") else {}
    return d


def get(conn: sqlite3.Connection, doc_id: int) -> dict | None:
    return _row(conn.execute("SELECT * FROM generated_documents WHERE id = ?", (doc_id,)).fetchone())


def list_all(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT id, kind, title, model, created_at, updated_at, length(content) AS chars "
                        "FROM generated_documents ORDER BY updated_at DESC, id DESC").fetchall()
    return [dict(r) for r in rows]


def delete(conn: sqlite3.Connection, doc_id: int) -> bool:
    cur = conn.execute("DELETE FROM generated_documents WHERE id = ?", (doc_id,))
    conn.commit()
    return cur.rowcount > 0


class DocumentWriter:
    def __init__(self, provider: AIProvider, db_path: Path, memory: MemoryService, knowledge: KnowledgeService):
        self.provider = provider
        self.db_path = db_path
        self.memory = memory
        self.knowledge = knowledge

    # ---- gathering facts --------------------------------------------------
    def facts(self, conn: sqlite3.Connection, kind: str, instructions: str, include_sensitive: bool) -> list[dict]:
        confirmed = [m for m in mem_repo.list_memories(conn, status="confirmed", limit=2000)
                     if include_sensitive or not m["is_sensitive"]]
        chosen: dict[int, dict] = {}
        # Everything personal (background, work, education, skills, goals) suits a resume or letter.
        if kind in ("resume", "cover_letter", "email"):
            for m in confirmed:
                if m["category"] == "personal":
                    chosen[m["id"]] = m
        query = instructions.strip() or KINDS[kind][0]
        allowed = {m["id"] for m in confirmed}
        for m, score in self.memory.similar(conn, query[:2000], k=40, kind="query"):
            if m["id"] in allowed and score >= RELEVANT:
                chosen.setdefault(m["id"], m)
        if not chosen and kind in ("report", "other"):
            for m in confirmed[:20]:
                chosen[m["id"]] = m
        return list(chosen.values())[:MAX_FACTS]

    def passages(self, conn: sqlite3.Connection, doc_ids: list[int], instructions: str) -> list[dict]:
        if not doc_ids:
            return []
        hits = self.knowledge.search(conn, instructions, doc_ids, limit=12) if instructions.strip() else []
        if not hits:  # no instructions, or nothing matched: the start of each document
            per = max(1, 8 // len(doc_ids))
            for d in doc_ids:
                doc = kb_repo.get(conn, d)
                hits += [{**c, "title": doc["title"]} for c in kb_repo.chunks(conn, d, limit=per)] if doc else []
        out, used = [], 0
        for h in hits:
            if used + len(h["content"]) > MAX_PASSAGE_CHARS and out:
                break
            used += len(h["content"])
            out.append({"n": len(out) + 1, "chunk_id": h["id"], "document_id": h["document_id"],
                        "title": h["title"], "location": h.get("location"), "content": h["content"]})
        return out

    @staticmethod
    def source_text(name: str | None, facts: list[dict], passages: list[dict], instructions: str, title: str) -> str:
        return "\n".join([name or "", title, instructions, *(f["content"] for f in facts),
                          *(p["content"] for p in passages)])

    # ---- writing ------------------------------------------------------------
    async def generate(self, kind: str, title: str | None, instructions: str, doc_ids: list[int],
                       include_sensitive: bool, model: str) -> AsyncIterator[dict]:
        if kind not in KINDS:
            raise WriterError(f"Unknown document type: {kind}")
        conn = connect(self.db_path)
        try:
            missing = [d for d in doc_ids if not kb_repo.get(conn, d)]
            if missing:
                yield {"type": "error", "detail": "Some selected documents no longer exist."}
                return
            profile = get_profile(conn)
            name = profile["display_name"] if profile else None
            facts = self.facts(conn, kind, instructions, include_sensitive)
            passages = self.passages(conn, doc_ids, instructions)
            title = (title or "").strip() or f"{KINDS[kind][0]}" + (f" for {name}" if name else "")
            yield {"type": "start", "model": model, "facts": len(facts), "passages": len(passages)}
            fact_lines = "\n".join(
                f"- {f['content']}" + (f" (date: {f['event_date']})" if f.get("event_date") else "") for f in facts
            ) or "(none stored yet)"
            passage_text = "\n\n".join(
                f"[{p['n']}] «{p['title']}»{', ' + p['location'] if p.get('location') else ''}:\n{p['content']}"
                for p in passages) or "(none selected)"
            user = (f"THE USER'S NAME: {name or '[Your name]'}\n\nFACTS ABOUT THE USER:\n{fact_lines}\n\n"
                    f"PASSAGES FROM SELECTED DOCUMENTS:\n{passage_text}\n\n"
                    f"INSTRUCTIONS:\n{instructions.strip() or '(none)'}\n\nDOCUMENT TITLE: {title}")
            settings = get_settings(conn)
            options = GenerationOptions(
                temperature=min(settings.temperature, 0.5), context_length=max(settings.context_length, MIN_CONTEXT),
                keep_alive=f"{settings.keep_alive_minutes}m", max_tokens=1800,
            )
            parts: list[str] = []
            try:
                async for chunk in self.provider.chat_stream(model, [
                    ChatMessage("system", SYSTEM.format(guide=KINDS[kind][1])), ChatMessage("user", user),
                ], options):
                    if chunk.content:
                        parts.append(chunk.content)
                        yield {"type": "token", "content": chunk.content}
            except ProviderError as exc:
                yield {"type": "error", "detail": str(exc)}
                return
            content = _strip_wrapper("".join(parts))
            if not content:
                yield {"type": "error", "detail": "The model returned an empty document. Try again."}
                return
            sources = {
                "memories": [{"id": f["id"], "content": f["content"]} for f in facts],
                "passages": [{k: p[k] for k in ("n", "chunk_id", "document_id", "title", "location")} for p in passages],
                "document_ids": doc_ids,
                "include_sensitive": include_sensitive,
            }
            cur = conn.execute(
                "INSERT INTO generated_documents (kind, title, instructions, content, sources, model) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (kind, title[:200], instructions, content, json.dumps(sources), model),
            )
            conn.commit()
            yield {"type": "done", "document": self.with_checks(conn, get(conn, cur.lastrowid))}
        finally:
            conn.close()

    def with_checks(self, conn: sqlite3.Connection, doc: dict) -> dict:
        """Adds the placeholders still to fill and the details to verify."""
        src = doc["sources"]
        mem_ids = [m["id"] for m in src.get("memories", [])]
        current = mem_repo.get_many(conn, mem_ids)
        facts = [current.get(m["id"]) or m for m in src.get("memories", [])]
        chunks = kb_repo.chunks_by_id(conn, [p["chunk_id"] for p in src.get("passages", [])])
        passages = [{"content": c["content"]} for c in chunks.values()]
        profile = get_profile(conn)
        text = self.source_text(profile["display_name"] if profile else None, facts, passages,
                                doc["instructions"], doc["title"])
        return {**doc, "placeholders": placeholders(doc["content"]),
                "unverified": unverified_details(doc["content"], text),
                "unsupported": unsupported_statements(doc["content"], text)}

    def update(self, conn: sqlite3.Connection, doc_id: int, title: str | None, content: str | None) -> dict:
        doc = get(conn, doc_id)
        if not doc:
            raise KeyError(doc_id)
        fields = {}
        if title is not None:
            title = " ".join(title.split())
            if not 1 <= len(title) <= 200:
                raise WriterError("Title must be 1–200 characters")
            fields["title"] = title
        if content is not None:
            if len(content) > 200_000:
                raise WriterError("The document is too long")
            fields["content"] = content
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE generated_documents SET {sets}, updated_at = {NOW} WHERE id = ?",
                         [*fields.values(), doc_id])
            conn.commit()
        return self.with_checks(conn, get(conn, doc_id))  # type: ignore[arg-type]


def _strip_wrapper(text: str) -> str:
    """Removes a ```markdown fence or a chatty first line the model may add anyway."""
    text = text.strip()
    first, _, rest = text.partition("\n")
    if rest and re.match(r"^(here is|here's|sure|certainly|below is)\b", first.strip(), re.I) \
            and first.rstrip().endswith(":"):
        text = rest.strip()
    m = re.fullmatch(r"```(?:markdown|md)?\s*\n(.*?)\n?```", text, re.S)
    if m:
        text = m.group(1).strip()
    return text


# ---- export ----------------------------------------------------------------
def to_docx(title: str, markdown: str) -> bytes:
    """A Word document from the Markdown the writer produces."""
    import docx
    from docx.shared import Pt

    document = docx.Document()
    style = document.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    document.core_properties.title = title

    def add_runs(paragraph, text: str) -> None:
        text = re.sub(r"\[([^\]]+)\]\((?:[^)]+)\)", r"\1", text)  # links -> their text
        for part in re.split(r"(\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*|_[^_\s][^_]*_|`[^`]+`)", text):
            if not part:
                continue
            if part[:2] in ("**", "__") and part[-2:] == part[:2] and len(part) > 4:
                paragraph.add_run(part[2:-2]).bold = True
            elif part[0] in "*_" and part[-1] == part[0] and len(part) > 2:
                paragraph.add_run(part[1:-1]).italic = True
            elif part[0] == "`" and part[-1] == "`":
                run = paragraph.add_run(part[1:-1])
                run.font.name = "Menlo"
            else:
                paragraph.add_run(part)

    lines = markdown.replace("\r\n", "\n").split("\n")
    i, para_buf = 0, []

    def flush() -> None:
        if para_buf:
            add_runs(document.add_paragraph(), " ".join(s.strip() for s in para_buf))
            para_buf.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            flush()
        elif m := re.match(r"^(#{1,6})\s+(.*)$", stripped):
            flush()
            level = min(len(m.group(1)), 4)
            h = document.add_heading(level=0 if level == 1 else level - 1)
            add_runs(h, m.group(2).strip("# "))
        elif re.match(r"^([-*_])\1{2,}$", stripped):
            flush()
        elif m := re.match(r"^\s*[-*+]\s+(.*)$", line):
            flush()
            add_runs(document.add_paragraph(style="List Bullet" if len(line) - len(line.lstrip()) < 2
                                            else "List Bullet 2"), m.group(1))
        elif m := re.match(r"^\s*\d+[.)]\s+(.*)$", line):
            flush()
            add_runs(document.add_paragraph(style="List Number"), m.group(1))
        elif stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            flush()
            rows = [stripped]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
            width = max(len(r) for r in cells)
            table = document.add_table(rows=len(cells), cols=width)
            table.style = "Table Grid"
            for r, row in enumerate(cells):
                for c, value in enumerate(row):
                    add_runs(table.cell(r, c).paragraphs[0], value)
                    if r == 0:
                        for run in table.cell(r, c).paragraphs[0].runs:
                            run.bold = True
            continue
        elif stripped.startswith(">"):
            flush()
            add_runs(document.add_paragraph(style="Intense Quote"), stripped.lstrip("> "))
        else:
            para_buf.append(line)
        i += 1
    flush()
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()
