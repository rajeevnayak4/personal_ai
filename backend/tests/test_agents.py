"""Phase 6: permissions, sandboxed tools, desktop-control risk and the agent workflow."""

from pathlib import Path

import pytest

from personal_ai.agents import planner
from personal_ai.agents.service import AgentService
from personal_ai.automation import desktop, sandbox, tools
from personal_ai.core.settings import get_settings
from personal_ai.database import connect
from personal_ai.permissions import policy as pol


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """The temp folder plays the user's home folder for the policy."""
    monkeypatch.setattr(pol, "HOME", tmp_path)
    return tmp_path


@pytest.fixture()
def agent(client, home):
    svc: AgentService = client.app.state.agents
    svc.synchronous = True
    return svc


@pytest.fixture()
def db(client, config):
    conn = connect(config.db_path)
    yield conn
    conn.close()


@pytest.fixture()
def no_desktop(monkeypatch):
    """Nothing in these tests talks to real apps."""
    calls = []

    def fake_osa(script, args, lang="AppleScript", timeout=30):
        calls.append((script, args))
        return "x-coredata://note/1"
    monkeypatch.setattr(desktop, "_osa", fake_osa)
    monkeypatch.setattr(desktop, "accessibility_enabled", lambda: True)
    return calls


def ws(config) -> Path:
    return Path(config.workspace).resolve()


def run_plan(client, provider, instruction, *plans):
    provider.plans = list(plans)
    r = client.post("/api/agents", json={"instruction": instruction})
    assert r.status_code == 202, r.text
    return client.get(f"/api/agents/{r.json()['id']}").json()


def plan(*steps, then="done", goal="Do the thing"):
    return {"goal": goal, "steps": [{"tool": t, "args": a, "why": "because"} for t, a in steps], "then": then}


# ---- policy ---------------------------------------------------------------------------
def make_policy(db, config, home, **settings):
    s = get_settings(db).model_copy(update=settings)
    return pol.Policy(db, s, config.data_dir, ws(config), app_code=(home / "app-src",))


def test_workspace_is_created_and_approved(client, config, home):
    roots = client.get("/api/workspace/roots").json()
    assert len(roots) == 1 and roots[0]["builtin"] and roots[0]["access"] == "readwrite"
    assert (ws(config) / "README.txt").exists()


def test_policy_paths(db, config, home, agent):
    p = make_policy(db, config, home)
    w = ws(config)
    assert p.read(w / "notes.txt").risk == "routine"
    assert p.write(w / "new.txt").risk == "routine"
    (w / "old.txt").write_text("x")
    assert p.write(w / "old.txt", overwrite=True).risk == "sensitive"
    assert p.write(w / "old.txt", removing=True).risk == "sensitive"
    assert p.write(w, removing=True).risk == "blocked"
    assert p.read(home / "Desktop" / "a.txt").risk == "sensitive"
    assert p.read(config.data_dir / "personal_ai.db").risk == "blocked"
    assert p.read(home / ".ssh" / "id_rsa").risk == "blocked"
    assert p.read(home / "proj" / ".env").risk == "blocked"
    assert p.write(home / "app-src" / "main.py").risk == "blocked"
    assert p.write(Path("/etc/hosts")).risk == "blocked"
    # Relative paths go to the workspace; ../ escapes are resolved, not trusted.
    assert p.resolve("a/b.txt") == w / "a" / "b.txt"
    assert p.resolve("../escape.txt") == home / "escape.txt"


def test_permission_levels_only_tighten(db, config, home, agent):
    p = make_policy(db, config, home, perm_write="ask")
    assert p.apply_settings(p.write(ws(config) / "a.txt")).risk == "sensitive"
    p = make_policy(db, config, home, perm_read="off")
    assert p.apply_settings(p.read(ws(config) / "a.txt")).risk == "blocked"
    p = make_policy(db, config, home, perm_write="auto")
    assert p.apply_settings(p.read(home / ".ssh" / "k")).risk == "blocked"


