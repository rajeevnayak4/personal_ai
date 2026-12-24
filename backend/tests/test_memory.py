import pytest

from personal_ai.memory import safety
from personal_ai.memory.extraction import filter_candidates
from personal_ai.memory.service import key_details, same_details
from tests.conftest import read_events


def add(client, content, category="personal", **kw):
    return client.post("/api/memories", json={"content": content, "category": category, **kw})


def worker(client):
    return client.app.state.memory_worker


# ---------- manual memories ----------

def test_manual_memory_is_confirmed_and_embedded(client, provider):
    r = add(client, "I am studying Computer Science at the University of Auckland.", topic="education")
    assert r.status_code == 201
    m = r.json()
    assert m["status"] == "confirmed" and m["confidence"] == 1.0 and m["source"] == "user"
    stats = client.get("/api/memories/stats").json()
    assert stats["by_category"]["personal"] == 1
    assert stats["index"]["indexed"] == 1 and stats["index"]["model_installed"] is True


def test_duplicate_rejected(client):
    add(client, "The user enjoys hiking on weekends.")
    r = add(client, "the user enjoys hiking on weekends")
    assert r.status_code == 409
    r = add(client, "The user enjoys hiking on the weekends.")  # near-identical by meaning
    assert r.status_code == 409


def test_changed_date_is_not_a_duplicate(client):
    add(client, "The thesis draft is due on 14 March 2027.", category="conversational")
    r = add(client, "The thesis draft is due on 2 April 2027.", category="conversational")
    assert r.status_code == 201


def test_validation(client):
    assert add(client, "x").status_code == 422
    assert add(client, "A real memory", category="bogus").status_code == 422
    assert add(client, "A real memory", event_date="March 3").status_code == 422


def test_edit_reembeds_and_confirms(client, provider):
    m = add(client, "The user likes tea.").json()
    before = len(provider.embed_calls)
    r = client.patch(f"/api/memories/{m['id']}", json={"content": "The user likes green tea."})
    assert r.json()["content"] == "The user likes green tea."
    assert len(provider.embed_calls) > before
    assert client.patch(f"/api/memories/{m['id']}", json={"topic": "nonsense"}).status_code == 422


def test_outdated_and_restore(client):
    m = add(client, "The user lives in Wellington.").json()
    assert client.post(f"/api/memories/{m['id']}/outdated").json()["status"] == "outdated"
    assert client.get("/api/memories").json() == []  # outdated hidden by default
    assert len(client.get("/api/memories?status=outdated").json()) == 1
    assert client.post(f"/api/memories/{m['id']}/restore").json()["status"] == "confirmed"


def test_delete_removes_embedding(client, config):
    m = add(client, "The user plays the violin.").json()
    assert client.delete(f"/api/memories/{m['id']}").status_code == 204
    assert client.get(f"/api/memories/{m['id']}").status_code == 404
    from personal_ai.database import connect
    n = connect(config.db_path).execute("SELECT COUNT(*) FROM embeddings WHERE owner_type='memory'").fetchone()[0]
    assert n == 0


def test_search_semantic_and_keyword(client):
    add(client, "The user studies Computer Science at the University of Auckland.", topic="education")
    add(client, "The user enjoys hiking on weekends.", topic="interest")
    hits = client.get("/api/memories", params={"q": "computer science university"}).json()
    assert hits[0]["content"].startswith("The user studies Computer Science")
    assert hits[0]["match"] in ("meaning", "meaning + keywords")


def test_related_memories_linked(client):
    a = add(client, "The user studies computer science and machine learning.").json()
    b = add(client, "The user studies computer science and machine learning research.").json()
    detail = client.get(f"/api/memories/{b['id']}").json()
    assert any(r["id"] == a["id"] and r["relation"] == "related" for r in detail["related"])


def test_export_import_roundtrip(client, config, provider):
    add(client, "The user enjoys hiking on weekends.")
    m = add(client, "The user lives in Wellington.").json()
    client.post(f"/api/memories/{m['id']}/outdated")
    data = client.get("/api/memories/export").json()
    assert data["format"] == "personal-ai-memories" and len(data["memories"]) == 2

    # Importing into the same store finds the duplicate; outdated history is kept.
    res = client.post("/api/memories/import", json=data).json()
    assert res["duplicates"] == 1 and res["skipped"] == 0
    assert client.post("/api/memories/import", json={"format": "other"}).status_code == 422


# ---------- learning from chat ----------

def chat(client, text):
    cid = client.post("/api/conversations", json={}).json()["id"]
    events = read_events(client.post(f"/api/conversations/{cid}/messages", json={"content": text}))
    worker(client).drain()
    return cid, events


