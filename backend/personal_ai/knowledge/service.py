"""The Knowledge Base: importing, indexing, searching and citing documents.

Imports are stored under ``<data_dir>/documents/`` (mode 0700, like the rest
of the data folder). Text extraction, chunking, embedding and categorising
run in the background worker, so importing a large PDF never blocks chat.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from ..core.settings import get_settings
from ..memory.service import MemoryService
from ..memory.vectors import VectorIndex
from . import chunking, extract
from . import repository as repo

log = logging.getLogger("personal_ai.knowledge")

# Question-to-passage cosine similarity (nomic-embed-text) needed to bring a
# passage into an ordinary chat. Measured 2026-12-24: relevant questions scored
# 0.52-0.84 (median 0.67), unrelated questions <= 0.52, worst cross-document
# pair 0.59. Passages that also match on keywords need only KEYWORD_BACKED.
RELEVANT_CHUNK = 0.58
KEYWORD_BACKED = 0.52
# In a chat focused on particular documents, passages only need to be the best available.
FOCUSED_CHUNK = 0.40
MAX_SOURCES = 4
MAX_SOURCE_CHARS = 4500
EMBED_BATCH = 16

CATEGORY_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(repo.CATEGORIES)},
        "summary": {"type": "string"},
    },
    "required": ["category", "summary"],
}
CATEGORY_PROMPT = """You file documents in a personal library.
Read the beginning of the document and reply with JSON:
- "category": one of personal (CVs, certificates, letters about the user), work (job documents, meeting notes,
  business reports), study (lecture notes, assignments, papers), finance (bank statements, invoices, budgets, tax),
  health (medical records, prescriptions), legal (contracts, policies, agreements), technical (manuals, code,
  specifications), reference (articles, guides, books), other.
- "summary": one or two plain sentences saying what the document is and what it covers. Only describe what is in
  the text; don't add anything."""


class KnowledgeError(ValueError):
    pass


class DuplicateDocument(KnowledgeError):
    def __init__(self, existing: dict):
        super().__init__(f"“{existing['original_name'] or existing['title']}” is already in your library.")
        self.existing = existing


def _title(name: str) -> str:
    stem = Path(name).stem
    title = re.sub(r"[_]+", " ", stem).strip()
    return (title or "Untitled document")[:200]


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w.\- ]", "_", Path(name).name)[:120] or "file"


