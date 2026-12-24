"""Chat generation: model selection, streaming replies, titles and summaries."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from collections.abc import AsyncIterator
from pathlib import Path

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from ..core.profile import get_profile
from ..core.settings import AppSettings, get_settings
from ..database import connect
from ..productivity import tasks as task_store
from . import context
from . import repository as repo

log = logging.getLogger("personal_ai.chat")


class NoModelAvailable(ProviderError):
    pass


class ChatBusy(Exception):
    pass


def clean_title(raw: str) -> str:
    title = raw.strip().splitlines()[0] if raw.strip() else ""
    title = re.sub(r"^(title\s*:\s*)", "", title, flags=re.I)
    title = title.strip(" \"'`*#.").strip()
    return title[:80]


# Questions about the user's plans bring their task list into the conversation.
AGENDA_WORDS = re.compile(r"\b(today|tonight|tomorrow|this week|next week|weekend|schedule|agenda|plan(?:s|ning)?|"
                          r"to-?do|tasks?|due|deadlines?|overdue|remind(?:er)?s?|busy|free time|what do i have|"
                          r"what's on|projects?|goals?)\b", re.I)


def retrieval_query(history: list[dict]) -> str:
    """What to search the documents for: the latest question, plus the one
    before it when the latest is a short follow-up ("and page 5?")."""
    users = [m["content"] for m in history if m["role"] == "user" and m["content"].strip()]
    if not users:
        return ""
    query = users[-1]
    if len(query.split()) < 6 and len(users) > 1:
        query = f"{users[-2]}\n{query}"
    return query[:2000]


def fallback_title(text: str) -> str:
    words = text.split()
    title = " ".join(words[:8])
    return (title[:60] + "…") if len(title) > 60 or len(words) > 8 else title or repo.DEFAULT_TITLE


class ChatService:
    def __init__(self, provider: AIProvider, db_path: Path, attachments_root: Path):
        self.provider = provider
        self.db_path = db_path
        self.attachments_root = attachments_root
        self._active: dict[int, threading.Event] = {}
        self._caps: dict[str, list[str]] = {}
        # Set by the app factory; chat works without them.
        self.memory = None
        self.memory_worker = None
        self.knowledge = None
        self.writing = 0  # documents being written (count as foreground work)

    # ---- models ------------------------------------------------------
    def capabilities(self, model: str) -> list[str]:
        if model not in self._caps:
            self._caps[model] = self.provider.model_details(model).get("capabilities", [])
        return self._caps[model]

    def chat_models(self) -> list[str]:
        names = [m.name for m in self.provider.list_models()]
        return [n for n in names if "completion" in self.capabilities(n)]

    def resolve_model(self, requested: str | None, conversation_model: str | None, settings: AppSettings) -> str:
        available = self.chat_models()
        if requested:
            if requested not in available:
                raise ProviderError(f"Model '{requested}' is not installed or cannot chat.")
            return requested
        for candidate in (conversation_model, settings.chat_model):
            if candidate and candidate in available:
                return candidate
        if available:
            return available[0]
        raise NoModelAvailable("No chat model is installed. Download one in Settings → AI models.")

    def options(self, settings: AppSettings, model: str) -> GenerationOptions:
        caps = self.capabilities(model)
        return GenerationOptions(
            temperature=settings.temperature,
            context_length=settings.context_length,
            keep_alive=f"{settings.keep_alive_minutes}m",
            think=settings.thinking_enabled if "thinking" in caps else None,
        )

    def unload_others(self, keep: str) -> None:
        """Free memory: only one chat model stays loaded at a time."""
        try:
            for m in self.provider.running_models():
                if m["name"] != keep and "embedding" not in self.capabilities(m["name"]):
                    self.provider.unload_model(m["name"])
                    log.info("Unloaded %s to make room for %s", m["name"], keep)
        except ProviderError as exc:
            log.warning("Could not unload models: %s", exc)

    # ---- generation --------------------------------------------------
    def forget_model(self, model: str) -> None:
        self._caps.pop(model, None)

    def release(self, conv_id: int) -> None:
        self._active.pop(conv_id, None)

    def any_busy(self) -> bool:
        return bool(self._active) or self.writing > 0

    def is_busy(self, conv_id: int) -> bool:
        return conv_id in self._active

    def stop(self, conv_id: int) -> bool:
        ev = self._active.get(conv_id)
        if ev:
            ev.set()
        return ev is not None

    def claim(self, conv_id: int) -> threading.Event:
        if conv_id in self._active:
            raise ChatBusy("A reply is already being generated in this conversation.")
        ev = threading.Event()
        self._active[conv_id] = ev
        return ev

    async def stream_reply(
        self, conv_id: int, model: str, stop: threading.Event, start_event: dict,
    ) -> AsyncIterator[dict]:
        """Yields events: start, thinking, token, done, title, error.

        Whatever has been generated is saved even if the client disconnects
        or the user stops the reply.
        """
        conn = connect(self.db_path)
        content: list[str] = []
        thinking: list[str] = []
        saved = False
        stats: dict | None = None

        memories: list[dict] = []
        sources: list[dict] = []
        suggestion: dict | None = None

        def save(extra: dict) -> dict:
            nonlocal saved
            meta: dict = {**extra}
            if sources:
                cited = {int(n) for n in re.findall(r"\[(\d{1,2})\]", "".join(content))}
                meta["sources"] = [
                    {k: s[k] for k in ("n", "chunk_id", "document_id", "title", "location", "page", "score")}
                    | {"excerpt": s["content"][:300], "cited": s["n"] in cited}
                    for s in sources
                ]
            if memories:
                meta["memories_used"] = [
                    {"id": m["id"], "content": m["content"], "status": m["status"], "category": m["category"]}
                    for m in memories
                ]
            if suggestion:
                meta["suggested_task"] = {**suggestion, "state": "offered"}
            if thinking:
                meta["thinking"] = "".join(thinking)
            if stats:
                meta["stats"] = stats
                if stats.get("eval_count") and stats.get("eval_duration"):
                    meta["tokens_per_second"] = round(stats["eval_count"] / (stats["eval_duration"] / 1e9), 1)
            msg = repo.add_message(conn, conv_id, "assistant", "".join(content), model, meta)
            repo.touch(conn, conv_id, model)
            saved = True
            return msg

        try:
            yield {"type": "start", "model": model, **start_event}
            settings = get_settings(conn)
            profile = get_profile(conn)
            history = repo.messages(conn, conv_id)
            vision = "vision" in self.capabilities(model)
            last = history[-1] if history else None
            if last and not vision and any(
                a["kind"] == "image" for a in last.get("metadata", {}).get("attachments", [])
            ):
                yield {"type": "error", "detail": f"{model} can't read images. Pick a vision model such as "
                                                  "gemma3:4b in the model menu, or remove the image."}
                return
            last_user = next((m for m in reversed(history) if m["role"] == "user"), None)
            if settings.memory_enabled and self.memory and last_user and last_user["content"]:
                try:
                    memories = await asyncio.to_thread(self.memory.for_chat, conn, last_user["content"])
                except Exception:
                    log.exception("Memory retrieval failed; answering without memories")
            if self.knowledge and last_user and last_user["content"]:
                try:
                    sources = await asyncio.to_thread(
                        self.knowledge.for_chat, conn, retrieval_query(history), conv_id, settings.knowledge_in_chat)
                except Exception:
                    log.exception("Document retrieval failed; answering without documents")
            agenda = None
            if last_user and last_user["content"]:
                try:
                    if start_event.get("user_message"):
                        suggestion = task_store.chat_suggestion(conn, last_user["content"])
                    if AGENDA_WORDS.search(last_user["content"]):
                        agenda = task_store.agenda_text(conn)
                except Exception:
                    log.exception("Task context failed; answering without it")
            messages = context.build(history, profile["display_name"] if profile else None, settings,
                                     self.attachments_root, vision, memories=memories, sources=sources,
                                     agenda=agenda, suggestion=suggestion)
            await asyncio.to_thread(self.unload_others, model)

            async for chunk in self.provider.chat_stream(model, messages, self.options(settings, model)):
                if stop.is_set():
                    break
                if chunk.thinking:
                    thinking.append(chunk.thinking)
                    yield {"type": "thinking", "content": chunk.thinking}
                if chunk.content:
                    content.append(chunk.content)
                    yield {"type": "token", "content": chunk.content}
                if chunk.done:
                    stats = chunk.stats

            msg = save({"stopped": True} if stop.is_set() else {})
            yield {"type": "done", "message": msg}

            conv = repo.get(conn, conv_id)
            if conv and conv["title"] == repo.DEFAULT_TITLE:
                title = await self.make_title(model, history)
                if repo.set_title_if_default(conn, conv_id, title):
                    yield {"type": "title", "title": title}

            # Learn from the new user message in the background (not on regenerate).
            if (self.memory_worker and settings.memory_auto_extract and start_event.get("user_message")
                    and last_user and last_user["id"] == start_event["user_message"]["id"]):
                self.memory_worker.learn(conv_id, last_user["id"])
        except ProviderError as exc:
            detail = str(exc)
            if content and not saved:
                msg = save({"interrupted": True, "error": detail})
                yield {"type": "error", "detail": detail, "message": msg}
            else:
                yield {"type": "error", "detail": detail}
        finally:
            # Client went away mid-reply: keep what was generated.
            if content and not saved:
                try:
                    save({"interrupted": True})
                except Exception:
                    log.exception("Could not save partial reply")
            if self._active.get(conv_id) is stop:
                del self._active[conv_id]
            conn.close()

    async def make_title(self, model: str, history: list[dict]) -> str:
        first = next((m["content"] for m in history if m["role"] == "user"), "")
        try:
            raw = await self.provider.complete(model, [
                ChatMessage("system", "You write short, specific titles for conversations."),
                ChatMessage("user", "Write a title of at most 6 words for a conversation that starts with the "
                                    "message below. Reply with the title only.\n\n" + first[:2000]),
            ], GenerationOptions(temperature=0.2, context_length=2048, max_tokens=24, think=None))
            return clean_title(raw) or fallback_title(first)
        except ProviderError:
            return fallback_title(first)

    async def summarize(self, conv_id: int, requested_model: str | None = None) -> str:
        conn = connect(self.db_path)
        try:
            conv = repo.get(conn, conv_id)
            settings = get_settings(conn)
            model = await asyncio.to_thread(self.resolve_model, requested_model, conv and conv["model"], settings)
            msgs = [m for m in repo.messages(conn, conv_id) if m["role"] in ("user", "assistant")]
            if not msgs:
                raise ProviderError("There is nothing to summarise yet.")
            budget = int((settings.context_length - 700) * context.CHARS_PER_TOKEN)
            lines: list[str] = []
            for m in reversed(msgs):
                line = f"{m['role'].upper()}: {m['content']}"
                if budget - len(line) < 0 and lines:
                    break
                lines.append(line[:budget])
                budget -= len(line)
            transcript = "\n\n".join(reversed(lines))
            summary = await self.provider.complete(model, [
                ChatMessage("system", "You summarise conversations accurately and concisely. Use only "
                                      "information that appears in the conversation."),
                ChatMessage("user", "Summarise this conversation in a short paragraph followed by a bullet list "
                                    "of key points, decisions and open questions.\n\n" + transcript),
            ], GenerationOptions(temperature=0.3, context_length=settings.context_length,
                                 keep_alive=f"{settings.keep_alive_minutes}m", max_tokens=500))
            repo.set_summary(conn, conv_id, summary)
            return summary
        finally:
            conn.close()