def test_approved_folders_api(client, home, agent):
    (home / "University").mkdir()
    r = client.post("/api/workspace/roots", json={"path": str(home / "University"), "access": "read"})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert client.patch(f"/api/workspace/roots/{rid}", json={"access": "readwrite"}).json()["access"] == "readwrite"
    # Refused: the whole home folder, secret folders, duplicates, the app's data
    assert client.post("/api/workspace/roots", json={"path": str(home)}).status_code == 422
    (home / ".ssh").mkdir()
    assert client.post("/api/workspace/roots", json={"path": str(home / ".ssh")}).status_code == 422
    assert client.post("/api/workspace/roots", json={"path": str(home / "University")}).status_code == 422
    builtin = next(r for r in client.get("/api/workspace/roots").json() if r["builtin"])
    assert client.delete(f"/api/workspace/roots/{builtin['id']}").status_code == 422
    assert client.patch(f"/api/workspace/roots/{builtin['id']}", json={"access": "read"}).status_code == 422
    assert client.delete(f"/api/workspace/roots/{rid}").status_code == 204


def test_folder_containing_app_data_stays_read_only(client, config, home, agent):
    # The temp "home" holds the app's data folder, so approving a parent for writing is refused.
    r = client.post("/api/workspace/roots", json={"path": str(config.data_dir.parent), "access": "readwrite"})
    assert r.status_code == 422


# ---- sandbox ---------------------------------------------------------------------------
pytestmark_sandbox = pytest.mark.skipif(not sandbox.available(), reason="sandbox-exec not available")


@pytestmark_sandbox
def test_sandbox_blocks_writes_reads_and_network(tmp_path, home):
    run = tmp_path / "run"
    secret = Path(__file__).resolve()   # under the real home folder, which the sandbox hides
    assert secret.is_relative_to(Path.home())
    script = run / "s.py"
    run.mkdir()
    script.write_text(f"""
import socket, pathlib
pathlib.Path('ok.txt').write_text('fine')
for what, fn in [('write', lambda: pathlib.Path({str(home / 'out.txt')!r}).write_text('x')),
                 ('read', lambda: pathlib.Path({str(secret)!r}).read_text()),
                 ('net', lambda: socket.create_connection(('1.1.1.1', 80), timeout=2))]:
    try:
        fn(); print(what, 'ALLOWED')
    except Exception as e:
        print(what, 'blocked')
""")
    r = sandbox.run(sandbox.python_argv(script), run_dir=run, timeout=20)
    assert r.exit_code == 0, r.stderr
    assert "write blocked" in r.stdout and "read blocked" in r.stdout and "net blocked" in r.stdout
    assert (run / "ok.txt").read_text() == "fine"
    assert not (home / "out.txt").exists()


@pytestmark_sandbox
def test_sandbox_timeout(tmp_path):
    (tmp_path / "loop.py").write_text("while True: pass")
    r = sandbox.run(sandbox.python_argv(tmp_path / "loop.py"), run_dir=tmp_path, timeout=2)
    assert r.timed_out


# ---- tool classification ---------------------------------------------------------------
@pytest.fixture()
def ctx(db, config, home, agent, provider):
    s = get_settings(db)
    p = pol.Policy(db, s, config.data_dir, ws(config))
    return tools.ToolContext(conn=db, policy=p, settings=s, run_dir=ws(config) / ".agent-runs" / "t",
                             provider=provider, model="chat-small:1b", memory=None, knowledge=None, execution_id=0,
                             history_dir=ws(config) / ".history" / "t")


def risk(ctx, tool, **args):
    return tools.assess(tools.TOOLS[tool], tools.TOOLS[tool].prepare(args), ctx).risk


