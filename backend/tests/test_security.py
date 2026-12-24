import pytest

from personal_ai.config import load_config


def test_health_is_public(anon_client):
    r = anon_client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/api/settings", "/api/profile", "/api/dashboard", "/api/database/health"])
def test_requires_token(anon_client, path):
    assert anon_client.get(path).status_code == 401


def test_rejects_wrong_token(anon_client):
    r = anon_client.get("/api/settings", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_rejects_foreign_host_header(client):
    # DNS-rebinding style request: right port, wrong hostname.
    r = client.get("/api/health", headers={"Host": "evil.example.com"})
    assert r.status_code == 400


def test_refuses_non_loopback_bind(monkeypatch):
    monkeypatch.setenv("PAI_HOST", "0.0.0.0")
    with pytest.raises(ValueError):
        load_config()


def test_data_files_are_private(client, config):
    assert oct(config.data_dir.stat().st_mode & 0o777) == "0o700"
    assert oct(config.db_path.stat().st_mode & 0o777) == "0o600"
