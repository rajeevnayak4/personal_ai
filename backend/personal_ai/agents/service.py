"""Runs agent tasks: plan → classify → execute → verify → report → remember.

One run is advanced at a time on a background thread. A run stops at the first
step that needs approval and continues when the user decides. Nothing is ever
reported as done unless its tool returned and its verification passed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from ..ai_engine import AIProvider, ChatMessage, GenerationOptions, ProviderError
from ..automation import desktop, tools
from ..core import activity, clock
from ..core.settings import get_settings
from ..database import connect
from ..permissions.policy import Assessment, Policy
from . import planner

log = logging.getLogger("personal_ai.agents")
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
FINISHED = ("succeeded", "partial", "failed", "cancelled")
PLACEHOLDER = re.compile(r"\{\{\s*(?:step\s*)?(\d+)\s*\}\}", re.I)


class AgentError(ValueError):
    pass


def _j(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _step_row(r) -> dict:
    d = dict(r)
    d["args"] = json.loads(d["args"] or "{}")
    d["output"] = json.loads(d["output"]) if d["output"] else None
    d["verified"] = None if d["verified"] is None else bool(d["verified"])
    return d


class AgentService:
    def __init__(self, provider: AIProvider, db_path: Path, data_dir: Path, workspace: Path, memory=None,
                 knowledge=None, chat=None, protected: tuple[Path, ...] = (), app_code: tuple[Path, ...] = ()):
        self.provider = provider
        self.db_path = db_path
        self.data_dir = data_dir
        self.workspace = workspace
        self.memory = memory
        self.knowledge = knowledge
        self.chat = chat
        self.protected = protected
        self.app_code = app_code
        self._queue: queue.Queue[int | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.current: int | None = None
        self.synchronous = False   # tests: advance in the calling thread

    # ---- lifecycle -----------------------------------------------------------------
    def start(self) -> None:
        from ..permissions.policy import ensure_workspace
        conn = connect(self.db_path)
        try:
            ensure_workspace(conn, self.workspace)
            self.recover(conn)
        finally:
            conn.close()
        if self.synchronous or self._thread:
            return
        self._thread = threading.Thread(target=self._loop, name="agent-runner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread:
            self._queue.put(None)
            self._thread.join(timeout=5)
            self._thread = None

    def recover(self, conn) -> None:
        """Runs that were mid-way when the app closed are reported as interrupted (not re-run)."""
        conn.execute(f"""UPDATE agent_steps SET status = 'failed', error = 'The app closed while this step was running; '
                         || 'it may be incomplete.', finished_at = {NOW} WHERE status = 'running'""")
        for (eid,) in conn.execute("SELECT id FROM agent_executions WHERE status IN ('planning', 'running')").fetchall():
            conn.execute(f"UPDATE agent_executions SET status = 'running' WHERE id = ?", (eid,))
            conn.execute(f"UPDATE agent_steps SET status = 'skipped', error = 'Not run: the app closed first.' "
                         f"WHERE execution_id = ? AND status = 'pending'", (eid,))
            conn.commit()
            self._finish(conn, eid, error="The app closed before this task finished.")
        conn.commit()

    def _loop(self) -> None:
        while True:
            eid = self._queue.get()
            if eid is None:
                return
            try:
                self.advance(eid)
            except Exception:  # noqa: BLE001 - the run is marked failed, the worker keeps going
                log.exception("Agent run %s failed", eid)
                conn = connect(self.db_path)
                try:
                    self._finish(conn, eid, error="Something went wrong inside the agent. See the log.")
                finally:
                    conn.close()

    def _kick(self, eid: int) -> None:
        if self.synchronous:
            self.advance(eid)
        else:
            self._queue.put(eid)

    # ---- reading ---------------------------------------------------------------------
    def get(self, conn, eid: int) -> dict | None:
        r = conn.execute("SELECT * FROM agent_executions WHERE id = ?", (eid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["result"] = json.loads(d["result"]) if d["result"] else None
        d["steps"] = [_step_row(s) for s in conn.execute(
            "SELECT * FROM agent_steps WHERE execution_id = ? ORDER BY position", (eid,))]
        d["approvals"] = [self._approval(a) for a in conn.execute(
            "SELECT * FROM approval_requests WHERE execution_id = ? ORDER BY id", (eid,))]
        d["active"] = self.current == eid
        return d

    def list(self, conn, limit: int = 50) -> list[dict]:
        rows = conn.execute(
            """SELECT e.id, e.instruction, e.goal, e.status, e.model, e.summary, e.created_at, e.finished_at,
                      (SELECT COUNT(*) FROM agent_steps s WHERE s.execution_id = e.id) AS steps,
                      (SELECT COUNT(*) FROM agent_steps s WHERE s.execution_id = e.id AND s.status = 'done') AS done,
                      (SELECT COUNT(*) FROM approval_requests a WHERE a.execution_id = e.id AND a.status = 'pending') AS waiting
               FROM agent_executions e ORDER BY e.id DESC LIMIT ?""", (limit,)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _approval(r) -> dict:
        d = dict(r)
        d["detail"] = json.loads(d["detail"]) if d["detail"] else {}
        return d

    def pending_approvals(self, conn) -> list[dict]:
        return [self._approval(a) for a in conn.execute(
            """SELECT a.*, e.instruction FROM approval_requests a LEFT JOIN agent_executions e ON e.id = a.execution_id
               WHERE a.status = 'pending' ORDER BY a.id""")]

    # ---- creating and deciding --------------------------------------------------------
    def create(self, conn, instruction: str) -> dict:
        instruction = " ".join(instruction.split()) if "\n" not in instruction else instruction.strip()
        if not 3 <= len(instruction) <= 4000:
            raise AgentError("Describe the task in 3 to 4,000 characters")
        cur = conn.execute("INSERT INTO agent_executions (instruction, status, updated_at) VALUES (?, 'planning', "
                           f"{NOW})", (instruction,))
        conn.commit()
        activity.log(conn, "agents", "run_started", {"id": cur.lastrowid})
        eid = cur.lastrowid
        self._kick(eid)
        return self.get(conn, eid)  # type: ignore[return-value]

    def decide(self, conn, approval_id: int, decision: str, always: bool = False) -> dict:
        a = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone()
        if not a:
            raise KeyError(approval_id)
        if a["status"] != "pending":
            raise AgentError(f"This was already {a['status']}")
        if decision not in ("approve", "deny"):
            raise AgentError("Decide approve or deny")
        detail = json.loads(a["detail"] or "{}")
        conn.execute(f"UPDATE approval_requests SET status = ?, decided_at = {NOW} WHERE id = ?",
                     ("approved" if decision == "approve" else "denied", approval_id))
        if decision == "approve" and always and detail.get("trust_app"):
            desktop.trust(conn, detail["trust_app"])
            activity.log(conn, "agents", "app_trusted", {"app": detail["trust_app"]})
        conn.commit()
        activity.log(conn, "agents", "step_approved" if decision == "approve" else "step_denied",
                     {"execution": a["execution_id"], "action": a["action"]})
        if a["execution_id"]:
            conn.execute(f"UPDATE agent_executions SET status = 'running', updated_at = {NOW} WHERE id = ? "
                         "AND status = 'awaiting_approval'", (a["execution_id"],))
            conn.commit()
            self._kick(a["execution_id"])
        return self._approval(conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone())

    def cancel(self, conn, eid: int) -> dict:
        e = conn.execute("SELECT status FROM agent_executions WHERE id = ?", (eid,)).fetchone()
        if not e:
            raise KeyError(eid)
        if e["status"] in FINISHED:
            return self.get(conn, eid)  # type: ignore[return-value]
        conn.execute(f"UPDATE agent_executions SET status = 'cancelled', updated_at = {NOW} WHERE id = ?", (eid,))
        conn.execute(f"UPDATE approval_requests SET status = 'expired', decided_at = {NOW} WHERE execution_id = ? "
                     "AND status = 'pending'", (eid,))
        conn.execute("UPDATE agent_steps SET status = 'skipped', error = 'Cancelled by you' WHERE execution_id = ? "
                     "AND status IN ('pending', 'awaiting_approval')", (eid,))
        conn.commit()
        if self.current != eid:
            self._finish(conn, eid)
        return self.get(conn, eid)  # type: ignore[return-value]

    def delete(self, conn, eid: int) -> None:
        if self.current == eid:
            raise AgentError("This task is running; cancel it first")
        conn.execute("DELETE FROM agent_executions WHERE id = ?", (eid,))
        conn.commit()

    # ---- model ---------------------------------------------------------------------------
    def model_for(self, settings) -> str:
        installed = self.chat.chat_models() if self.chat else []
        if settings.agent_model and settings.agent_model in installed:
            return settings.agent_model
        if self.chat:
            return self.chat.resolve_model(None, None, settings)
        raise ProviderError("No model is available")

    def _complete(self, model: str, system: str, user: str, schema: dict | None = None, max_tokens: int = 1800) -> str:
        if self.chat:
            self.chat.writing += 1
        try:
            opts = GenerationOptions(temperature=0.1, context_length=8192, max_tokens=max_tokens, format=schema,
                                     keep_alive="15m")
            return asyncio.run(self.provider.complete(model, [ChatMessage("system", system), ChatMessage("user", user)], opts))
        finally:
            if self.chat:
                self.chat.writing -= 1

    # ---- the run ---------------------------------------------------------------------------
    def _policy(self, conn, settings) -> Policy:
        return Policy(conn, settings, self.data_dir, self.workspace, self.protected, self.app_code)

    def _context(self, conn, eid: int, settings, model: str) -> tools.ToolContext:
        policy = self._policy(conn, settings)
        ctx = tools.ToolContext(conn=conn, policy=policy, settings=settings,
                                run_dir=policy.workspace / ".agent-runs" / str(eid), provider=self.provider,
                                model=model, memory=self.memory, knowledge=self.knowledge, execution_id=eid,
                                history_dir=policy.workspace / ".history" / str(eid))
        # What earlier steps of this run created, and the windows they read.
        for s in conn.execute("SELECT tool, output FROM agent_steps WHERE execution_id = ? AND status = 'done' "
                              "ORDER BY position", (eid,)):
            out = json.loads(s["output"] or "{}")
            for c in out.get("changed") or []:
                if c.get("action") == "created":
                    ctx.created.add(c["path"])
            if s["tool"] == "read_window" and out.get("window"):
                ctx.windows[desktop._norm(out["window"].get("app", ""))] = out["window"]
        return ctx

    def advance(self, eid: int) -> None:
        conn = connect(self.db_path)
        self.current = eid
        try:
            self._advance(conn, eid)
        finally:
            self.current = None
            conn.close()

    def _status(self, conn, eid: int) -> str:
        return conn.execute("SELECT status FROM agent_executions WHERE id = ?", (eid,)).fetchone()["status"]

    def _advance(self, conn, eid: int) -> None:
        e = conn.execute("SELECT * FROM agent_executions WHERE id = ?", (eid,)).fetchone()
        if not e or e["status"] in FINISHED:
            return
        settings = get_settings(conn)
        try:
            model = e["model"] or self.model_for(settings)
        except ProviderError as exc:
            self._finish(conn, eid, error=str(exc))
            return
        if not e["started_at"]:
            conn.execute(f"UPDATE agent_executions SET model = ?, started_at = {NOW} WHERE id = ?", (model, eid))
            conn.commit()
        if e["rounds"] == 0 and not self._plan(conn, eid, model, e["instruction"], 1):
            return
        while True:
            if self._status(conn, eid) == "cancelled":
                self._finish(conn, eid)
                return
            step = conn.execute("""SELECT * FROM agent_steps WHERE execution_id = ? AND status IN ('pending', 'awaiting_approval')
                                   ORDER BY position LIMIT 1""", (eid,)).fetchone()
            if step is None:
                e = conn.execute("SELECT * FROM agent_executions WHERE id = ?", (eid,)).fetchone()
                result = json.loads(e["result"] or "{}")
                failed_now = conn.execute(
                    "SELECT COUNT(*) FROM agent_steps WHERE execution_id = ? AND round = ? AND status IN ('failed', 'skipped')",
                    (eid, e["rounds"])).fetchone()[0]
                if (result.get("then") == "plan_again" or failed_now) and e["rounds"] < planner.MAX_ROUNDS:
                    if not self._plan(conn, eid, model, e["instruction"], e["rounds"] + 1):
                        return
                    continue
                self._finish(conn, eid)
                return
            settings = get_settings(conn)
            ctx = self._context(conn, eid, settings, model)
            if not self._step(conn, eid, _step_row(step), ctx):
                return  # waiting for approval

    def _plan(self, conn, eid: int, model: str, instruction: str, round_no: int) -> bool:
        conn.execute(f"UPDATE agent_executions SET status = 'planning', updated_at = {NOW} WHERE id = ?", (eid,))
        conn.commit()
        settings = get_settings(conn)
        policy = self._policy(conn, settings)
        from ..permissions.policy import list_roots
        system = planner.system_prompt(list_roots(conn), str(policy.workspace))
        if round_no == 1:
            mems = []
            if self.memory and settings.memory_enabled:
                try:
                    mems = [m for m in self.memory.for_chat(conn, instruction, limit=6)
                            if m["status"] == "confirmed" and not m["is_sensitive"]]
                except Exception:  # noqa: BLE001 - planning works without memories
                    log.warning("Memories unavailable for planning", exc_info=True)
            user = planner.first_prompt(instruction, mems, clock.now())
        else:
            done = []
            for s in conn.execute("SELECT * FROM agent_steps WHERE execution_id = ? ORDER BY position", (eid,)):
                d = _step_row(s)
                d["output_text"] = (d["output"] or {}).get("text")
                done.append(d)
            user = planner.next_prompt(instruction, done, round_no)
        try:
            raw = self._complete(model, system, user, planner.PLAN_SCHEMA)
            plan = planner.parse(raw)
        except (ProviderError, ValueError) as exc:
            if round_no == 1:
                self._finish(conn, eid, error=f"Couldn't make a plan: {exc}")
                return False
            plan = {"goal": None, "steps": [], "then": "done"}
            log.warning("Re-planning failed for run %s: %s", eid, exc)
        start = conn.execute("SELECT COALESCE(MAX(position), 0) FROM agent_steps WHERE execution_id = ?",
                             (eid,)).fetchone()[0]
        if plan["then"] == "done" and round_no < planner.MAX_ROUNDS and plan["steps"] \
                and planner.needs_another_round(plan["steps"], start + 1):
            plan["then"] = "plan_again"   # it looked at something but didn't use it: plan again with the results
        ctx = self._context(conn, eid, settings, model)
        for i, s in enumerate(plan["steps"], 1):
            if s.get("problem"):
                a = Assessment("blocked", "none", s["problem"])
            else:
                a = tools.assess(tools.TOOLS[s["tool"]], self._fill(conn, eid, s["args"], preview=True), ctx)
            conn.execute("""INSERT INTO agent_steps (execution_id, position, round, tool, args, why, capability, risk,
                            risk_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (eid, start + i, round_no, s["tool"], _j(s["args"]), s["why"], a.capability, a.risk, a.reason))
        result = {"then": plan["then"]}
        if round_no == 1:
            conn.execute("UPDATE agent_executions SET goal = ? WHERE id = ?", (plan["goal"] or None, eid))
        conn.execute(f"UPDATE agent_executions SET status = 'running', rounds = ?, result = ?, updated_at = {NOW} "
                     "WHERE id = ? AND status = 'planning'", (round_no, _j(result), eid))
        conn.commit()
        if round_no == 1 and not plan["steps"]:
            self._finish(conn, eid, error=plan["goal"] or "The model couldn't turn this into steps with the available tools.")
            return False
        return True

    PATH_ARGS = {"path", "source", "destination", "folder", "cwd", "to"}

    def _fill(self, conn, eid: int, value: Any, preview: bool = False, key: str | None = None) -> Any:
        """Replaces {{step N}} with step N's output text."""
        if isinstance(value, dict):
            return {k: self._fill(conn, eid, v, preview, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self._fill(conn, eid, v, preview) for v in value]
        if key in self.PATH_ARGS and isinstance(value, str) and PLACEHOLDER.search(value) and not preview:
            filled = self._fill(conn, eid, value, preview)
            if "\n" in filled.strip() or len(filled) > 400:
                raise AgentError(f"“{key}” must be a file or folder path, but the step output put there is a whole "
                                 "listing. Use the actual names.")
            return filled.strip()
        if not isinstance(value, str) or "{{" not in value:
            return value

        def sub(m: re.Match) -> str:
            n = int(m.group(1))
            row = conn.execute("SELECT status, output FROM agent_steps WHERE execution_id = ? AND position = ?",
                               (eid, n)).fetchone()
            if row is None or row["status"] != "done":
                if preview:
                    return f"[output of step {n}]"
                raise AgentError(f"Needs the result of step {n}, which didn't complete.")
            return (json.loads(row["output"] or "{}").get("text") or "")[:tools.OUTPUT_TEXT]
        return PLACEHOLDER.sub(sub, value)

    def _step(self, conn, eid: int, step: dict, ctx: tools.ToolContext) -> bool:
        """Runs one step. Returns False if the run must wait for approval."""
        sid, pos = step["id"], step["position"]
        tool = tools.TOOLS.get(step["tool"])
        if tool is None or (step["capability"] == "none" and step["risk"] == "blocked"
                            and (step["risk_reason"] or "").startswith(("Not one of", "Bad arguments"))):
            self._set(conn, sid, status="blocked", error=step["risk_reason"] or "Unknown tool")
            return True
        try:
            args = tool.prepare(self._fill(conn, eid, step["args"]))
        except (AgentError, tools.ToolError) as exc:
            self._set(conn, sid, status="skipped", error=str(exc))
            return True
        ctx.step = pos
        a = tools.assess(tool, args, ctx)  # checked again now: files and windows may have changed
        self._set(conn, sid, risk=a.risk, capability=a.capability, risk_reason=a.reason)
        if a.risk == "blocked":
            self._set(conn, sid, status="blocked", error=a.reason)
            return True
        if a.risk != "routine":
            approval = conn.execute("SELECT * FROM approval_requests WHERE step_id = ? ORDER BY id DESC LIMIT 1",
                                    (sid,)).fetchone()
            if approval and approval["status"] == "denied":
                self._set(conn, sid, status="denied", error="You said no to this step.")
                return True
            if not approval or approval["status"] not in ("approved",):
                if not approval or approval["status"] != "pending":
                    self._ask(conn, eid, step, args, a)
                self._set(conn, sid, status="awaiting_approval")
                conn.execute(f"UPDATE agent_executions SET status = 'awaiting_approval', updated_at = {NOW} WHERE id = ?",
                             (eid,))
                conn.commit()
                return False
            ctx.approved = True
        self._run(conn, sid, tool, args, ctx)
        return True

    def _ask(self, conn, eid: int, step: dict, args: dict, a: Assessment) -> None:
        shown = {k: (v[:3000] + "…" if isinstance(v, str) and len(v) > 3000 else v) for k, v in args.items()}
        detail = {"tool": step["tool"], "args": shown, "why": step["why"], "capability": a.capability,
                  "trust_app": a.trust_app, "position": step["position"]}
        conn.execute("""INSERT INTO approval_requests (execution_id, step_id, action, risk_level, reason, detail)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (eid, step["id"], f"{step['tool']}", a.risk, a.reason, _j(detail)))
        conn.execute("INSERT INTO notifications (kind, title, body) VALUES ('approval', 'Your OK is needed', ?)",
                     (f"Step {step['position']}: {a.reason}"[:300],))
        conn.commit()

    def _run(self, conn, sid: int, tool: tools.Tool, args: dict, ctx: tools.ToolContext) -> None:
        attempts = 0
        while True:
            attempts += 1
            self._set(conn, sid, status="running", attempts=attempts, started_at=clock.utc_now_iso())
            try:
                out = tool.run(args, ctx)
            except tools.ToolError as exc:
                self._set(conn, sid, status="failed", error=str(exc), finished_at=clock.utc_now_iso())
                return
            except (OSError, ProviderError, ValueError) as exc:
                if tool.retry_safe and attempts < 2:
                    log.info("Retrying safe step %s after %s", sid, exc)
                    continue
                self._set(conn, sid, status="failed", error=f"{type(exc).__name__}: {exc}"[:1000],
                          finished_at=clock.utc_now_iso())
                return
            break
        ok, note = (True, "Nothing to check") if tool.verify is None else (None, "")
        if tool.verify is not None:
            try:
                ok, note = tool.verify(args, out, ctx)
            except Exception as exc:  # noqa: BLE001 - a failed check is reported, never hidden
                ok, note = False, f"Couldn't check the result: {exc}"
        if len(out.get("text") or "") > 20000:
            out["text"] = out["text"][:20000] + "\n[…]"
        self._set(conn, sid, status="done" if ok else "failed", output=_j(out),
                  verified=None if tool.verify is None else int(bool(ok)), verify_note=note,
                  error=None if ok else f"The result didn't check out: {note}", finished_at=clock.utc_now_iso())

    def _set(self, conn, sid: int, **fields) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE agent_steps SET {sets} WHERE id = ?", [*fields.values(), sid])
        conn.commit()

    def _finish(self, conn, eid: int, error: str | None = None) -> None:
        e = conn.execute("SELECT * FROM agent_executions WHERE id = ?", (eid,)).fetchone()
        if not e:
            return
        steps = [_step_row(s) for s in conn.execute("SELECT * FROM agent_steps WHERE execution_id = ? ORDER BY position", (eid,))]
        counts: dict[str, int] = {}
        for s in steps:
            counts[s["status"]] = counts.get(s["status"], 0) + 1
        changed = []
        for s in steps:
            if s["status"] == "done":
                changed += (s["output"] or {}).get("changed") or []
        done = counts.get("done", 0)
        if e["status"] == "cancelled":
            status = "cancelled"
        elif error and not done:
            status = "failed"
        elif steps and done == len(steps):
            status = "succeeded"
        elif done:
            status = "partial"
        else:
            status = "failed"
        summary = self.summary(steps, status, error)
        result = {**(json.loads(e["result"] or "{}")), "counts": counts, "changed": changed}
        result.pop("then", None)
        conn.execute(f"""UPDATE agent_executions SET status = ?, summary = ?, error = ?, result = ?, finished_at = {NOW},
                         updated_at = {NOW} WHERE id = ?""", (status, summary, error, _j(result), eid))
        conn.commit()
        activity.log(conn, "agents", "run_finished", {"id": eid, "status": status, **counts},
                     level="error" if status == "failed" else "info")
        settings = get_settings(conn)
        if self.memory and settings.agent_save_memory and done and status != "cancelled":
            try:
                when = datetime.now().strftime("%-d %b %Y")
                text = f"On {when} the agent did this task for the user: “{e['instruction'][:300]}”. {summary}"
                r = self.memory.add(conn, content=text[:1000], category="conversational", topic="task",
                                    source=f"agent:{eid}", status="unconfirmed", confidence=0.7, check_duplicates=False)
                conn.execute("UPDATE agent_executions SET memory_id = ? WHERE id = ?", (r["memory"]["id"], eid))
                conn.commit()
            except Exception:  # noqa: BLE001 - remembering is optional
                log.warning("Couldn't save the run as a memory", exc_info=True)

    @staticmethod
    def summary(steps: list[dict], status: str, error: str | None) -> str:
        """Plain facts from the step records (not written by the model)."""
        done = [s for s in steps if s["status"] == "done"]
        parts = []
        if steps:
            parts.append(f"{len(done)} of {len(steps)} steps completed.")
        files = []
        for s in done:
            for c in (s["output"] or {}).get("changed") or []:
                files.append(f"{c['action']} {Path(c['path']).name}")
        if files:
            parts.append("Files: " + ", ".join(files[:12]) + ("…" if len(files) > 12 else "") + ".")
        for label, st in (("Failed", "failed"), ("Not allowed", "blocked"), ("Declined by you", "denied"),
                          ("Skipped", "skipped")):
            hit = [f"step {s['position']} ({s['tool']})" for s in steps if s["status"] == st]
            if hit:
                parts.append(f"{label}: " + ", ".join(hit) + ".")
        if error:
            parts.append(error)
        if status == "cancelled":
            parts.append("Cancelled by you.")
        return " ".join(parts) or "Nothing was done."
