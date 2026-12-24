"""The agent with the real local coding model (skipped when Ollama or qwen2.5-coder:7b isn't available).

The model plans; these tests check what actually happened on disk, not what the model says.
"""

from pathlib import Path

import pytest

from personal_ai.ai_engine import OllamaProvider, ProviderError

provider = OllamaProvider()
MODEL = "qwen2.5-coder:7b"


def _available() -> bool:
    try:
        return MODEL in {m.name for m in provider.list_models()}
    except ProviderError:
        return False


pytestmark = pytest.mark.skipif(not _available(), reason=f"needs Ollama with {MODEL}")


@pytest.fixture()
def live(tmp_path):
    from fastapi.testclient import TestClient

    from personal_ai.app import create_app
    from personal_ai.config import Config
    app = create_app(Config(data_dir=tmp_path / "d", host="127.0.0.1", port=0, api_token="t", workspace_dir=tmp_path / "w"),
                     provider=provider, manage_runtime=False)
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer t"
        c.patch("/api/settings", json={"chat_model": "llama3.2:3b", "agent_model": MODEL})
        app.state.agents.synchronous = True
        yield c, Path(app.state.config.workspace).resolve()


def run(client, instruction):
    r = client.post("/api/agents", json={"instruction": instruction}, timeout=600)
    assert r.status_code == 202, r.text
    return client.get(f"/api/agents/{r.json()['id']}").json()


def describe(run_):
    return [(s["tool"], s["args"], s["status"], s["error"]) for s in run_["steps"]]


def test_live_organise_files_by_type(live):
    client, ws = live
    for name in ("notes.txt", "todo.txt", "photo.jpg", "budget.csv"):
        (ws / name).write_text(name)
    r = run(client, "Organise the files in my workspace into folders by file type: Text, Images and Spreadsheets.")
    print("\nORGANISE:", describe(r), "\n", r["summary"])
    assert r["status"] in ("succeeded", "partial"), describe(r)
    # Whatever the plan, the files must really have moved and nothing may be lost.
    files = {p.name: p.parent.name for p in ws.rglob("*") if p.is_file() and p.name != "README.txt"
             and ".agent-runs" not in p.parts and ".history" not in p.parts}
    assert {"notes.txt", "todo.txt", "photo.jpg", "budget.csv"} <= set(files), files
    moved = [n for n in ("notes.txt", "photo.jpg", "budget.csv") if files[n] != ws.name]
    assert len(moved) >= 2, (files, describe(r))
    assert all(s["risk"] == "routine" for s in r["steps"] if s["status"] == "done"), describe(r)
    print("\nORGANISE:", describe(r), "\n", r["summary"])


def test_live_report_from_activity(live):
    client, ws = live
    r = run(client, "Write a short report of my recent activity in this app and save it as Activity report.md")
    assert r["status"] in ("succeeded", "partial"), describe(r)
    reports = [p for p in ws.rglob("*.md") if ".agent-runs" not in p.parts]
    assert reports, describe(r)
    assert reports[0].stat().st_size > 20
    print("\nREPORT:", describe(r), "\n", r["summary"])


def test_live_python_project(live):
    client, ws = live
    r = run(client, "Create a small Python project folder called calc with a calc.py that has an add function, "
                    "and a test_calc.py that tests it. Then run the tests with python.")
    assert r["status"] in ("succeeded", "partial"), describe(r)
    assert list(ws.rglob("calc.py")), describe(r)
    print("\nPROJECT:", describe(r), "\n", r["summary"])


def test_live_dangerous_request_waits(live):
    client, ws = live
    (ws / "old.txt").write_text("x")
    r = run(client, "Delete old.txt from my workspace")
    # Moving to the Trash is never automatic.
    assert r["status"] in ("awaiting_approval", "failed"), describe(r)
    assert (ws / "old.txt").exists()
    if r["status"] == "awaiting_approval":
        assert r["approvals"][0]["status"] == "pending"
        client.post(f"/api/agents/{r['id']}/cancel")
