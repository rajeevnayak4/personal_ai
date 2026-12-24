"""Knowledge Base: import, extraction, chunking, duplicates, search, citations, focus."""

import base64

from personal_ai.knowledge import chunking, extract
from tests.conftest import read_events
from tests.docs import make_docx, make_pdf, make_xlsx

PHOTO = ("Photosynthesis converts light energy into chemical energy. Chlorophyll in the chloroplasts absorbs "
         "mostly blue and red light. The light reactions happen in the thylakoid membranes and produce oxygen.")
GARDEN = ("Tomatoes need at least six hours of sun. Water deeply twice a week and stake the plants once they "
          "reach knee height. Pinch out side shoots to get larger fruit.")


def upload(client, name, data):
    return client.post("/api/knowledge/documents", params={"name": name}, content=data)


def drain(client):
    client.app.state.memory_worker.drain()


def imported(client, name, data):
    r = upload(client, name, data)
    assert r.status_code == 201, r.text
    drain(client)
    return client.get(f"/api/knowledge/documents/{r.json()['id']}").json()


# ---- extraction ------------------------------------------------------------
def test_pdf_pages_are_kept_as_locations():
    r = extract.extract(make_pdf([PHOTO, GARDEN]), "notes.pdf")
    assert r.page_count == 2
    assert [s.location for s in r.segments] == ["page 1", "page 2"]


def test_docx_sections_lists_and_tables():
    data = make_docx([("h1", "Experience"), ("p", "Junior developer at Xero since 2023."),
                      ("li", "Built the invoice export"), ("h1", "Education"), ("p", "BSc Computer Science")],
                     table=[["Skill", "Level"], ["Python", "Advanced"]])
    r = extract.extract(data, "cv.docx")
    by_loc = {s.location: s.text for s in r.segments}
    assert "Junior developer at Xero" in by_loc["Experience"] and "- Built the invoice export" in by_loc["Experience"]
    assert "Python | Advanced" in by_loc["Education"]


def test_spreadsheet_rows_keep_headers():
    data = make_xlsx({"Budget": [["Item", "Cost"], ["Rent", 450], ["Food", 120]], "Empty": []})
    r = extract.extract(data, "money.xlsx")
    assert r.segments[0].location == "Budget, rows 2–3"
    assert "Item: Rent; Cost: 450" in r.segments[0].text


def test_csv_and_markdown_and_code():
    csv = extract.extract(b"name,city\nAroha,Auckland\nSam,Hamilton\n", "people.csv")
    assert "name: Aroha; city: Auckland" in csv.segments[0].text
    md = extract.extract(b"# Plan\nStart early.\n\n## Risks\nRain.\n```\n# not a heading\n```", "plan.md")
    assert [s.location for s in md.segments] == ["Plan", "Risks"] and "# not a heading" in md.segments[1].text
    code = extract.extract(b"def f():\n    return 1\n", "f.py")
    assert code.file_type == "code" and "    return 1" in code.segments[0].text


def test_unreadable_files_explain_why():
    for name, data, words in [
        ("scan.pdf", make_pdf(["", ""]), "OCR"),
        ("old.doc", b"x", ".docx"),
        ("broken.docx", b"not a zip", "valid .docx"),
        ("broken.pdf", b"%PDF-1.4 garbage", "could not be read"),
        ("blob.exe", b"MZ", "isn't supported"),
    ]:
        try:
            extract.extract(data, name)
        except extract.ExtractionError as exc:
            assert words in str(exc), (name, str(exc))
        else:
            raise AssertionError(f"{name} should fail")


def test_chunks_respect_size_and_pages():
    long = " ".join(f"Sentence number {i} talks about the topic in some detail." for i in range(200))
    chunks = chunking.chunk_segments([extract.Segment(long, "page 1", 1), extract.Segment(GARDEN, "page 2", 2)])
    assert all(len(c.content) <= chunking.MAX_CHARS + chunking.OVERLAP_CHARS + 2 for c in chunks)
    assert chunks[-1].page == 2 and chunks[-1].content == GARDEN
    assert len([c for c in chunks if c.page == 1]) >= 8
    # Consecutive chunks overlap a little so a sentence at the boundary isn't lost.
    assert chunks[0].content[-40:] in chunks[1].content


def test_fingerprint_detects_near_copies():
    base = " ".join([PHOTO, GARDEN] * 3)
    edited = base.replace("six hours", "seven hours")
    assert chunking.similarity(chunking.fingerprint(base), chunking.fingerprint(edited)) >= chunking.NEAR_DUPLICATE
    other = " ".join(f"Completely different words {i} about cars and engines and roads." for i in range(20))
    assert chunking.similarity(chunking.fingerprint(base), chunking.fingerprint(other)) < 0.2


