"""Turning an instruction into a plan of tool steps, with the local model.

The model must answer with JSON that matches PLAN_SCHEMA (structured output).
Every step is then checked here: unknown tools are dropped, arguments are
validated, and anything wrong is reported rather than guessed.
"""

from __future__ import annotations

import json
from datetime import datetime

from ..automation.tools import TOOLS

MAX_STEPS = 10
MAX_ROUNDS = 4

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "goal": {"type": "string"},
        "steps": {"type": "array", "maxItems": MAX_STEPS, "items": {
            "type": "object",
            "properties": {"tool": {"type": "string", "enum": list(TOOLS)}, "args": {"type": "object"},
                           "why": {"type": "string"}},
            "required": ["tool", "args", "why"]}},
        "then": {"type": "string", "enum": ["done", "plan_again"]},
    },
    "required": ["goal", "steps", "then"],
}


def tool_list() -> str:
    lines = []
    for t in TOOLS.values():
        args = ", ".join(f"{k}{'' if p.required else '?'}: {p.type}" for k, p in t.params.items())
        lines.append(f"- {t.name}({args}): {t.summary}")
    return "\n".join(lines)


SYSTEM = """You are the planning part of a personal assistant that works on the user's Mac.
Turn the user's instruction into steps that use ONLY these tools:

{tools}

Rules:
- Paths: relative paths are inside the user's Workspace folder. Approved folders:
{roots}
  Prefer working inside approved folders. Never touch anything the instruction doesn't need.
- Use an earlier step's output in a later step's text arguments by writing {{{{step N}}}} (N = step number in this plan,
  starting at 1). Example: read_file → compose with material "{{{{step 1}}}}" → create_document with content "{{{{step 2}}}}".
- If you must first look at something before deciding what to do with it (e.g. organising a folder: you need the
  file names), plan ONLY the looking steps (list_folder, search_files, read_file…) and set "then" to "plan_again".
  You'll get their results and plan the rest with the real names. Never guess names you haven't seen.
- {{{{step N}}}} is the step's whole text output: use it for text (material, content), never inside a path. Write
  paths out in full, using names you've seen.
- Don't invent file names or contents you haven't seen. Don't delete (trash) unless the user asked for it.
- Keep plans short: at most {max_steps} steps. Each "why" is a few words.
- If the instruction can't be done with these tools, return no steps and explain in "goal".
Answer with JSON only."""

EXAMPLE = """Example instruction: "Make a list of my PDFs in University as a spreadsheet"
Example answer: {"goal": "Spreadsheet of the PDFs in University", "steps": [
 {"tool": "search_files", "args": {"query": ".pdf", "folder": "~/Documents/University", "content": false}, "why": "Find the PDFs"},
 {"tool": "run_python", "args": {"code": "rows = [['File']] + [[l] for l in '''{{step 1}}'''.splitlines()[1:]]\\nimport csv; csv.writer(open('pdfs.csv','w')).writerows(rows)"}, "why": "..."}],
 "then": "done"}
(A simpler way: compose a list, then create_spreadsheet.)"""


def system_prompt(roots: list[dict], workspace: str) -> str:
    rl = "\n".join(f"  - {r['path']} ({'read and write' if r['access'] == 'readwrite' else 'read only'}"
                   f"{', the Workspace' if r['builtin'] else ''})" for r in roots)
    return SYSTEM.format(tools=tool_list(), roots=rl or f"  - {workspace}", max_steps=MAX_STEPS) + "\n\n" + EXAMPLE


def first_prompt(instruction: str, memories: list[dict], now: datetime) -> str:
    mem = "\n".join(f"- {m['content']}" for m in memories)
    return (f"Today is {now:%A %-d %B %Y, %H:%M}.\n"
            + (f"What you know about the user (confirmed):\n{mem}\n\n" if mem else "")
            + f"INSTRUCTION:\n{instruction}")


def next_prompt(instruction: str, done_steps: list[dict], round_no: int) -> str:
    lines = []
    for s in done_steps:
        out = s.get("output_text") or s.get("error") or ""
        lines.append(f"Step {s['position']} {s['tool']}({json.dumps(s['args'])[:300]}) → {s['status']}:\n{out[:2500]}")
    failed = [s for s in done_steps if s["status"] in ("failed", "skipped")]
    fix = ("\n\nSome steps failed or were skipped (see their errors). Fix that with different steps; don't repeat a "
           "step that failed the same way." if failed else "")
    return (f"INSTRUCTION:\n{instruction}\n\nSteps so far and their results:\n" + "\n\n".join(lines) + fix
            + f"\n\nThis is planning round {round_no} of {MAX_ROUNDS}. Plan the remaining steps (numbering continues from "
              f"step {len(done_steps) + 1}; you can refer to any step above with {{{{step N}}}}). If the instruction is "
              "already done, return no steps and \"then\": \"done\".")


def parse(raw: str) -> dict:
    """The model's plan, checked. Returns {goal, then, steps: [{tool, args, why, problem?}]}."""
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"The model's plan wasn't valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise ValueError("The model's plan wasn't an object")
    steps = []
    for s in (data.get("steps") or [])[:MAX_STEPS]:
        if not isinstance(s, dict):
            continue
        tool = TOOLS.get(str(s.get("tool")))
        why = str(s.get("why") or "")[:300]
        if not tool:
            steps.append({"tool": str(s.get("tool"))[:60], "args": {}, "why": why,
                          "problem": "Not one of the available tools"})
            continue
        try:
            args = tool.prepare(s.get("args") or {})
            steps.append({"tool": tool.name, "args": args, "why": why})
        except Exception as exc:  # noqa: BLE001 - reported on the step
            steps.append({"tool": tool.name, "args": s.get("args") if isinstance(s.get("args"), dict) else {},
                          "why": why, "problem": f"Bad arguments: {exc}"})
    then = data.get("then") if data.get("then") in ("done", "plan_again") else "done"
    return {"goal": str(data.get("goal") or "")[:500], "steps": steps, "then": then}


LOOK_TOOLS = {"list_folder", "search_files", "read_file", "file_info", "list_apps", "read_window", "list_tasks",
              "recent_activity", "recall_memories", "search_knowledge", "list_calendar_events", "analyse_project"}


def needs_another_round(steps: list[dict], first_position: int) -> bool:
    """True if a step looks at something that no later step in the plan uses.

    Small models often list a folder and then stop, or act on names they guessed. When what was looked at isn't fed
    into a later step, the agent re-plans with the real results instead of finishing.
    """
    text = json.dumps([s.get("args") for s in steps])
    for i, s in enumerate(steps):
        if s["tool"] not in LOOK_TOOLS or s.get("problem"):
            continue
        n = first_position + i
        if not any(m in text for m in (f"{{{{step {n}}}}}", f"{{{{step{n}}}}}", f"{{{{{n}}}}}")):
            later = steps[i + 1:]
            if any(t["tool"] not in LOOK_TOOLS for t in later) or not later:
                return True
    return False
