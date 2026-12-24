"""Knowledge Base against the real local models (skipped when Ollama isn't running)."""

import pytest

from personal_ai.ai_engine import OllamaProvider, ProviderError
from tests.conftest import read_events
from tests.docs import make_pdf

provider = OllamaProvider()


def _available() -> bool:
    try:
        names = {m.name for m in provider.list_models()}
    except ProviderError:
        return False
    return {"nomic-embed-text:latest", "llama3.2:3b"} <= names


pytestmark = pytest.mark.skipif(not _available(), reason="needs Ollama with llama3.2:3b and nomic-embed-text")

LEASE = ("Residential tenancy agreement. The tenant must give at least 21 days' written notice before ending the "
         "tenancy. The bond of four weeks' rent will be lodged with Tenancy Services. Pets are allowed only with "
         "the landlord's written consent. Rent is paid fortnightly in advance.")
PHOTO = ("Photosynthesis converts light energy into chemical energy. Chlorophyll in the chloroplasts absorbs "
         "mostly blue and red light. The light reactions happen in the thylakoid membranes, releasing oxygen.")


@pytest.fixture()
def live(tmp_path):
    from fastapi.testclient import TestClient

    from personal_ai.app import create_app
    from personal_ai.config import Config
    app = create_app(Config(data_dir=tmp_path / "d", host="127.0.0.1", port=0, api_token="t", workspace_dir=tmp_path / "w"),
                     provider=provider, manage_runtime=False)
    app.state.memory_worker.idle_seconds = 0
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer t"
        assert c.patch("/api/settings", json={"chat_model": "llama3.2:3b"}).status_code == 200
        yield c


def test_real_import_categorise_and_cited_answer(live):
    r = live.post("/api/knowledge/documents", params={"name": "Tenancy agreement.pdf"},
                  content=make_pdf([PHOTO, LEASE]))
    assert r.status_code == 201
    live.app.state.memory_worker.drain(timeout=180)
    doc = live.get(f"/api/knowledge/documents/{r.json()['id']}").json()
    assert doc["status"] == "indexed" and doc["embedded_chunks"] == doc["chunk_count"] == 2
    assert doc["category"] in ("legal", "personal", "finance", "other") and doc["summary"]
    cid = live.post("/api/conversations", json={}).json()["id"]
    events = read_events(live.post(f"/api/conversations/{cid}/messages",
                                   json={"content": "How many days' notice do I have to give to end my tenancy?"}))
    done = next(e for e in events if e["type"] == "done")["message"]
    assert done["metadata"]["sources"][0]["location"] == "page 2"
    assert "21" in done["content"] and "[1]" in done["content"]
    # An unrelated question brings in no passages.
    events = read_events(live.post(f"/api/conversations/{cid}/messages", json={"content": "Tell me a joke about cats"}))
    assert "sources" not in next(e for e in events if e["type"] == "done")["message"]["metadata"]


def test_real_resume_keeps_to_facts(live):
    live.put("/api/profile", json={"display_name": "Robin Tane"})
    for fact, topic in [("The user works as a junior developer at Xero since 2023.", "work"),
                        ("The user has a BSc in Computer Science from the University of Waikato.", "education"),
                        ("The user knows TypeScript, React and Python.", "skill")]:
        live.post("/api/memories", json={"content": fact, "category": "personal", "topic": topic})
    r = live.post("/api/documents/generate", json={"kind": "resume", "instructions": "Frontend developer role"})
    done = read_events(r)[-1]
    assert done["type"] == "done", done
    doc = done["document"]
    assert "Xero" in doc["content"] and "Waikato" in doc["content"]
    assert doc["placeholders"], "missing contact details should be placeholders"
    print("\nUNVERIFIED:", doc["unverified"], "\n", doc["content"][:1500])