@pytestmark_sandbox
def test_command_classification(ctx):
    assert risk(ctx, "run_command", command="ls -la") == "routine"
    assert risk(ctx, "run_command", command="git status") == "routine"
    assert risk(ctx, "run_command", command="python3 --version") == "routine"
    assert risk(ctx, "run_command", command="ls | grep a") == "blocked"
    assert risk(ctx, "run_command", command="rm -rf build") == "dangerous"
    assert risk(ctx, "run_command", command="sudo ls") == "blocked"
    assert risk(ctx, "run_command", command="bash -c ls") == "blocked"
    assert risk(ctx, "run_command", command="python3 -c 'print(1)'") == "blocked"
    assert risk(ctx, "run_command", command="osascript -e 'beep'") == "blocked"
    assert risk(ctx, "run_command", command="curl https://example.com") == "dangerous"
    assert risk(ctx, "run_command", command="git push") == "dangerous"
    assert risk(ctx, "run_command", command="find . -delete") == "dangerous"
    assert risk(ctx, "run_command", command="cat ~/.ssh/id_rsa") == "blocked"
    # Running tests or scripts without changing files is routine: the sandbox gives no write access.
    assert risk(ctx, "run_command", command="python3 -m unittest") == "routine"
    assert risk(ctx, "run_command", command="python3 -m unittest", changes_files=True) == "dangerous"
    assert risk(ctx, "run_command", command="git commit -m x") == "dangerous"


def test_file_tool_classification(ctx, config):
    (ws(config) / "a.txt").write_text("x")
    assert risk(ctx, "write_file", path="new.txt", content="hi") == "routine"
    assert risk(ctx, "write_file", path="a.txt", content="hi") == "sensitive"
    assert risk(ctx, "trash", path="a.txt") == "sensitive"
    assert risk(ctx, "read_file", path="a.txt") == "routine"
    assert risk(ctx, "compose", instructions="write") == "routine"
    assert risk(ctx, "send_email", to="a@b.c", subject="s", body="b") == "dangerous"
    assert risk(ctx, "open_website", url="https://example.com") != "routine"
    assert risk(ctx, "recall_memories", query="x", include_sensitive=True) != "routine"


def test_app_control_risk_and_trust(ctx, db):
    assess = lambda app, action, text="": desktop.assess_app(db, ctx.settings, app, action, text)  # noqa: E731
    first = assess("Notes", "Create a note")
    assert first.risk == "sensitive" and first.trust_app
    desktop.trust(db, "Notes")
    assert assess("Notes", "Create a note").risk == "routine"
    assert assess("Notes", "Click", "Delete Note").risk == "dangerous"     # critical words always ask
    assert assess("Terminal", "Type").risk == "blocked"                    # never controllable
    assert assess("My Personal AI", "Click").risk == "blocked"
    desktop.trust(db, "System Settings")
    assert assess("System Settings", "Click").risk == "sensitive"          # always asks
    s = ctx.settings.model_copy(update={"perm_control": "ask"})
    assert desktop.assess_app(db, s, "Notes", "Create").risk == "sensitive"  # trust ignored when set to ask


def test_messaging_return_counts_as_send(ctx, db):
    desktop.trust(db, "Messages")
    assert risk(ctx, "press_keys", app="Messages", keys="return") == "dangerous"


def test_write_tools_and_verification(ctx, config):
    w = ws(config)
    t = tools.TOOLS["write_file"]
    a = t.prepare({"path": "notes/plan.md", "content": "# Plan\n"})
    out = t.run(a, ctx)
    assert (w / "notes" / "plan.md").read_text() == "# Plan\n"
    assert t.verify(a, out, ctx)[0]
    sheet = tools.TOOLS["create_spreadsheet"]
    a = sheet.prepare({"path": "marks.xlsx", "rows": [["Subject", "Mark"], ["Maths", 91], ["Physics", "88"]]})
    out = sheet.run(a, ctx)
    ok, note = sheet.verify(a, out, ctx)
    assert ok, note
    from openpyxl import load_workbook
    ws_ = load_workbook(w / "marks.xlsx").active
    assert ws_["A1"].value == "Subject" and ws_["B2"].value == 91 and ws_["B3"].value == 88
    doc = tools.TOOLS["create_document"]
    a = doc.prepare({"path": "report", "title": "Report", "content": "## Summary\nAll good."})
    out = doc.run(a, ctx)
    assert (w / "report.docx").exists() and doc.verify(a, out, ctx)[0]


