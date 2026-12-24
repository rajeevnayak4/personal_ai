import time

import pytest

from personal_ai.ai_engine import OllamaProvider, is_cloud_model
from personal_ai.ai_engine.catalog import CATALOG, fit_for, recommendations


def test_list_models_with_capabilities(client):
    body = client.get("/api/models").json()
    names = {m["name"]: m for m in body["installed"]}
    assert names["seeing:4b"]["capabilities"] == ["completion", "vision"]
    assert body["runtime"]["reachable"] is True


def test_list_models_when_runtime_down(client, provider):
    provider.reachable = False
    body = client.get("/api/models").json()
    assert body["runtime"]["reachable"] is False and body["installed"] == []


def test_catalog_recommendations(client):
    body = client.get("/api/models/catalog").json()
    assert body["total_ram_bytes"] > 0
    assert {m["name"] for m in body["models"]} == {m.name for m in CATALOG}


def test_fit_thresholds_for_16gb():
    recs = {r["name"]: r for r in recommendations(16 * 10**9, {"llama3.2:3b"})}
    assert recs["llama3.2:3b"]["fit"] == "good" and recs["llama3.2:3b"]["installed"]
    assert recs["qwen3:8b"]["fit"] == "heavy"
    assert fit_for(12, 16) == "too_large"


def test_pull_runs_in_background(client, provider):
    r = client.post("/api/models/pulls", json={"name": "new-model:2b"})
    assert r.status_code == 202
    for _ in range(50):
        jobs = client.get("/api/models/pulls").json()
        if jobs and jobs[0]["state"] != "running":
            break
        time.sleep(0.05)
    assert jobs[0]["state"] == "done" and jobs[0]["completed"] == 100
    assert "new-model:2b" in provider.models
    actions = [a["action"] for a in client.get("/api/activity?category=ai").json()]
    assert "model_downloaded" in actions


@pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "qwen3-coder:480b-cloud", "deepseek:cloud"])
def test_cloud_models_refused(client, name):
    assert is_cloud_model(name)
    assert client.post("/api/models/pulls", json={"name": name}).status_code == 422


def test_pull_name_validation(client):
    assert client.post("/api/models/pulls", json={"name": "bad name; rm -rf"}).status_code == 422


def test_delete_model_clears_default(client, provider):
    client.patch("/api/settings", json={"chat_model": "seeing:4b"})
    assert client.delete("/api/models/seeing:4b").status_code == 200
    assert provider.deleted == ["seeing:4b"]
    assert client.get("/api/settings").json()["chat_model"] is None
    assert client.delete("/api/models/seeing:4b").status_code == 404


def test_unload_model(client, provider):
    provider.running = ["chat-small:1b"]
    assert client.post("/api/models/unload/chat-small:1b").status_code == 200
    assert provider.unloaded == ["chat-small:1b"]


def test_generation_settings_validation(client):
    assert client.patch("/api/settings", json={"temperature": 3}).status_code == 422
    assert client.patch("/api/settings", json={"context_length": 100}).status_code == 422
    assert client.patch("/api/settings", json={"custom_instructions": "x" * 2001}).status_code == 422
    ok = client.patch("/api/settings", json={"temperature": 0.2, "context_length": 8192,
                                             "custom_instructions": "Be brief."})
    assert ok.status_code == 200 and ok.json()["context_length"] == 8192
    # A nullable setting can be cleared.
    client.patch("/api/settings", json={"chat_model": "x"})
    assert client.patch("/api/settings", json={"chat_model": None}).json()["chat_model"] is None
    # A non-nullable one cannot.
    assert client.patch("/api/settings", json={"theme": None}).status_code == 422


def test_ollama_provider_requires_loopback():
    with pytest.raises(ValueError):
        OllamaProvider("http://192.168.1.5:11434")
