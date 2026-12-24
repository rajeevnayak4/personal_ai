"""Phase 6: Developer Centre (reading projects, assistant, proposed edits, sandboxed runs)."""

import pytest

from personal_ai.automation import codebase, sandbox
from personal_ai.permissions import policy as pol
from tests.conftest import read_events


@pytest.fixture()
def project(client, tmp_path, monkeypatch):
    monkeypatch.setattr(pol, "HOME", tmp_path)
    root = tmp_path / "code" / "shop"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "node_modules" / "junk").mkdir(parents=True)
    (root / "src" / "cart.py").write_text("def total(items):\n    return sum(i.price for i in items)\n")
    (root / "src" / "app.py").write_text("from cart import total\n\nprint(total([]))\n")
    (root / "tests" / "test_cart.py").write_text("def test_total():\n    assert True\n")
    (root / "requirements.txt").write_text("flask==3.0\nrequests\n")
    (root / "README.md").write_text("# Shop\nA small shop.\n")
    (root / ".env").write_text("SECRET=1\n")
    r = client.post("/api/workspace/roots", json={"path": str(root), "access": "read"})
    assert r.status_code == 201, r.text
    return root, r.json()["id"]


def test_analysis_and_tree(client, project):
    root, _ = project
    a = client.get("/api/developer/analysis", params={"path": str(root)}).json()
    assert next(iter(a["languages"])) == "Python"
    assert "flask" in str(a["dependencies"]).lower() and "Flask" in str(a["frameworks"])
    assert a["test_files"] == 1
    tree = client.get("/api/developer/tree", params={"path": str(root)}).json()
    names = [e["name"] for e in tree["entries"]]
    assert "src" in names and "node_modules" not in names and ".env" not in names
    f = client.get("/api/developer/file", params={"path": str(root / "src" / "cart.py")}).json()
    assert f["language"] == "Python" and "def total" in f["content"] and f["writable"] is False


def test_unapproved_and_secret_paths_refused(client, project, tmp_path):
    root, _ = project
    (tmp_path / "other").mkdir()
    assert client.get("/api/developer/tree", params={"path": str(tmp_path / "other")}).status_code == 403
    assert client.get("/api/developer/file", params={"path": str(root / ".env")}).status_code == 403


def test_relevant_files_finds_the_code(project):
    root, _ = project
    files = codebase.relevant_files(root, "why is the cart total wrong", 2)
    assert files and files[0].name == "cart.py"


def test_ask_streams_with_project_context(client, provider, project):
    root, _ = project
    provider.reply = "The total sums prices."
    r = client.post("/api/developer/ask", json={"project": str(root), "question": "How is the cart total worked out?",
                                                "mode": "explain"})
    ev = read_events(r)
    assert ev[0]["type"] == "context" and "src/cart.py" in ev[0]["files"]
    assert "".join(e.get("content", "") for e in ev if e["type"] == "token") == "The total sums prices."
    assert ev[-1]["type"] == "done"
    system, user = provider.calls[-1][1][0].content, provider.calls[-1][1][-1].content
    assert "Python" in system and "def total" in user and "   1 def total" in user


def test_propose_needs_readwrite_to_apply(client, provider, project):
    root, rid = project
    provider.reply = "def total(items):\n    return sum(i.price * i.qty for i in items)\n"
    r = client.post("/api/developer/propose", json={"project": str(root), "file": str(root / "src" / "cart.py"),
                                                    "instruction": "Multiply by quantity"})
    done = read_events(r)[-1]
    assert done["type"] == "done", done
    prop = done["proposal"]
    assert "+    return sum(i.price * i.qty" in prop["diff"] and prop["added"] == 1 and prop["removed"] == 1
    # Read-only folder: refused, file unchanged.
    assert client.post("/api/developer/apply", json={"proposal_id": prop["id"]}).status_code == 403
    client.patch(f"/api/workspace/roots/{rid}", json={"access": "readwrite"})
    r = client.post("/api/developer/apply", json={"proposal_id": prop["id"]})
    assert r.status_code == 200 and r.json()["applied"]
    assert "i.qty" in (root / "src" / "cart.py").read_text()
    from pathlib import Path
    assert "i.price for i" in Path(r.json()["backup"]).read_text()
    # Used up.
    assert client.post("/api/developer/apply", json={"proposal_id": prop["id"]}).status_code == 404


def test_apply_refuses_if_file_changed(client, provider, project):
    root, rid = project
    client.patch(f"/api/workspace/roots/{rid}", json={"access": "readwrite"})
    provider.reply = "print('new')\n"
    prop = read_events(client.post("/api/developer/propose", json={
        "project": str(root), "file": str(root / "src" / "app.py"), "instruction": "Simplify"}))[-1]["proposal"]
    (root / "src" / "app.py").write_text("edited by me\n")
    assert client.post("/api/developer/apply", json={"proposal_id": prop["id"]}).status_code == 409
    assert (root / "src" / "app.py").read_text() == "edited by me\n"


def test_propose_no_change(client, provider, project):
    root, _ = project
    provider.reply = (root / "src" / "cart.py").read_text()
    ev = read_events(client.post("/api/developer/propose", json={
        "project": str(root), "file": str(root / "src" / "cart.py"), "instruction": "Nothing"}))
    assert ev[-1]["type"] == "error"


@pytest.mark.skipif(not sandbox.available(), reason="sandbox-exec not available")
def test_run_code_in_sandbox(client, project):
    root, _ = project
    r = client.post("/api/developer/run", json={"language": "python", "code": "print(sum(range(5)))",
                                                "project": str(root)}).json()
    assert r["exit_code"] == 0 and r["stdout"].strip() == "10"
    r = client.post("/api/developer/run", json={"language": "python",
                                                "code": f"open({str(root / 'src' / 'x.py')!r}, 'w').write('x')"}).json()
    assert r["exit_code"] != 0 and not (root / "src" / "x.py").exists()
    r = client.post("/api/developer/run", json={"language": "python", "code": "while True: pass"}).json()
    assert r["timed_out"]
