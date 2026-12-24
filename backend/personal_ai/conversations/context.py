"""Builds the message list sent to the model."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..ai_engine import ChatMessage
from ..core.settings import AppSettings
from . import attachments as att

# Rough characters per token for budgeting; conservative for English.
CHARS_PER_TOKEN = 3.5
RESERVED_REPLY_TOKENS = 1024
CITE_REMINDER = ("\n\n(If the numbered passages from my documents help, use them and put the passage number in "
                 "square brackets after each sentence that uses one, like this: [1].)")


def memory_block(memories: list[dict]) -> str:
    """Memories formatted for the system prompt, with their reliability."""
    if not memories:
        return ""
    lines = []
    for m in memories:
        flag = "" if m["status"] == "confirmed" else " (unconfirmed: may be wrong; don't state it as certain)"
        date = f" [date: {m['event_date']}]" if m.get("event_date") else ""
        lines.append(f"- {m['content']}{date}{flag}")
    return (
        "Things you remember about the user from earlier conversations (use them when relevant; "
        "don't recite them unprompted, and never claim to know more than this):\n" + "\n".join(lines)
    )


def sources_block(sources: list[dict]) -> str:
    """Document passages, numbered so the reply can cite them."""
    if not sources:
        return ""
    parts = []
    for s in sources:
        where = f", {s['location']}" if s.get("location") else ""
        parts.append(f"[{s['n']}] «{s['title']}»{where}:\n{s['content']}")
    return (
        "Passages from the user's own documents that may help with this message:\n\n" + "\n\n".join(parts) +
        "\n\nWhen you use information from a passage, cite it with its number in square brackets, e.g. [1], "
        "right after the sentence. Only cite passages you actually used. If the passages don't contain the "
        "answer, say that the documents don't cover it rather than guessing; you may then add general knowledge, "
        "clearly marked as not from the documents."
    )


def system_prompt(display_name: str | None, settings: AppSettings, now: datetime | None = None,
                  memories: list[dict] | None = None, sources: list[dict] | None = None,
                  agenda: str | None = None, suggestion: dict | None = None) -> str:
    now = now or datetime.now().astimezone()
    who = f"The user's name is {display_name}." if display_name else ""
    parts = [
        "You are My Personal AI, a private assistant that runs entirely on the user's own Mac.",
        who,
        f"The current local date and time is {now.strftime('%A %d %B %Y, %H:%M')} ({now.tzname()}).",
        "Be accurate, clear and helpful. Use Markdown for structure, tables and code blocks when useful.",
        "Never invent facts about the user (experience, qualifications, history); if you don't know, say so "
        "or ask. You have no internet access and cannot take actions on the computer yet; you cannot create "
        "tasks or reminders yourself (the app offers that to the user).",
    ]
    block = memory_block(memories or [])
    if block:
        parts.append(block)
    block = sources_block(sources or [])
    if block:
        parts.append(block)
    if agenda:
        parts.append(agenda + "\nOnly mention tasks from this list; don't invent any.")
    if suggestion:
        t = suggestion["task"]
        when = " ".join(x for x in (t.get("due_date"), t.get("due_time")) if x) or "no date"
        parts.append(
            f"The user is asking you to set up a {'reminder' if suggestion['intent'] == 'reminder' else 'task'}. "
            f"The app has prepared it (\"{t['title']}\", {when}"
            f"{', ' + suggestion['recurrence_text'] if suggestion.get('recurrence_text') else ''}) and shows the "
            "user a Create button under your reply. You cannot create it yourself: briefly confirm the details and "
            "ask them to press Create. Never say it has already been set."
        )
    if settings.custom_instructions.strip():
        parts.append("The user's instructions for how you should respond:\n" + settings.custom_instructions.strip())
    return "\n".join(p for p in parts if p)


def to_chat_message(msg: dict, attachments_root: Path, include_images: bool) -> ChatMessage:
    content = msg["content"]
    images: list[str] = []
    for a in msg.get("metadata", {}).get("attachments", []):
        if a["kind"] in ("text", "document"):
            content += f"\n\n[Attached file: {a['name']}]\n```\n{att.read_text(attachments_root, a)}\n```"
        elif a["kind"] == "image":
            if include_images:
                images.append(att.read_base64(attachments_root, a))
            else:
                content += f"\n\n[An image named {a['name']} was attached, but the current model cannot see images.]"
    return ChatMessage(role=msg["role"], content=content, images=images)


def build(
    history: list[dict], display_name: str | None, settings: AppSettings, attachments_root: Path,
    vision: bool, memories: list[dict] | None = None, sources: list[dict] | None = None,
    agenda: str | None = None, suggestion: dict | None = None,
) -> list[ChatMessage]:
    """System prompt + as much recent history as fits in the context window.

    The newest message is always included; older ones are dropped first.
    """
    system = ChatMessage("system", system_prompt(display_name, settings, memories=memories, sources=sources,
                                                 agenda=agenda, suggestion=suggestion))
    budget = int((settings.context_length - RESERVED_REPLY_TOKENS) * CHARS_PER_TOKEN) - len(system.content)
    chosen: list[ChatMessage] = []
    for msg in reversed(history):
        if msg["role"] not in ("user", "assistant") or msg.get("metadata", {}).get("error"):
            continue
        cm = to_chat_message(msg, attachments_root, include_images=vision)
        cost = len(cm.content) + 800 * len(cm.images)
        if chosen and cost > budget:
            break
        chosen.append(cm)
        budget -= cost
    chosen.reverse()
    # Models expect the conversation to start with a user turn.
    while chosen and chosen[0].role != "user":
        chosen.pop(0)
    if sources and chosen and chosen[-1].role == "user":
        # Small models follow an instruction next to the question far better than one in the system prompt.
        last = chosen[-1]
        chosen[-1] = ChatMessage("user", last.content + CITE_REMINDER, images=last.images)
    return [system, *chosen]