def test_learns_unconfirmed_memories_from_chat(client, provider):
    provider.extraction = [
        {"content": "The user is in their final year of a BSc in Computer Science.", "category": "personal",
         "topic": "education", "confidence": 0.95, "sensitive": False},
        {"content": "The user is a PhD student.", "category": "personal", "topic": "education",
         "confidence": 0.9, "sensitive": False},  # invented: not grounded
        {"content": "The user's bank password is hunter2.", "category": "personal", "topic": "identity",
         "confidence": 0.9, "sensitive": True},  # credential
        {"content": "The user has a thesis draft due on 14 March 2027.", "category": "personal",
         "topic": "task", "confidence": 0.9, "sensitive": False, "event_date": "2027-03-14"},
    ]
    cid, _ = chat(client, "I'm in my final year of a BSc in Computer Science. My bank password is hunter2 "
                          "and my thesis draft is due on 14 March 2027.")
    mems = client.get("/api/memories").json()
    contents = {m["content"]: m for m in mems}
    assert set(contents) == {"The user is in their final year of a BSc in Computer Science.",
                             "The user has a thesis draft due on 14 March 2027."}
    for m in mems:
        assert m["status"] == "unconfirmed"          # never silently confirmed
        assert m["confidence"] <= 0.9
        assert m["source"] == f"conversation:{cid}" and m["source_conversation_id"] == cid
    deadline = contents["The user has a thesis draft due on 14 March 2027."]
    assert deadline["category"] == "conversational" and deadline["event_date"] == "2027-03-14"
    assert "learned" in [a["action"] for a in client.get("/api/activity?category=memory").json()]


def test_questions_are_not_scanned(client, provider):
    provider.extraction = [{"content": "The user likes binary search.", "category": "personal",
                            "topic": "interest", "confidence": 0.9, "sensitive": False}]
    chat(client, "How does binary search work?")
    assert client.get("/api/memories").json() == []
    assert not any(c[2].format for c in provider.calls)


def test_auto_learning_can_be_disabled(client, provider):
    client.patch("/api/settings", json={"memory_auto_extract": False})
    provider.extraction = [{"content": "The user enjoys hiking.", "category": "personal", "topic": "interest",
                            "confidence": 0.9, "sensitive": False}]
    chat(client, "I enjoy hiking.")
    assert client.get("/api/memories").json() == []


def test_sensitive_flagged_by_rule(client, provider):
    provider.extraction = [{"content": "The user has diabetes.", "category": "personal", "topic": "other",
                            "confidence": 0.9, "sensitive": False}]
    chat(client, "I have diabetes.")
    assert client.get("/api/memories").json()[0]["is_sensitive"] is True


def test_duplicate_learning_skipped(client, provider):
    add(client, "The user enjoys hiking on weekends.")
    provider.extraction = [{"content": "The user enjoys hiking on weekends.", "category": "personal",
                            "topic": "interest", "confidence": 0.9, "sensitive": False}]
    chat(client, "I enjoy hiking on weekends.")
    assert len(client.get("/api/memories").json()) == 1


def test_update_becomes_proposal_until_confirmed(client, provider):
    old = add(client, "The user works as a junior developer at Xero.", topic="work").json()
    provider.extraction = [{"content": "The user works as a senior developer at Xero.", "category": "personal",
                            "topic": "work", "confidence": 0.9, "sensitive": False}]
    provider.relation = "update"
    chat(client, "I now work as a senior developer at Xero.")
    proposal = next(m for m in client.get("/api/memories?status=unconfirmed").json())
    assert proposal["supersedes_id"] == old["id"]
    # The old memory stays current until the user confirms.
    assert client.get(f"/api/memories/{old['id']}").json()["status"] == "confirmed"
    client.post(f"/api/memories/{proposal['id']}/confirm")
    old_now = client.get(f"/api/memories/{old['id']}").json()
    assert old_now["status"] == "outdated"
    assert old_now["replaced_by"][0]["id"] == proposal["id"]
    assert client.get(f"/api/memories/{proposal['id']}").json()["history"][0]["id"] == old["id"]


def test_reconcile_same_is_skipped(client, provider):
    add(client, "The user works as a junior developer at Xero.", topic="work")
    provider.extraction = [{"content": "The user works at Xero as a junior developer.", "category": "personal",
                            "topic": "work", "confidence": 0.9, "sensitive": False}]
    provider.relation = "same"
    chat(client, "I work at Xero as a junior developer.")
    assert len(client.get("/api/memories").json()) == 1


# ---------- using memories in answers ----------

def test_relevant_memories_reach_the_prompt(client, provider):
    add(client, "The user studies Computer Science at the University of Auckland.", topic="education")
    add(client, "The user prefers short answers.", topic="preference")
    add(client, "The user enjoys hiking.", topic="interest")
    _, events = chat(client, "Computer Science at the University of Auckland: which courses?")
    system = provider.calls[0][1][0].content
    assert "University of Auckland" in system
    assert "prefers short answers" in system      # preferences always apply
    assert "hiking" not in system                 # irrelevant memory left out
    done = next(e for e in events if e["type"] == "done")
    used = {m["content"] for m in done["message"]["metadata"]["memories_used"]}
    assert "The user studies Computer Science at the University of Auckland." in used
    m = client.get("/api/memories", params={"q": "Auckland"}).json()[0]
    assert m["use_count"] == 1 and m["last_used_at"]