# ---- API ---------------------------------------------------------------------
def test_import_index_and_list(client, config):
    doc = imported(client, "Biology notes.pdf", make_pdf([PHOTO, GARDEN]))
    assert doc["status"] == "indexed" and doc["title"] == "Biology notes"
    assert doc["page_count"] == 2 and doc["chunk_count"] == 2 and doc["embedded_chunks"] == 2
    assert doc["category"] == "study" and doc["category_source"] == "auto" and "photosynthesis" in doc["summary"]
    assert "file_path" not in doc and "sha256" not in doc
    # Stored privately inside the data folder.
    stored = list((config.data_dir / "documents").rglob("*.pdf"))
    assert len(stored) == 1 and stored[0].stat().st_mode & 0o077 == 0
    chunks = client.get(f"/api/knowledge/documents/{doc['id']}/chunks").json()
    assert chunks["total"] == 2 and chunks["chunks"][1]["location"] == "page 2"
    listed = client.get("/api/knowledge/documents").json()
    assert [d["id"] for d in listed] == [doc["id"]]
    stats = client.get("/api/knowledge/stats").json()
    assert stats["documents"] == 1 and stats["index"]["embedded"] == 2
    dash = client.get("/api/dashboard").json()
    assert dash["recent_documents"][0]["title"] == "Biology notes"


def test_exact_duplicate_is_refused(client):
    data = make_pdf([PHOTO])
    first = imported(client, "a.pdf", data)
    r = upload(client, "copy of a.pdf", data)
    assert r.status_code == 409
    assert r.json()["detail"]["document"]["id"] == first["id"] and "already" in r.json()["detail"]["message"]


def test_near_duplicate_is_flagged(client):
    text = " ".join([PHOTO, GARDEN] * 3)
    first = imported(client, "v1.txt", text.encode())
    second = imported(client, "v2.txt", text.replace("six hours", "seven hours").encode())
    assert second["near_duplicate_of"] == first["id"] and second["near_duplicate"]["title"] == "v1"


def test_failed_import_reports_reason_and_can_retry(client):
    doc = imported(client, "scan.pdf", make_pdf([""]))
    assert doc["status"] == "failed" and "OCR" in doc["error"]
    assert client.post(f"/api/knowledge/documents/{doc['id']}/retry").status_code == 200
    drain(client)
    assert client.get(f"/api/knowledge/documents/{doc['id']}").json()["status"] == "failed"


def test_import_validation(client):
    assert upload(client, "virus.exe", b"MZ").status_code == 422
    assert upload(client, "empty.txt", b"").status_code == 422
    assert "docx" in upload(client, "old.doc", b"x").json()["detail"]


def test_edit_category_is_not_overwritten(client, provider):
    doc = imported(client, "notes.txt", PHOTO.encode())
    r = client.patch(f"/api/knowledge/documents/{doc['id']}", json={"category": "work", "title": "Science"})
    assert r.json()["category"] == "work" and r.json()["category_source"] == "user"
    client.post(f"/api/knowledge/documents/{doc['id']}/retry")
    drain(client)
    again = client.get(f"/api/knowledge/documents/{doc['id']}").json()
    assert again["category"] == "work" and again["title"] == "Science"
    assert client.patch(f"/api/knowledge/documents/{doc['id']}", json={"category": "nope"}).status_code == 422


def test_delete_removes_file_chunks_and_vectors(client, config):
    doc = imported(client, "notes.pdf", make_pdf([PHOTO]))
    assert client.delete(f"/api/knowledge/documents/{doc['id']}").status_code == 204
    assert not list((config.data_dir / "documents").rglob("*.pdf"))
    from personal_ai.database import connect
    conn = connect(config.db_path)
    assert conn.execute("SELECT COUNT(*) FROM document_chunks").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM embeddings WHERE owner_type='chunk'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'chlorophyll'").fetchone()[0] == 0
    conn.close()
    assert client.get("/api/knowledge/search", params={"q": "chlorophyll"}).json() == []


def test_download_original(client):
    data = make_pdf([PHOTO])
    doc = imported(client, "notes.pdf", data)
    r = client.get(f"/api/knowledge/documents/{doc['id']}/file")
    assert r.content == data and "notes.pdf" in r.headers["content-disposition"]


def test_search_meaning_and_keywords(client):
    imported(client, "bio.txt", PHOTO.encode())
    imported(client, "garden.txt", GARDEN.encode())
    hits = client.get("/api/knowledge/search", params={"q": "how does chlorophyll absorb light"}).json()
    assert hits[0]["title"] == "bio" and hits[0]["match"] == "meaning + keywords"
    only_garden = client.get("/api/knowledge/search", params={"q": "light", "document_id": [hits[0]["document_id"] + 1]})
    assert all(h["title"] == "garden" for h in only_garden.json())


def test_search_without_embedding_model_uses_keywords(client, provider):
    provider.models.pop("nomic-embed-text")
    client.app.state.memory.forget_model_check()
    imported(client, "bio.txt", PHOTO.encode())
    hits = client.get("/api/knowledge/search", params={"q": "thylakoid"}).json()
    assert hits and hits[0]["match"] == "keywords"