class KnowledgeService:
    def __init__(self, provider: AIProvider, db_path: Path, documents_dir: Path, memory: MemoryService):
        self.provider = provider
        self.db_path = db_path
        self.documents_dir = documents_dir
        self.memory = memory  # shares the embedding model and its checks
        self.index = VectorIndex("chunk")
        self.worker = None  # set by the app (the shared background worker)
        self.resolve_model: Callable[[sqlite3.Connection], str | None] | None = None

    # ---- files ---------------------------------------------------------
    def path_of(self, doc: dict) -> Path:
        path = (self.documents_dir / doc["file_path"]).resolve()
        if self.documents_dir.resolve() not in path.parents:
            raise KnowledgeError("Invalid document path")
        return path

    def import_file(self, conn: sqlite3.Connection, name: str, data: bytes) -> dict:
        name = Path(name).name.strip()
        if not name:
            raise KnowledgeError("The file needs a name")
        try:
            kind = extract.file_type(name)
        except extract.ExtractionError as exc:
            raise KnowledgeError(str(exc)) from exc
        if not data:
            raise KnowledgeError("The file is empty")
        if len(data) > extract.MAX_FILE_BYTES:
            raise KnowledgeError(f"Files larger than {extract.MAX_FILE_BYTES // (1024 * 1024)} MB aren't supported.")
        sha = hashlib.sha256(data).hexdigest()
        existing = repo.by_sha(conn, sha)
        if existing:
            raise DuplicateDocument(existing)
        rel = f"{sha[:2]}/{sha[:16]}-{_safe_name(name)}"
        path = self.documents_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        path.write_bytes(data)
        path.chmod(0o600)
        try:
            doc = repo.insert(conn, title=_title(name), original_name=name, file_path=rel, file_type=kind,
                              mime_type=extract.MIME.get(kind), sha256=sha, size_bytes=len(data), status="pending")
        except sqlite3.IntegrityError:
            path.unlink(missing_ok=True)
            raise
        if self.worker:
            self.worker.submit("index_document", lambda c, pause: self.index_document(c, doc["id"], pause),
                               document_id=doc["id"])
        return doc

    def delete(self, conn: sqlite3.Connection, doc_id: int) -> None:
        doc = repo.get(conn, doc_id)
        if not doc:
            raise KeyError(doc_id)
        repo.delete(conn, doc_id)  # chunks, passages index and vectors go with it (cascade + triggers)
        try:
            self.path_of(doc).unlink(missing_ok=True)
        except KnowledgeError:
            pass
        self.index.invalidate()

    def edit(self, conn: sqlite3.Connection, doc_id: int, title: str | None = None,
             category: str | None = None) -> dict:
        doc = repo.get(conn, doc_id)
        if not doc:
            raise KeyError(doc_id)
        fields: dict = {}
        if title is not None:
            title = " ".join(title.split())
            if not 1 <= len(title) <= 200:
                raise KnowledgeError("Title must be 1–200 characters")
            fields["title"] = title
        if category is not None:
            if category not in repo.CATEGORIES:
                raise KnowledgeError(f"Unknown category: {category}")
            fields.update(category=category, category_source="user")
        repo.update(conn, doc_id, **fields)
        return repo.get(conn, doc_id)  # type: ignore[return-value]

    # ---- indexing (background) -----------------------------------------
    def index_document(self, conn: sqlite3.Connection, doc_id: int,
                       pause: Callable[[], None] = lambda: None) -> dict:
        doc = repo.get(conn, doc_id)
        if not doc:
            return {"skipped": "document deleted"}
        repo.update(conn, doc_id, status="indexing", error=None)
        try:
            data = self.path_of(doc).read_bytes()
            result = extract.extract(data, doc["original_name"] or doc["file_path"])
        except (OSError, extract.ExtractionError, KnowledgeError) as exc:
            msg = str(exc) if not isinstance(exc, OSError) else "The stored file is missing or unreadable."
            repo.update(conn, doc_id, status="failed", error=msg)
            return {"document_id": doc_id, "error": msg}
        chunks = chunking.chunk_segments(result.segments)
        repo.replace_chunks(conn, doc_id, chunks)
        self.index.invalidate()
        fp = chunking.fingerprint(" ".join(s.text for s in result.segments))
        near, near_score = None, None
        if fp:
            for other_id, other_fp in repo.fingerprints(conn, exclude=doc_id):
                score = chunking.similarity(fp, other_fp)
                if score >= chunking.NEAR_DUPLICATE and (near_score is None or score > near_score):
                    near, near_score = other_id, round(score, 2)
        repo.update(conn, doc_id, status="indexed", page_count=result.page_count, char_count=result.char_count,
                    chunk_count=len(chunks), fingerprint=json.dumps(fp) if fp else None,
                    near_duplicate_of=near, near_duplicate_score=near_score)
        embedded = self.embed_missing(conn, doc_id, pause)
        categorised = self.categorise(conn, doc_id, pause)
        return {"document_id": doc_id, "chunks": len(chunks), "embedded": embedded, "categorised": categorised,
                "near_duplicate_of": near}

    def embed_missing(self, conn: sqlite3.Connection, doc_id: int | None = None,
                      pause: Callable[[], None] = lambda: None) -> int:
        model = self.memory.embedding_model(conn)
        if not model:
            return 0
        missing = repo.missing_embeddings(conn, model, doc_id)
        done = 0
        for start in range(0, len(missing), EMBED_BATCH):
            pause()  # let a chat reply go first
            batch = repo.chunks_by_id(conn, missing[start:start + EMBED_BATCH])
            ids = [i for i in missing[start:start + EMBED_BATCH] if i in batch]
            if not ids:
                continue
            try:
                vecs = self.memory._embed(model, [batch[i]["content"] for i in ids], "document")
            except ProviderError as exc:
                log.warning("Embedding stopped: %s", exc)
                break
            for cid, vec in zip(ids, vecs):
                self.index.put(conn, cid, model, vec)
            done += len(ids)
        return done

    def categorise(self, conn: sqlite3.Connection, doc_id: int, pause: Callable[[], None] = lambda: None) -> bool:
        doc = repo.get(conn, doc_id)
        if not doc or doc["category_source"] == "user":
            return False
        model = self.resolve_model(conn) if self.resolve_model else get_settings(conn).chat_model
        if not model:
            return False
        text = "\n\n".join(c["content"] for c in repo.chunks(conn, doc_id, limit=4))[:3500]
        if not text:
            return False
        pause()
        try:
            raw = asyncio.run(self.provider.complete(model, [
                ChatMessage("system", CATEGORY_PROMPT),
                ChatMessage("user", f"File name: {doc['original_name']}\n\nDOCUMENT START:\n{text}"),
            ], GenerationOptions(temperature=0, context_length=4096, max_tokens=200, format=CATEGORY_SCHEMA)))
            data = json.loads(raw)
        except (ProviderError, json.JSONDecodeError) as exc:
            log.warning("Categorising document %s failed: %s", doc_id, exc)
            return False
        category = data.get("category") if data.get("category") in repo.CATEGORIES else "other"
        summary = " ".join(str(data.get("summary", "")).split())[:600] or None
        if repo.get(conn, doc_id)["category_source"] == "user":  # user changed it meanwhile
            repo.update(conn, doc_id, summary=summary)
        else:
            repo.update(conn, doc_id, category=category, category_source="auto", summary=summary)
        return True

    def reindex(self, conn: sqlite3.Connection, pause: Callable[[], None] = lambda: None) -> dict:
        return {"embedded": self.embed_missing(conn, None, pause)}

    def retry(self, conn: sqlite3.Connection, doc_id: int) -> dict:
        doc = repo.get(conn, doc_id)
        if not doc:
            raise KeyError(doc_id)
        repo.update(conn, doc_id, status="pending", error=None)
        if self.worker:
            self.worker.submit("index_document", lambda c, pause: self.index_document(c, doc_id, pause),
                               document_id=doc_id)
        return repo.get(conn, doc_id)  # type: ignore[return-value]

    # ---- reads -----------------------------------------------------------
    def _query_vector(self, conn: sqlite3.Connection, text: str) -> tuple[str | None, list[float] | None]:
        model = self.memory.embedding_model(conn)
        if not model:
            return None, None
        try:
            return model, self.memory._embed(model, [text], "query")[0]
        except ProviderError as exc:
            log.warning("Query embedding failed: %s", exc)
            return model, None

    def search(self, conn: sqlite3.Connection, query: str, doc_ids: list[int] | None = None,
               limit: int = 20) -> list[dict]:
        """Hybrid search over passages: meaning plus keywords, fused by rank."""
        query = query.strip()
        if not query:
            return []
        model, qv = self._query_vector(conn, query)
        allowed = repo.chunk_ids(conn, doc_ids) if doc_ids is not None else None
        vec = self.index.search(conn, model, qv, k=limit * 2, allowed=allowed) if model and qv else []
        kw = repo.keyword_search(conn, query, limit * 2, doc_ids)
        fused: dict[int, dict] = {}
        for rank, (cid, score) in enumerate(vec):
            # Weak semantic matches are noise unless the keywords agree.
            fused[cid] = {"rrf": 1 / (60 + rank), "score": round(score, 3), "match": "meaning"}
        for rank, (cid, _) in enumerate(kw):
            entry = fused.setdefault(cid, {"rrf": 0.0, "score": None, "match": "keywords"})
            entry["rrf"] += 1 / (60 + rank)
            if entry["match"] == "meaning":
                entry["match"] = "meaning + keywords"
        keep = {cid: e for cid, e in fused.items()
                if e["match"] != "meaning" or (e["score"] or 0) >= FOCUSED_CHUNK}
        ranked = sorted(keep.items(), key=lambda kv: -kv[1]["rrf"])[:limit]
        chunks = repo.chunks_by_id(conn, [cid for cid, _ in ranked])
        docs = repo.get_many(conn, list({c["document_id"] for c in chunks.values()}))
        out = []
        for cid, e in ranked:
            c = chunks.get(cid)
            if not c or c["document_id"] not in docs:
                continue
            d = docs[c["document_id"]]
            out.append({**c, "title": d["title"], "file_type": d["file_type"], "score": e["score"],
                        "match": e["match"]})
        return out

    def for_chat(self, conn: sqlite3.Connection, query: str, conv_id: int, enabled: bool) -> list[dict]:
        """Passages to show the model for this message, numbered for citation."""
        focus = repo.focus(conn, conv_id)
        if not focus and (not enabled or not conn.execute(
                "SELECT 1 FROM document_chunks LIMIT 1").fetchone()):
            return []
        model, qv = self._query_vector(conn, query)
        picked: list[tuple[int, float | None]] = []
        if model and qv:
            allowed = repo.chunk_ids(conn, focus) if focus else None
            threshold = FOCUSED_CHUNK if focus else RELEVANT_CHUNK
            keyword_hits = {cid for cid, _ in repo.keyword_search(conn, query, 20, focus or None)}
            picked = [(cid, s) for cid, s in self.index.search(conn, model, qv, k=MAX_SOURCES * 3, allowed=allowed)
                      if s >= threshold or (cid in keyword_hits and s >= KEYWORD_BACKED)]
        if not picked and (focus or not model):
            # Without an embedding model (or with nothing close in a focused chat), fall back to keywords.
            picked = [(cid, None) for cid, _ in repo.keyword_search(conn, query, MAX_SOURCES, focus or None)]
        if not picked and focus:
            # "Summarise this" and similar: start of the focused documents.
            first = conn.execute(
                f"SELECT id FROM document_chunks WHERE document_id IN ({','.join('?' * len(focus))}) "
                "ORDER BY document_id, chunk_index LIMIT ?", [*focus, MAX_SOURCES]).fetchall()
            picked = [(r[0], None) for r in first]
        chunks = repo.chunks_by_id(conn, [cid for cid, _ in picked])
        docs = repo.get_many(conn, list({c["document_id"] for c in chunks.values()}))
        out, used = [], 0
        for cid, score in picked:
            c = chunks.get(cid)
            if not c or c["document_id"] not in docs or len(out) >= MAX_SOURCES:
                continue
            if out and used + len(c["content"]) > MAX_SOURCE_CHARS:
                continue
            used += len(c["content"])
            d = docs[c["document_id"]]
            out.append({"n": len(out) + 1, "chunk_id": cid, "document_id": d["id"], "title": d["title"],
                        "location": c["location"], "page": c["page"], "content": c["content"],
                        "score": round(score, 3) if score is not None else None})
        return out

    def status(self, conn: sqlite3.Connection) -> dict:
        model = self.memory.embedding_model(conn)
        total = conn.execute("SELECT COUNT(*) FROM document_chunks").fetchone()[0]
        return {**repo.stats(conn), "index": {
            "configured_model": get_settings(conn).embedding_model, "model_installed": model is not None,
            "embedded": self.index.count(conn, model) if model else 0, "chunks": total,
        }}

    def with_progress(self, conn: sqlite3.Connection, docs: list[dict]) -> list[dict]:
        counts = repo.embedded_counts(conn, self.memory.embedding_model(conn))
        return [{**d, "embedded_chunks": counts.get(d["id"], 0)} for d in docs]