def test_unconfirmed_marked_and_sensitive_withheld(client, provider):
    from personal_ai.database import connect
    memory = client.app.state.memory
    conn = connect(client.app.state.config.db_path)
    memory.add(conn, content="The user studies computer science at Auckland.", category="personal",
               source="conversation:1", status="unconfirmed")
    memory.add(conn, content="The user has a condition affecting computer science studies at Auckland.",
               category="personal", source="conversation:1", status="unconfirmed", is_sensitive=True)
    chat(client, "computer science studies at Auckland")
    system = provider.calls[0][1][0].content
    assert "studies computer science at Auckland. (unconfirmed" in system
    assert "condition" not in system  # relevant, but sensitive and unconfirmed


def test_memory_use_can_be_disabled(client, provider):
    add(client, "The user studies Computer Science at the University of Auckland.")
    client.patch("/api/settings", json={"memory_enabled": False})
    chat(client, "What computer science courses at Auckland?")
    assert "Auckland." not in provider.calls[0][1][0].content


def test_outdated_never_used(client, provider):
    m = add(client, "The user studies Computer Science at the University of Auckland.").json()
    client.post(f"/api/memories/{m['id']}/outdated")
    chat(client, "Which computer science courses at Auckland university?")
    assert "University of Auckland" not in provider.calls[0][1][0].content


def test_works_without_embedding_model(client, provider):
    del provider.models["nomic-embed-text"]
    client.app.state.memory.forget_model_check()
    r = add(client, "The user studies Computer Science at the University of Auckland.")
    assert r.status_code == 201
    assert client.get("/api/memories/stats").json()["index"]["model_installed"] is False
    chat(client, "Tell me about Auckland computer science.")
    assert "University of Auckland" in provider.calls[0][1][0].content  # keyword fallback


def test_reindex_after_model_installed(client, provider):
    del provider.models["nomic-embed-text"]
    client.app.state.memory.forget_model_check()
    add(client, "The user enjoys hiking.")
    assert client.get("/api/memories/stats").json()["index"]["indexed"] == 0
    provider.models["nomic-embed-text"] = ["embedding"]
    client.post("/api/memories/reindex")
    worker(client).drain()
    assert client.get("/api/memories/stats").json()["index"]["indexed"] == 1


def test_learn_from_existing_conversation(client, provider):
    client.patch("/api/settings", json={"memory_auto_extract": False})
    cid, _ = chat(client, "I enjoy hiking.")
    client.patch("/api/settings", json={"memory_auto_extract": True})
    provider.extraction = [{"content": "The user enjoys hiking.", "category": "personal", "topic": "interest",
                            "confidence": 0.9, "sensitive": False}]
    assert client.post(f"/api/memories/learn/{cid}").json() == {"queued": 1}
    worker(client).drain()
    assert len(client.get("/api/memories").json()) == 1
    assert client.post("/api/memories/learn/9999").status_code == 404


def test_memories_survive_conversation_deletion(client, provider):
    provider.extraction = [{"content": "The user enjoys hiking.", "category": "personal", "topic": "interest",
                            "confidence": 0.9, "sensitive": False}]
    cid, _ = chat(client, "I enjoy hiking.")
    client.delete(f"/api/conversations/{cid}")
    m = client.get("/api/memories").json()[0]
    assert m["source_conversation_id"] is None and m["source"] == f"conversation:{cid}"


# ---------- unit rules ----------

@pytest.mark.parametrize("text", [
    "My password is hunter2", "PIN 4821", "card 4111 1111 1111 1111", "my API key is sk-123",
    "the recovery phrase is apple banana",
])
def test_secrets_detected(text):
    assert safety.contains_secret(text)


def test_grounding_filters_inventions():
    src = "Remind me that my thesis draft is due on 14 March 2027."
    kept, rejected = filter_candidates([
        {"content": "The user is a PhD student.", "topic": "education", "confidence": 0.9},
        {"content": "The user has a thesis draft due on 14 March 2027.", "topic": "task", "confidence": 2},
    ], src)
    assert [c.content for c in kept] == ["The user has a thesis draft due on 14 March 2027."]
    assert kept[0].category == "conversational" and kept[0].confidence == 0.9
    assert rejected[0]["reason"] == "not stated by the user"


def test_key_details():
    assert key_details("Due on 14 March 2027.") == {"14", "march", "2027"}
    assert not same_details("due 14 March 2027", "due 2 April 2027")
    assert same_details("The user works at Xero.", "The user is working at Xero.")
