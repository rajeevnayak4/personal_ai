"""Document writer: only stored facts, placeholders, unverified-detail check, export."""

import io

from personal_ai.knowledge.generation import placeholders, to_docx, unverified_details
from tests.conftest import read_events


def remember(client, content, category="personal", topic="work", sensitive=False):
    r = client.post("/api/memories", json={"content": content, "category": category, "topic": topic,
                                           "is_sensitive": sensitive})
    assert r.status_code == 201, r.text
    return r.json()


def generate(client, **body):
    r = client.post("/api/documents/generate", json={"kind": "resume", **body})
    assert r.status_code == 200, r.text
    return read_events(r)


def test_resume_uses_confirmed_facts_only(client, provider):
    assert client.put("/api/profile", json={"display_name": "Aroha"}).status_code == 200
    remember(client, "The user works as a junior developer at Xero since 2023.")
    remember(client, "The user has a BSc in Computer Science from the University of Waikato.", topic="education")
    remember(client, "The user takes medication for asthma.", topic="health", sensitive=True)
    # An unconfirmed (learned) memory must not be used.
    client.app.state.memory.add(_conn(client), content="The user may be moving to Sydney.", category="personal",
                                source="conversation:1", topic="plan", status="unconfirmed")
    provider.reply = "# Aroha\n\n## Experience\n- Junior developer at Xero (2023–present)\n\nPhone: [Your phone number]"
    events = generate(client, instructions="Software developer role at Google")
    start, done = events[0], events[-1]
    assert start["type"] == "start" and start["facts"] == 2
    prompt = provider.calls[-1][1][1].content
    assert "junior developer at Xero" in prompt and "Waikato" in prompt
    assert "asthma" not in prompt and "Sydney" not in prompt
    assert "Never invent anything about the user" in provider.calls[-1][1][0].content
    doc = done["document"]
    assert doc["title"] == "Resume for Aroha" and doc["kind"] == "resume"
    assert doc["placeholders"] == ["[Your phone number]"]
    assert doc["unverified"] == []  # "Google" is in the instructions; every name/number is supported
    assert doc["unsupported"] == []
    assert len(doc["sources"]["memories"]) == 2
    assert provider.calls[-1][2].context_length >= 8192


def test_sensitive_facts_only_when_asked(client, provider):
    remember(client, "The user takes medication for asthma.", topic="health", sensitive=True)
    generate(client, kind="email", include_sensitive=True, instructions="Email my doctor")
    assert "asthma" in provider.calls[-1][1][1].content


def test_invented_details_are_flagged(client, provider):
    remember(client, "The user works as a junior developer at Xero since 2023.")
    provider.reply = "Senior engineer at Microsoft from 2019, leading 12 people at Xero since 2023."
    doc = generate(client)[-1]["document"]
    assert "Microsoft" in doc["unverified"] and "2019" in doc["unverified"] and "12" in doc["unverified"]
    assert "Xero" not in doc["unverified"] and "2023" not in doc["unverified"]


def test_selected_documents_are_used(client, provider):
    r = client.post("/api/knowledge/documents", params={"name": "project.txt"},
                    content=b"The Kauri project reduced invoice processing time from 9 days to 2 days.")
    client.app.state.memory_worker.drain()
    provider.reply = "Report: processing went from 9 days to 2 days [1]."
    doc = generate(client, kind="report", document_ids=[r.json()["id"]], instructions="invoice processing time")[-1]
    assert "Kauri project" in provider.calls[-1][1][1].content
    assert doc["document"]["sources"]["passages"][0]["title"] == "project"
    assert doc["document"]["unverified"] == []
    events = client.post("/api/documents/generate", json={"kind": "report", "document_ids": [999]})
    assert read_events(events)[-1]["type"] == "error"


def test_edit_rechecks_and_list_and_delete(client, provider):
    remember(client, "The user works as a junior developer at Xero since 2023.")
    doc = generate(client)[-1]["document"]
    r = client.patch(f"/api/documents/{doc['id']}", json={"content": "Worked at Contoso. [Start date]"})
    assert r.json()["unverified"] == ["Contoso"] and r.json()["placeholders"] == ["[Start date]"]
    assert [d["id"] for d in client.get("/api/documents").json()] == [doc["id"]]
    assert client.patch(f"/api/documents/{doc['id']}", json={"title": ""}).status_code == 422
    assert client.delete(f"/api/documents/{doc['id']}").status_code == 204
    assert client.get(f"/api/documents/{doc['id']}").status_code == 404


def test_model_preamble_and_fence_are_removed(client, provider):
    provider.reply = "Here is your resume:\n```markdown\n# Resume\n- [Your name]\n```"
    doc = generate(client)[-1]["document"]
    assert doc["content"] == "# Resume\n- [Your name]"


def test_word_and_markdown_export(client, provider):
    provider.reply = "# Title\n\nSome **bold** text.\n\n- one\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |"
    doc = generate(client, kind="other", title="Notes")[-1]["document"]
    r = client.get(f"/api/documents/{doc['id']}/export", params={"format": "docx"})
    assert r.status_code == 200 and "Notes.docx" in r.headers["content-disposition"]
    import docx
    d = docx.Document(io.BytesIO(r.content))
    texts = [p.text for p in d.paragraphs]
    assert "Title" in texts and "Some bold text." in texts and "one" in texts
    assert any(run.bold for p in d.paragraphs for run in p.runs if run.text == "bold")
    assert d.tables[0].cell(1, 1).text == "2"
    md = client.get(f"/api/documents/{doc['id']}/export", params={"format": "markdown"})
    assert md.text.startswith("# Title")


def test_checker_units():
    src = "The user studied at the University of Waikato in 2020 and works at Xero."
    assert unverified_details("Studied at Waikato (2020). Works at Xero.", src) == []
    assert unverified_details("Graduated with First Class Honours in 2021.", src) == ["First Class Honours", "2021"]
    assert unverified_details("[Your phone number] and [Company]", src) == []
    assert placeholders("Call [Your phone], see [1].") == ["[Your phone]"]
    assert to_docx("t", "# Hi\n\nText")[:2] == b"PK"
    # Mid-sentence names count even if they are dictionary words; greetings don't.
    assert unverified_details("Dear Hiring Manager,\nUsed React and Redux daily.", src + " React") == ["Redux"]


def test_invented_statements_are_listed():
    from personal_ai.knowledge.generation import unsupported_statements
    src = "The user works as a junior developer at Xero and knows TypeScript and React."
    text = ("# Resume\n- Junior developer at Xero building TypeScript and React features\n"
            "- Collaborated with cross-functional teams to deliver high-quality solutions\n"
            "Dear Hiring Manager, thank you for reading my application today.")
    assert unsupported_statements(text, src) == [
        "Collaborated with cross-functional teams to deliver high-quality solutions"]


def _conn(client):
    from personal_ai.database import connect
    return connect(client.app.state.config.db_path)
