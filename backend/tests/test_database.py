from personal_ai.database import apply_migrations, connect, current_version
from personal_ai.database.maintenance import REPORTED_TABLES


def test_migrations_create_all_tables(client, config):
    conn = connect(config.db_path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(REPORTED_TABLES) <= tables
    assert current_version(conn) >= 1


def test_migrations_are_idempotent(client, config):
    conn = connect(config.db_path)
    assert apply_migrations(conn) == []


def test_foreign_keys_enforced(client, config):
    conn = connect(config.db_path)
    import sqlite3

    import pytest
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO messages (conversation_id, role, content) VALUES (999, 'user', 'x')")


def test_memory_category_constraint(client, config):
    import sqlite3

    import pytest
    conn = connect(config.db_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO memories (category, content, source) VALUES ('bogus', 'x', 'user')")
    # Memories default to unconfirmed, never silently confirmed.
    conn.execute("INSERT INTO memories (category, content, source) VALUES ('personal', 'x', 'user')")
    assert conn.execute("SELECT status FROM memories").fetchone()[0] == "unconfirmed"


def test_health_endpoint(client):
    body = client.get("/api/database/health").json()
    assert body["ok"] is True
    assert body["integrity"] == "ok"
    assert body["row_counts"]["users"] == 0


def test_backup_roundtrip(client, config):
    assert client.get("/api/database/backups").json() == []
    r = client.post("/api/database/backups")
    assert r.status_code == 201
    backup = r.json()
    listed = client.get("/api/database/backups").json()
    assert [b["filename"] for b in listed] == [backup["filename"]]
    # The backup is a usable database with the same schema.
    conn = connect(config.backups_dir / backup["filename"])
    assert current_version(conn) >= 1
    actions = [a["action"] for a in client.get("/api/activity").json()]
    assert "backup_created" in actions
