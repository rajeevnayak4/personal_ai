def test_profile_absent_until_set(client):
    assert client.get("/api/profile").json() == {"profile": None}


def test_profile_create_and_update(client):
    r = client.put("/api/profile", json={"display_name": "  Ada   Lovelace "})
    assert r.status_code == 200
    assert r.json()["profile"]["display_name"] == "Ada Lovelace"
    client.put("/api/profile", json={"display_name": "Ada"})
    assert client.get("/api/profile").json()["profile"]["display_name"] == "Ada"
    actions = [a["action"] for a in client.get("/api/activity?category=profile").json()]
    assert actions == ["updated", "created"]


def test_profile_validation(client):
    assert client.put("/api/profile", json={"display_name": "   "}).status_code == 422
    assert client.put("/api/profile", json={"display_name": "x" * 81}).status_code == 422
    assert client.put("/api/profile", json={"display_name": "A", "extra": 1}).status_code == 422


def test_settings_defaults(client):
    s = client.get("/api/settings").json()
    assert s["theme"] == "system" and s["accent_color"] == "#4f6bed"
    assert s["internet_research_enabled"] is False
    assert s["chat_model"] is None and s["temperature"] == 0.7 and s["context_length"] == 4096


def test_settings_patch_persists(client):
    r = client.patch("/api/settings", json={"theme": "dark", "accent_color": "#10b981"})
    assert r.status_code == 200
    s = client.get("/api/settings").json()
    assert s["theme"] == "dark" and s["accent_color"] == "#10b981"
    assert s["internet_research_enabled"] is False


def test_settings_validation(client):
    assert client.patch("/api/settings", json={"theme": "neon"}).status_code == 422
    assert client.patch("/api/settings", json={"accent_color": "red"}).status_code == 422
    assert client.patch("/api/settings", json={"unknown": True}).status_code == 422


def test_settings_survive_restart(config):
    from fastapi.testclient import TestClient

    from personal_ai.app import create_app
    from tests.conftest import TOKEN

    h = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(create_app(config)) as c:
        c.patch("/api/settings", json={"theme": "light"}, headers=h)
    with TestClient(create_app(config)) as c:
        assert c.get("/api/settings", headers=h).json()["theme"] == "light"


def test_dashboard_shape(client):
    client.put("/api/profile", json={"display_name": "Sam"})
    d = client.get("/api/dashboard").json()
    assert d["profile"]["display_name"] == "Sam"
    for key in ("recent_conversations", "pending_tasks", "upcoming_reminders",
                "recent_documents", "recent_agent_activity", "recent_activity"):
        assert isinstance(d[key], list)
    assert d["pending_tasks"] == []


def test_dashboard_reads_real_rows(client, config):
    from personal_ai.database import connect

    conn = connect(config.db_path)
    conn.execute("INSERT INTO tasks (title, status) VALUES ('Write report', 'todo')")
    conn.execute("INSERT INTO tasks (title, status) VALUES ('Old', 'done')")
    conn.commit()
    titles = [t["title"] for t in client.get("/api/dashboard").json()["pending_tasks"]]
    assert titles == ["Write report"]


def test_system_status(client):
    s = client.get("/api/system/status").json()
    assert s["memory"]["total_bytes"] > 0
    assert s["cpu"]["logical_cores"] >= 1
    assert isinstance(s["ollama"]["reachable"], bool)
