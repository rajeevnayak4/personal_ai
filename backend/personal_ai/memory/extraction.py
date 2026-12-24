"""Learning memories from conversations.

Pipeline for each user message:
1. Cheap pre-filter: skip messages that aren't about the user.
2. The local model proposes candidate facts (structured JSON output).
3. Hard filters, independent of the model: drop credentials, drop facts not
   grounded in what the user actually wrote, fix categories.
4. Compare with existing memories: skip duplicates; when a candidate looks
   like a change to an existing memory, ask the model whether it is the same,
   an update, or different. Updates become proposals that supersede the old
   memory once the user confirms them.
Everything stored here is ``unconfirmed``.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from . import repository as repo
from . import safety
from .service import DUPLICATE, POSSIBLE_UPDATE, POSSIBLE_UPDATE_SAME_TOPIC, MemoryService, same_details

log = logging.getLogger("personal_ai.memory.extract")

MAX_CONFIDENCE = 0.9

SCHEMA = {
    "type": "object",
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "category": {"type": "string", "enum": ["personal", "conversational"]},
                    "topic": {"type": "string", "enum": [t for t in repo.TOPICS if t != "note"]},
                    "confidence": {"type": "number"},
                    "sensitive": {"type": "boolean"},
                    "event_date": {"type": ["string", "null"]},
                },
                "required": ["content", "category", "topic", "confidence", "sensitive"],
            },
        }
    },
    "required": ["memories"],
}

PROMPT = """You extract long-term memories about the user from one chat message, for a private personal assistant.

Save ONLY facts the user states about themselves or their own life that will still be useful in future conversations:
- personal: identity, education, work, skills, interests, goals, preferences, relationships, location, health, finances.
- conversational: decisions the user made, plans, tasks or deadlines, important dates and events, projects, standing instructions for how the assistant should respond.

Rules:
- Write each memory as one short sentence in the third person, starting with "The user" (e.g. "The user studies Computer Science at the University of Auckland.").
- One fact per memory. Keep names, dates and numbers exactly as given.
- Do NOT save: questions, requests for information, general knowledge, things the assistant said, small talk, or guesses. If the user is unsure ("I think", "maybe"), use confidence 0.5 or lower.
- Do NOT infer facts that were not said (for example, do not decide someone's degree level from the word "thesis").
- NEVER save passwords, PINs, security codes, card or account numbers, or other credentials.
- Mark health, finance, legal, and identity-document information as sensitive.
- confidence: 0.9 when stated plainly, 0.6 when implied, 0.4 when uncertain.
- event_date: an ISO date (YYYY-MM-DD) if the fact has a specific date, otherwise null.
- If there is nothing worth remembering, return {"memories": []}. Most messages contain nothing worth remembering."""

RECONCILE_SCHEMA = {
    "type": "object",
    "properties": {"relation": {"type": "string", "enum": ["same", "update", "different"]}},
    "required": ["relation"],
}

RECONCILE_PROMPT = """Compare two statements about the same user.
OLD: {old}
NEW: {new}

Answer "same" if NEW says the same thing as OLD.
Answer "update" if NEW changes or replaces what OLD says (e.g. a new job, a changed date, a different preference).
Answer "different" if they are about different things and both can be true."""


@dataclass
class Candidate:
    content: str
    category: str
    topic: str
    confidence: float
    sensitive: bool
    event_date: str | None


def _valid_date(value) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            return None
    return None


async def propose(provider: AIProvider, model: str, user_text: str, today: date | None = None) -> list[dict]:
    """Raw candidates from the model (before filtering)."""
    today = today or date.today()
    raw = await provider.complete(model, [
        ChatMessage("system", PROMPT),
        ChatMessage("user", f"Today is {today.isoformat()}.\nUSER MESSAGE:\n{user_text[:4000]}"),
    ], GenerationOptions(temperature=0, context_length=4096, max_tokens=600, format=SCHEMA, keep_alive="10m"))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("Extraction returned invalid JSON")
        return []
    items = data.get("memories") if isinstance(data, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def filter_candidates(raw: list[dict], user_text: str) -> tuple[list[Candidate], list[dict]]:
    """Apply the hard rules. Returns (kept, rejected-with-reason)."""
    kept, rejected = [], []
    seen: set[str] = set()
    for item in raw:
        content = " ".join(str(item.get("content", "")).split())
        reason = None
        if not 8 <= len(content) <= 300:
            reason = "length"
        elif safety.contains_secret(content):
            reason = "credential"
        elif safety.grounding(content, user_text) < safety.GROUNDING_THRESHOLD:
            reason = "not stated by the user"
        elif repo.normalize(content) in seen:
            reason = "repeated"
        if reason:
            rejected.append({"content": content, "reason": reason})
            continue
        seen.add(repo.normalize(content))
        topic = item.get("topic") if item.get("topic") in repo.TOPICS else "other"
        category = "conversational" if topic in repo.CONVERSATIONAL_TOPICS else "personal"
        try:
            confidence = float(item.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        kept.append(Candidate(
            content=content, category=category, topic=topic,
            confidence=max(0.1, min(MAX_CONFIDENCE, confidence)),
            sensitive=bool(item.get("sensitive")) or safety.looks_sensitive(content, topic),
            event_date=_valid_date(item.get("event_date")),
        ))
    return kept, rejected


async def reconcile(provider: AIProvider, model: str, old: str, new: str) -> str:
    try:
        raw = await provider.complete(model, [
            ChatMessage("user", RECONCILE_PROMPT.format(old=old, new=new)),
        ], GenerationOptions(temperature=0, context_length=2048, max_tokens=20, format=RECONCILE_SCHEMA))
        relation = json.loads(raw).get("relation")
        return relation if relation in ("same", "update", "different") else "different"
    except (ProviderError, json.JSONDecodeError, AttributeError):
        return "different"


async def learn_from_message(
    memory: MemoryService, conn: sqlite3.Connection, provider: AIProvider, model: str,
    user_text: str, conversation_id: int | None, message_id: int | None,
) -> dict:
    """Run the full pipeline for one user message. Returns a report."""
    report: dict = {"added": [], "proposed_updates": [], "duplicates": 0, "rejected": [], "scanned": False}
    if not safety.worth_scanning(user_text):
        return report
    report["scanned"] = True
    raw = await propose(provider, model, user_text)
    candidates, rejected = filter_candidates(raw, user_text)
    report["rejected"] = rejected
    source = f"conversation:{conversation_id}" if conversation_id else "chat"
    for c in candidates:
        near = memory.similar(conn, c.content, k=1)
        supersedes = None
        if near:
            other, score = near[0]
            if score >= DUPLICATE and same_details(c.content, other["content"]):
                report["duplicates"] += 1
                continue
            threshold = POSSIBLE_UPDATE_SAME_TOPIC if other["topic"] == c.topic else POSSIBLE_UPDATE
            if score >= threshold and other["category"] == c.category:
                relation = await reconcile(provider, model, other["content"], c.content)
                if relation == "same":
                    report["duplicates"] += 1
                    continue
                if relation == "update":
                    supersedes = other["id"]
        res = memory.add(
            conn, content=c.content, category=c.category, topic=c.topic, source=source,
            confidence=c.confidence, status="unconfirmed", is_sensitive=c.sensitive, event_date=c.event_date,
            source_conversation_id=conversation_id, source_message_id=message_id, supersedes_id=supersedes,
        )
        if res["duplicate_of"]:
            report["duplicates"] += 1
        elif supersedes:
            report["proposed_updates"].append(res["memory"])
        else:
            report["added"].append(res["memory"])
    return report