# ---- planner ----------------------------------------------------------------------------
def test_planner_parse_flags_problems():
    out = planner.parse('{"goal": "g", "steps": [{"tool": "rm_everything", "args": {}, "why": ""},'
                        '{"tool": "read_file", "args": {}, "why": "x"},'
                        '{"tool": "list_folder", "args": {"path": "."}, "why": "look"}], "then": "plan_again"}')
    assert out["steps"][0]["problem"].startswith("Not one of")
    assert out["steps"][1]["problem"].startswith("Bad arguments")
    assert "problem" not in out["steps"][2] and out["then"] == "plan_again"
    with pytest.raises(ValueError):
        planner.parse("not json")


# ---- the agent workflow ------------------------------------------------------------------
def test_routine_run_completes_and_reports(client, provider, agent, config, db):
    provider.reply = "Monday: study. Tuesday: gym."
    run = run_plan(client, provider, "Make me a weekly plan file",
                   plan(("compose", {"instructions": "Write a weekly plan"}),
                        ("write_file", {"path": "week.md", "content": "{{step 1}}"})))
    assert run["status"] == "succeeded", run
    assert [s["status"] for s in run["steps"]] == ["done", "done"]
    assert all(s["risk"] == "routine" for s in run["steps"])
    assert (ws(config) / "week.md").read_text() == "Monday: study. Tuesday: gym."
    assert run["steps"][1]["verified"] is True
    assert "2 of 2 steps completed" in run["summary"] and "week.md" in run["summary"]
    assert run["result"]["changed"][0]["action"] == "created"
    # The outcome is offered as a memory, unconfirmed.
    m = db.execute("SELECT status, source FROM memories WHERE id = ?", (run["memory_id"],)).fetchone()
    assert m["status"] == "unconfirmed" and m["source"] == f"agent:{run['id']}"


def test_failed_step_is_reported_not_hidden(client, provider, agent):
    run = run_plan(client, provider, "Read a file that isn't there",
                   plan(("read_file", {"path": "missing.txt"}),
                        ("write_file", {"path": "copy.txt", "content": "{{step 1}}"})))
    assert run["status"] == "failed"
    assert run["steps"][0]["status"] == "failed" and "doesn't exist" in run["steps"][0]["error"]
    assert run["steps"][1]["status"] == "skipped" and "step 1" in run["steps"][1]["error"]
    assert "Failed: step 1" in run["summary"]


def test_sensitive_step_waits_then_runs_when_approved(client, provider, agent, config):
    (ws(config) / "cv.txt").write_text("old")
    run = run_plan(client, provider, "Update my CV",
                   plan(("write_file", {"path": "cv.txt", "content": "new"}), ("list_folder", {"path": "."})))
    assert run["status"] == "awaiting_approval"
    assert run["steps"][0]["status"] == "awaiting_approval" and run["steps"][1]["status"] == "pending"
    assert (ws(config) / "cv.txt").read_text() == "old"
    pending = client.get("/api/approvals").json()
    assert len(pending) == 1 and pending[0]["detail"]["args"]["content"] == "new"
    assert client.get("/api/agents/status").json()["pending_approvals"] == 1
    note = client.get("/api/notifications/pending").json()["notifications"]
    assert any(n["kind"] == "approval" for n in note)

    client.post(f"/api/approvals/{pending[0]['id']}", json={"decision": "approve"})
    run = client.get(f"/api/agents/{run['id']}").json()
    assert run["status"] == "succeeded"
    assert (ws(config) / "cv.txt").read_text() == "new"
    backups = list((ws(config) / ".history").rglob("*-cv.txt"))
    assert backups and backups[0].read_text() == "old"
    assert client.post(f"/api/approvals/{pending[0]['id']}", json={"decision": "deny"}).status_code == 409


