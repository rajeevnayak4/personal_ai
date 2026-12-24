"""Long-term memory: storing, de-duplicating, connecting and retrieving facts.

Principles:
- Anything learned automatically is stored as ``unconfirmed`` until the user
  confirms it. An automatic change to an existing memory is stored as a
  *proposal* that supersedes it; the old memory is only marked outdated
  when the user confirms the proposal.
- Outdated memories are kept as history, never used in answers.
- Sensitive memories are used in answers only after the user confirms them.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timezone

from ..ai_engine import AIProvider, ProviderError
from ..core.settings import get_settings
from . import repository as repo
from .vectors import VectorIndex

log = logging.getLogger("personal_ai.memory")

# Cosine similarity thresholds, measured with nomic-embed-text on 2026-12-24
# (paraphrase 0.95; job change 0.78; unrelated facts about the user 0.67-0.68;
# relevant question-to-memory 0.67-0.87, irrelevant questions <= 0.54).
DUPLICATE = 0.93         # same wording/meaning (key details checked separately)
POSSIBLE_UPDATE = 0.75   # same subject; may update or contradict
POSSIBLE_UPDATE_SAME_TOPIC = 0.72
RELATED = 0.74           # worth linking
# Query-to-memory similarity needed to use a memory in an answer.
RELEVANT = 0.60
ALWAYS_TOPICS = ("preference", "instruction")  # apply to every answer

EXPORT_FORMAT = "personal-ai-memories"
EXPORT_VERSION = 1


class MemoryError(ValueError):
    pass


_MONTHS = ("january february march april may june july august september october november december "
           "jan feb mar apr jun jul aug sep sept oct nov dec").split()


def key_details(text: str) -> set[str]:
    """Numbers, dates and names in a memory.

    Embeddings barely notice them ("due 14 March" vs "due 2 April" scored
    0.999), so two memories only count as duplicates if these match too.
    """
    import re
    words = re.findall(r"[A-Za-z][\w&'-]*|\d[\d.,:/-]*", text)
    out = set()
    for i, w in enumerate(words):
        w = w.rstrip(".,:/-'")
        lw = w.lower()
        if w[0].isdigit() or lw in _MONTHS:
            out.add(lw)
        elif w[0].isupper() and i > 0 and lw not in ("user", "the", "i"):
            out.add(lw)
    return out


def same_details(a: str, b: str) -> bool:
    return key_details(a) == key_details(b)


class MemoryService:
    def __init__(self, provider: AIProvider, db_path):
        self.provider = provider
        self.db_path = db_path
        self.index = VectorIndex("memory")
        self._model_check: tuple[float, str | None] = (0.0, None)

    # ---- embeddings --------------------------------------------------
    def embedding_model(self, conn: sqlite3.Connection) -> str | None:
        """The configured embedding model if it is installed (cached briefly)."""
        wanted = get_settings(conn).embedding_model
        checked_at, available = self._model_check
        if time.monotonic() - checked_at < 30 and available == wanted:
            return available
        try:
            names = {m.name for m in self.provider.list_models()}
        except ProviderError:
            self._model_check = (time.monotonic(), None)
            return None
        found = wanted if wanted and (wanted in names or f"{wanted}:latest" in names) else None
        self._model_check = (time.monotonic(), found)
        return found

    def forget_model_check(self) -> None:
        self._model_check = (0.0, None)

    def _embed(self, model: str, texts: list[str], kind: str) -> list[list[float]]:
        if model.startswith("nomic-embed"):
            prefix = "search_query: " if kind == "query" else "search_document: "
            texts = [prefix + t for t in texts]
        return self.provider.embed(model, texts)

    def _embed_memory(self, conn: sqlite3.Connection, mem: dict, model: str | None) -> list[float] | None:
        if not model:
            return None
        try:
            vec = self._embed(model, [mem["content"]], "document")[0]
        except ProviderError as exc:
            log.warning("Embedding failed for memory %s: %s", mem["id"], exc)
            return None
        self.index.put(conn, mem["id"], model, vec)
        return vec

    def similar(self, conn: sqlite3.Connection, text: str, k: int = 5, kind: str = "document",
                include_outdated: bool = False) -> list[tuple[dict, float]]:
        model = self.embedding_model(conn)
        if not model:
            return []
        try:
            vec = self._embed(model, [text], kind)[0]
        except ProviderError:
            return []
        hits = self.index.search(conn, model, vec, k=k * 3)
        mems = repo.get_many(conn, [i for i, _ in hits])
        out = []
        for mid, score in hits:
            m = mems.get(mid)
            if m and (include_outdated or m["status"] != "outdated"):
                out.append((m, score))
            if len(out) >= k:
                break
        return out

    # ---- writes ------------------------------------------------------
    def add(self, conn: sqlite3.Connection, *, content: str, category: str, source: str,
            topic: str | None = None, confidence: float = 1.0, status: str = "unconfirmed",
            is_sensitive: bool = False, event_date: str | None = None,
            source_conversation_id: int | None = None, source_message_id: int | None = None,
            supersedes_id: int | None = None, check_duplicates: bool = True) -> dict:
        """Returns ``{"memory": ..., "duplicate_of": ... | None}``."""
        content = " ".join(content.split())
        if not 3 <= len(content) <= 1000:
            raise MemoryError("A memory must be between 3 and 1000 characters")
        if category not in repo.CATEGORIES:
            raise MemoryError(f"Unknown category {category!r}")
        if topic is not None and topic not in repo.TOPICS:
            topic = "other"
        if check_duplicates:
            exact = repo.find_exact(conn, content)
            if exact:
                return {"memory": exact, "duplicate_of": exact}
            near = self.similar(conn, content, k=1)
            if near and near[0][1] >= DUPLICATE and same_details(content, near[0][0]["content"]):
                return {"memory": near[0][0], "duplicate_of": near[0][0]}
        mem = repo.insert(
            conn, content=content, category=category, source=source, topic=topic,
            confidence=max(0.0, min(1.0, confidence)), status=status, is_sensitive=int(is_sensitive),
            event_date=event_date, source_conversation_id=source_conversation_id,
            source_message_id=source_message_id, supersedes_id=supersedes_id,
        )
        self._embed_memory(conn, mem, self.embedding_model(conn))
        self._link_related(conn, mem)
        if supersedes_id:
            repo.link(conn, mem["id"], supersedes_id, "supersedes")
        return {"memory": mem, "duplicate_of": None}

    def _link_related(self, conn: sqlite3.Connection, mem: dict) -> None:
        for other, score in self.similar(conn, mem["content"], k=4):
            if other["id"] != mem["id"] and RELATED <= score < DUPLICATE:
                repo.link(conn, mem["id"], other["id"], "related", round(score, 3))

    def edit(self, conn: sqlite3.Connection, memory_id: int, **patch) -> dict:
        mem = repo.get(conn, memory_id)
        if not mem:
            raise KeyError(memory_id)
        fields: dict = {}
        if "content" in patch and patch["content"] is not None:
            content = " ".join(patch["content"].split())
            if not 3 <= len(content) <= 1000:
                raise MemoryError("A memory must be between 3 and 1000 characters")
            fields["content"] = content
        for key in ("category", "topic", "event_date"):
            if key in patch and patch[key] is not None:
                fields[key] = patch[key]
        if fields.get("category") and fields["category"] not in repo.CATEGORIES:
            raise MemoryError("Unknown category")
        if fields.get("topic") and fields["topic"] not in repo.TOPICS:
            raise MemoryError("Unknown topic")
        if "is_sensitive" in patch and patch["is_sensitive"] is not None:
            fields["is_sensitive"] = int(bool(patch["is_sensitive"]))
        # Editing is the user stating the fact: it becomes confirmed.
        if "content" in fields:
            fields["status"] = "confirmed"
            fields["confidence"] = 1.0
            fields["source"] = mem["source"] if mem["source"].startswith("user") else f"{mem['source']} (edited)"
        updated = repo.update(conn, memory_id, **fields)
        if "content" in fields:
            self._embed_memory(conn, updated, self.embedding_model(conn))
            self._link_related(conn, updated)
            if mem["supersedes_id"]:
                self._retire(conn, mem["supersedes_id"])
        return updated  # type: ignore[return-value]

    def _retire(self, conn: sqlite3.Connection, memory_id: int) -> None:
        if repo.get(conn, memory_id):
            repo.update(conn, memory_id, status="outdated")

    def confirm(self, conn: sqlite3.Connection, memory_id: int) -> dict:
        mem = repo.get(conn, memory_id)
        if not mem:
            raise KeyError(memory_id)
        updated = repo.update(conn, memory_id, status="confirmed", confidence=1.0)
        if mem["supersedes_id"]:
            self._retire(conn, mem["supersedes_id"])
        return updated  # type: ignore[return-value]

    def mark_outdated(self, conn: sqlite3.Connection, memory_id: int) -> dict:
        if not repo.get(conn, memory_id):
            raise KeyError(memory_id)
        return repo.update(conn, memory_id, status="outdated")  # type: ignore[return-value]

    def restore(self, conn: sqlite3.Connection, memory_id: int) -> dict:
        if not repo.get(conn, memory_id):
            raise KeyError(memory_id)
        return repo.update(conn, memory_id, status="confirmed")  # type: ignore[return-value]

    def delete(self, conn: sqlite3.Connection, memory_id: int) -> bool:
        ok = repo.delete(conn, memory_id)
        self.index.invalidate()
        return ok

    # ---- reads -------------------------------------------------------
    def search(self, conn: sqlite3.Connection, query: str, limit: int = 20,
               include_outdated: bool = False) -> list[dict]:
        """Hybrid search: meaning (embeddings) plus keywords."""
        results: dict[int, dict] = {}
        for mem, score in self.similar(conn, query, k=limit, kind="query", include_outdated=include_outdated):
            results[mem["id"]] = {**mem, "score": round(score, 3), "match": "meaning"}
        kw = repo.keyword_search(conn, query, limit)
        found = repo.get_many(conn, [i for i, _ in kw])
        for mid, _ in kw:
            m = found.get(mid)
            if not m or (m["status"] == "outdated" and not include_outdated):
                continue
            if mid in results:
                results[mid]["match"] = "meaning + keywords"
                results[mid]["score"] = round(results[mid]["score"] + 0.05, 3)
            else:
                results[mid] = {**m, "score": None, "match": "keywords"}
        ranked = sorted(results.values(), key=lambda r: (r["score"] is None, -(r["score"] or 0)))
        return ranked[:limit]

    def for_chat(self, conn: sqlite3.Connection, query: str, limit: int = 8) -> list[dict]:
        """Memories to put in front of the model for this message."""
        usable = lambda m: m["status"] != "outdated" and (not m["is_sensitive"] or m["status"] == "confirmed")  # noqa: E731
        chosen: dict[int, dict] = {}
        # Standing preferences and instructions always apply.
        for m in repo.list_memories(conn, status="confirmed", limit=200):
            if m["topic"] in ALWAYS_TOPICS and len(chosen) < limit // 2:
                chosen[m["id"]] = {**m, "score": None}
        hits = self.similar(conn, query, k=limit * 2, kind="query")
        if hits:
            for m, score in hits:
                if score >= RELEVANT and usable(m) and m["id"] not in chosen:
                    chosen[m["id"]] = {**m, "score": round(score, 3)}
        else:  # no embedding model: fall back to keywords
            kw = repo.keyword_search(conn, query, limit)
            for mid, m in repo.get_many(conn, [i for i, _ in kw]).items():
                if usable(m) and mid not in chosen:
                    chosen[mid] = {**m, "score": None}
        out = list(chosen.values())[:limit]
        repo.mark_used(conn, [m["id"] for m in out])
        return out

    def detail(self, conn: sqlite3.Connection, memory_id: int) -> dict:
        mem = repo.get(conn, memory_id)
        if not mem:
            raise KeyError(memory_id)
        links = repo.links(conn, memory_id)
        others = repo.get_many(conn, [l["other"] for l in links])
        return {
            **mem,
            "related": [{**others[l["other"]], "relation": l["relation"], "score": l["score"],
                         "direction": l["direction"]} for l in links if l["other"] in others],
            "history": repo.history(conn, memory_id),
            "replaced_by": repo.replaced_by(conn, memory_id),
        }

    # ---- maintenance -------------------------------------------------
    def reindex(self, conn: sqlite3.Connection) -> dict:
        """Embed every memory that has no vector for the current model."""
        model = self.embedding_model(conn)
        if not model:
            return {"model": None, "indexed": 0, "missing": len(repo.list_memories(conn, include_outdated=True))}
        missing = self.index.missing(conn, model)
        mems = repo.get_many(conn, missing)
        done = 0
        for start in range(0, len(missing), 32):
            batch = [mems[i] for i in missing[start:start + 32] if i in mems]
            try:
                vecs = self._embed(model, [m["content"] for m in batch], "document")
            except ProviderError as exc:
                log.warning("Reindex stopped: %s", exc)
                break
            for m, v in zip(batch, vecs):
                self.index.put(conn, m["id"], model, v)
                done += 1
        return {"model": model, "indexed": done, "missing": len(missing) - done}

    def index_status(self, conn: sqlite3.Connection) -> dict:
        settings = get_settings(conn)
        model = self.embedding_model(conn)
        total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        indexed = self.index.count(conn, model) if model else 0
        return {"configured_model": settings.embedding_model, "model_installed": model is not None,
                "indexed": indexed, "total": total}

    def export(self, conn: sqlite3.Connection) -> dict:
        mems = repo.list_memories(conn, include_outdated=True, limit=1_000_000)
        return {
            "format": EXPORT_FORMAT,
            "version": EXPORT_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "memories": [
                {k: m[k] for k in ("id", "category", "content", "source", "confidence", "status", "topic",
                                   "is_sensitive", "event_date", "supersedes_id", "created_at", "updated_at")}
                for m in reversed(mems)
            ],
        }

    def import_(self, conn: sqlite3.Connection, data: dict) -> dict:
        if data.get("format") != EXPORT_FORMAT or not isinstance(data.get("memories"), list):
            raise MemoryError("Not a My Personal AI memory export")
        if data.get("version", 0) > EXPORT_VERSION:
            raise MemoryError("This export was made by a newer version of the app")
        imported = duplicates = skipped = 0
        id_map: dict[int, int] = {}
        for item in data["memories"]:
            try:
                status = item.get("status") if item.get("status") in repo.STATUSES else "unconfirmed"
                res = self.add(
                    conn, content=str(item["content"]), category=str(item["category"]),
                    source=f"import: {item.get('source', 'unknown')}"[:200], topic=item.get("topic"),
                    confidence=float(item.get("confidence", 1.0)), status=status,
                    is_sensitive=bool(item.get("is_sensitive")), event_date=item.get("event_date"),
                    supersedes_id=id_map.get(item.get("supersedes_id")),  # type: ignore[arg-type]
                    check_duplicates=status != "outdated",
                )
            except (KeyError, TypeError, ValueError):
                skipped += 1
                continue
            if res["duplicate_of"]:
                duplicates += 1
            else:
                imported += 1
            if isinstance(item.get("id"), int):
                id_map[item["id"]] = res["memory"]["id"]
        return {"imported": imported, "duplicates": duplicates, "skipped": skipped}