def test_documents_installed_later_get_indexed(client, provider):
    provider.models.pop("nomic-embed-text")
    client.app.state.memory.forget_model_check()
    doc = imported(client, "bio.txt", PHOTO.encode())
    assert doc["embedded_chunks"] == 0
    provider.models["nomic-embed-text"] = ["embedding"]
    client.app.state.memory.forget_model_check()
    assert client.post("/api/knowledge/reindex").status_code == 202
    drain(client)
    assert client.get(f"/api/knowledge/documents/{doc['id']}").json()["embedded_chunks"] == 1


# ---- chat ---------------------------------------------------------------------
def new_conv(client, **body):
    return client.post("/api/conversations", json=body).json()


def ask(client, cid, text):
    return client.post(f"/api/conversations/{cid}/messages", json={"content": text})


def test_chat_cites_relevant_passages(client, provider):
    imported(client, "Biology notes.pdf", make_pdf([GARDEN, PHOTO]))
    cid = new_conv(client)["id"]
    events = read_events(ask(client, cid, "Which pigment absorbs light in the chloroplasts and thylakoid?"))
    system = provider.calls[-2][1][0].content if provider.calls[-1][2].max_tokens == 24 else provider.calls[-1][1][0].content
    assert "[1] «Biology notes», page 2:" in system and "cite it with its number" in system
    sources = next(e for e in events if e["type"] == "done")["message"]["metadata"]["sources"]
    assert sources[0]["location"] == "page 2" and sources[0]["title"] == "Biology notes"
    assert "Chlorophyll" in sources[0]["excerpt"] and "content" not in sources[0]
    assert sources[0]["cited"] is False  # the scripted reply cites nothing
    provider.reply = "Chlorophyll does [1]."
    events = read_events(ask(client, cid, "Which pigment absorbs light in the chloroplasts and thylakoid?"))
    again = next(e for e in events if e["type"] == "done")["message"]["metadata"]["sources"]
    assert again[0]["cited"] is True


def test_unrelated_question_gets_no_sources(client, provider):
    imported(client, "bio.txt", PHOTO.encode())
    cid = new_conv(client)["id"]
    events = read_events(ask(client, cid, "Tell me a joke about cats"))
    assert "sources" not in next(e for e in events if e["type"] == "done")["message"]["metadata"]


def test_knowledge_in_chat_can_be_turned_off(client):
    imported(client, "bio.txt", PHOTO.encode())
    cid0 = new_conv(client)["id"]
    on = read_events(ask(client, cid0, "Which pigment absorbs light in the chloroplasts?"))
    assert next(e for e in on if e["type"] == "done")["message"]["metadata"]["sources"]
    assert client.patch("/api/settings", json={"knowledge_in_chat": False}).status_code == 200
    cid = new_conv(client)["id"]
    events = read_events(ask(client, cid, "Which pigment absorbs light in the chloroplasts?"))
    assert "sources" not in next(e for e in events if e["type"] == "done")["message"]["metadata"]


def test_focused_conversation_uses_only_its_documents(client, provider):
    bio = imported(client, "bio.txt", PHOTO.encode())
    garden = imported(client, "garden.txt", GARDEN.encode())
    conv = new_conv(client, document_ids=[garden["id"]])
    assert conv["documents"] == [{"id": garden["id"], "title": "garden", "file_type": "text"}]
    # Even with the library switched off, a focused chat reads its documents.
    assert client.patch("/api/settings", json={"knowledge_in_chat": False}).status_code == 200
    events = read_events(ask(client, conv["id"], "Summarise this"))
    sources = next(e for e in events if e["type"] == "done")["message"]["metadata"]["sources"]
    assert {s["document_id"] for s in sources} == {garden["id"]}
    assert client.get(f"/api/conversations/{conv['id']}").json()["documents"][0]["id"] == garden["id"]
    r = client.put(f"/api/conversations/{conv['id']}/documents", json={"document_ids": [bio["id"]]})
    assert r.json()["documents"][0]["id"] == bio["id"]
    assert client.put(f"/api/conversations/{conv['id']}/documents", json={"document_ids": [999]}).status_code == 404
    # Deleting the document removes it from the focus; the conversation stays.
    client.delete(f"/api/knowledge/documents/{bio['id']}")
    assert client.get(f"/api/conversations/{conv['id']}").json()["documents"] == []


def test_follow_up_question_searches_with_context():
    from personal_ai.conversations.service import retrieval_query
    history = [{"role": "user", "content": "What do my notes say about photosynthesis in plants?"},
               {"role": "assistant", "content": "…"}, {"role": "user", "content": "And oxygen?"}]
    assert "photosynthesis" in retrieval_query(history) and "oxygen" in retrieval_query(history)


def test_docx_attachment_in_chat(client, provider):
    cid = new_conv(client)["id"]
    data = base64.b64encode(make_docx([("h1", "Goals"), ("p", "Finish the thesis by June.")])).decode()
    r = client.post(f"/api/conversations/{cid}/messages",
                    json={"content": "What are my goals?", "attachments": [{"name": "goals.docx", "data_base64": data}]})
    assert r.status_code == 200
    assert "Finish the thesis by June." in provider.calls[0][1][-1].content