def test_denied_step_is_not_done(client, provider, agent, config):
    (ws(config) / "a.txt").write_text("keep me")
    run = run_plan(client, provider, "Remove a.txt", plan(("trash", {"path": "a.txt"})))
    aid = run["approvals"][0]["id"]
    client.post(f"/api/approvals/{aid}", json={"decision": "deny"})
    run = client.get(f"/api/agents/{run['id']}").json()
    assert run["steps"][0]["status"] == "denied" and run["status"] == "failed"
    assert (ws(config) / "a.txt").exists()
    assert "Declined by you: step 1" in run["summary"]


def test_blocked_step_never_runs(client, provider, agent, home):
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_text("KEY")
    run = run_plan(client, provider, "Show my key", plan(("read_file", {"path": str(home / ".ssh" / "id_rsa")})))
    assert run["steps"][0]["status"] == "blocked" and not run["approvals"]
    assert run["status"] == "failed" and "KEY" not in str(run)


def test_unknown_tool_is_blocked(client, provider, agent):
    run = run_plan(client, provider, "Do something odd", plan(("hack_the_planet", {})))
    assert run["steps"][0]["status"] == "blocked"


def test_always_allow_trusts_the_app(client, provider, agent, no_desktop):
    run = run_plan(client, provider, "Note my groceries", plan(("create_note", {"title": "Groceries", "body": "milk"})))
    a = run["approvals"][0]
    assert a["detail"]["trust_app"] == "notes" or a["detail"]["trust_app"].lower() == "notes"
    client.post(f"/api/approvals/{a['id']}", json={"decision": "approve", "always": True})
    run = client.get(f"/api/agents/{run['id']}").json()
    assert run["status"] == "succeeded" and no_desktop
    assert [t["app"] for t in client.get("/api/apps/trusted").json()] == ["notes"]
    # Next time the same app runs without asking.
    run = run_plan(client, provider, "Another note", plan(("create_note", {"title": "B", "body": "b"})))
    assert run["status"] == "succeeded" and not run["approvals"]
    client.delete("/api/apps/trusted/notes")
    assert client.get("/api/apps/trusted").json() == []


def test_plan_again_uses_what_it_found(client, provider, agent, config):
    (ws(config) / "a.txt").write_text("1")
    (ws(config) / "b.txt").write_text("2")
    run = run_plan(client, provider, "Put my text files in a folder",
                   plan(("list_folder", {"path": "."}), then="plan_again"),
                   plan(("create_folder", {"path": "Texts"}), ("move", {"source": "a.txt", "destination": "Texts/a.txt"})))
    assert run["status"] == "succeeded", [(s["tool"], s["status"], s["error"]) for s in run["steps"]]
    assert run["rounds"] == 2 and len(run["steps"]) == 3
    assert (ws(config) / "Texts" / "a.txt").exists()
    # The second planning call saw the first step's result.
    second = [c for c in provider.calls if c[2].format and "steps" in c[2].format.get("properties", {})][1]
    assert "a.txt" in second[1][-1].content


def test_bad_plan_fails_honestly(client, provider, agent):
    run = run_plan(client, provider, "Anything", "this is not json")
    assert run["status"] == "failed" and "plan" in run["error"].lower()
    run = run_plan(client, provider, "Anything", plan())
    assert run["status"] == "failed" and not run["steps"]


def test_cancel_waiting_run(client, provider, agent, config):
    (ws(config) / "x.txt").write_text("x")
    run = run_plan(client, provider, "Remove x", plan(("trash", {"path": "x.txt"})))
    run = client.post(f"/api/agents/{run['id']}/cancel").json()
    assert run["status"] == "cancelled" and run["steps"][0]["status"] == "skipped"
    assert client.get("/api/approvals").json() == []
    assert client.delete(f"/api/agents/{run['id']}").status_code == 204
    assert client.get(f"/api/agents/{run['id']}").status_code == 404


def test_interrupted_runs_are_marked_on_start(client, agent, db):
    db.execute("INSERT INTO agent_executions (instruction, status) VALUES ('x', 'running')")
    eid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.execute("INSERT INTO agent_steps (execution_id, position, tool, args, status) VALUES (?, 1, 'list_folder', '{}', 'running')",
               (eid,))
    db.commit()
    agent.recover(db)
    run = client.get(f"/api/agents/{eid}").json()
    assert run["status"] == "failed" and run["steps"][0]["status"] == "failed"


def test_permission_off_blocks_at_run_time(client, provider, agent):
    client.patch("/api/settings", json={"perm_write": "off"})
    run = run_plan(client, provider, "Write", plan(("write_file", {"path": "n.txt", "content": "x"})))
    assert run["steps"][0]["status"] == "blocked" and "Settings" in run["steps"][0]["error"]


def test_status_and_tools(client, agent):
    st = client.get("/api/agents/status").json()
    assert st["model"] == "chat-small:1b" and st["preferred_model"] == "qwen2.5-coder:7b"
    assert st["using_preferred"] is False and "workspace" in st
    names = {t["name"] for t in client.get("/api/agents/tools").json()}
    assert {"read_file", "write_file", "run_python", "create_note", "click", "send_email"} <= names


def test_validation(client, agent):
    assert client.post("/api/agents", json={"instruction": "x"}).status_code == 422
    assert client.post("/api/approvals/999", json={"decision": "approve"}).status_code == 404
    assert client.post("/api/approvals/1", json={"decision": "maybe"}).status_code == 422


def test_unused_look_forces_another_round(client, provider, agent, config):
    (ws(config) / "a.txt").write_text("1")
    # The model lists the folder, makes a folder and says "done" without using the listing.
    run = run_plan(client, provider, "Put my text files in a folder",
                   plan(("list_folder", {"path": "."}), ("create_folder", {"path": "Texts"})),
                   plan(("move", {"source": "a.txt", "destination": "Texts/a.txt"})))
    assert run["rounds"] == 2 and (ws(config) / "Texts" / "a.txt").exists()
    assert planner.needs_another_round([{"tool": "list_folder", "args": {}}, {"tool": "compose",
                                        "args": {"material": "{{step 1}}"}}], 1) is False


def test_listing_is_never_used_as_a_path(client, provider, agent, config):
    (ws(config) / "a.txt").write_text("1")
    run = run_plan(client, provider, "Organise",
                   plan(("list_folder", {"path": "."}), ("create_folder", {"path": "{{step 1}}/Text"})),
                   plan(("create_folder", {"path": "Text"})))
    assert run["steps"][1]["status"] == "skipped" and "path" in run["steps"][1]["error"]
    # The failure led to another round, which fixed it.
    assert run["rounds"] == 2 and run["steps"][2]["status"] == "done" and (ws(config) / "Text").is_dir()
    assert [p.name for p in ws(config).iterdir() if p.is_dir() and not p.name.startswith(".")] == ["Text"]


@pytestmark_sandbox
def test_routine_command_cannot_write(ctx, config):
    t = tools.TOOLS["run_command"]
    (ws(config) / "keep.txt").write_text("original")
    a = t.prepare({"command": "python3 -c pass"})
    assert tools.assess(t, a, ctx).risk == "blocked"
    (ws(config) / "w.py").write_text("open('keep.txt', 'w').write('changed')")
    a = t.prepare({"command": "python3 w.py"})
    assert tools.assess(t, a, ctx).risk == "routine"
    ctx.step = 1
    out = t.run(a, ctx)
    assert out["exit_code"] != 0 and (ws(config) / "keep.txt").read_text() == "original"
