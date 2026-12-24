import base64

from fastapi.testclient import TestClient

from personal_ai.app import create_app
from personal_ai.conversations.service import clean_title, fallback_title
from tests.conftest import TOKEN, read_events


def new_conv(client) -> int:
    r = client.post("/api/conversations", json={})
    assert r.status_code == 201
    return r.json()["id"]


def send(client, conv_id, content="Hi", **kw):
    return client.post(f"/api/conversations/{conv_id}/messages", json={"content": content, **kw})


def test_send_streams_and_persists(client, provider):
    client.put("/api/profile", json={"display_name": "Robin"})
    cid = new_conv(client)
    r = send(client, cid, "Hello!")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = read_events(r)
    types = [e["type"] for e in events]
    assert types[0] == "start" and "token" in types and "done" in types
    assert "".join(e["content"] for e in events if e["type"] == "token") == provider.reply
    done = next(e for e in events if e["type"] == "done")
    assert done["message"]["role"] == "assistant"
    assert done["message"]["metadata"]["tokens_per_second"] > 0
    # Auto title from the model.
    assert next(e for e in events if e["type"] == "title")["title"] == "Friendly Greeting"

    conv = client.get(f"/api/conversations/{cid}").json()
    assert conv["title"] == "Friendly Greeting"
    assert conv["model"] == "chat-small:1b"
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert conv["messages"][1]["content"] == provider.reply

    # The system prompt carries the user's name; history is passed along.
    model, msgs, _ = provider.calls[0]
    assert msgs[0].role == "system" and "Robin" in msgs[0].content
    assert msgs[-1].content == "Hello!"


def test_second_message_includes_history(client, provider):
    cid = new_conv(client)
    send(client, cid, "First question")
    send(client, cid, "Second question")
    chat_calls = [c for c in provider.calls if c[2].max_tokens != 24 and c[2].format is None]
    roles = [m.role for m in chat_calls[-1][1]]
    assert roles == ["system", "user", "assistant", "user"]


def test_uses_default_model_setting(client, provider):
    client.patch("/api/settings", json={"chat_model": "seeing:4b"})
    cid = new_conv(client)
    send(client, cid)
    assert provider.calls[0][0] == "seeing:4b"


def test_explicit_model_must_be_installed(client):
    cid = new_conv(client)
    r = send(client, cid, model="missing:7b")
    assert r.status_code == 409


def test_embedding_models_are_not_chat_models(client, provider):
    provider.models = {"embedder": ["embedding"]}
    cid = new_conv(client)
    r = send(client, cid)
    assert r.status_code == 409
    assert "No chat model" in r.json()["detail"]


def test_runtime_down_gives_clear_error(client, provider):
    provider.reachable = False
    cid = new_conv(client)
    r = send(client, cid)
    assert r.status_code == 409
    assert "not running" in r.json()["detail"]


def test_empty_message_rejected(client):
    cid = new_conv(client)
    assert send(client, cid, "   ").status_code == 422


def test_unknown_conversation(client):
    assert send(client, 999).status_code == 404
    assert client.get("/api/conversations/999").status_code == 404


def test_provider_failure_keeps_partial_reply(client, provider):
    provider.fail_after = 2
    cid = new_conv(client)
    events = read_events(send(client, cid))
    err = next(e for e in events if e["type"] == "error")
    assert err["detail"] == "model crashed"
    msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
    assert msgs[-1]["role"] == "assistant"
    assert msgs[-1]["content"] == "Hello there! "
    assert msgs[-1]["metadata"]["interrupted"] is True


def test_regenerate_replaces_last_reply(client, provider):
    cid = new_conv(client)
    send(client, cid)
    first = client.get(f"/api/conversations/{cid}").json()["messages"][-1]
    provider.reply = "A different answer."
    events = read_events(client.post(f"/api/conversations/{cid}/regenerate", json={}))
    assert events[0]["replaced_message_ids"] == [first["id"]]
    msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[-1]["content"] == "A different answer."


def test_regenerate_with_other_model(client, provider):
    cid = new_conv(client)
    send(client, cid)
    read_events(client.post(f"/api/conversations/{cid}/regenerate", json={"model": "seeing:4b"}))
    assert client.get(f"/api/conversations/{cid}").json()["messages"][-1]["model"] == "seeing:4b"


def test_unloads_other_chat_models_but_not_embedders(client, provider):
    provider.running = ["seeing:4b", "embedder"]
    cid = new_conv(client)
    send(client, cid, model="chat-small:1b")
    assert provider.unloaded == ["seeing:4b"]


def test_stop_when_idle(client):
    cid = new_conv(client)
    assert client.post(f"/api/conversations/{cid}/stop").json() == {"stopped": False}


def test_stop_saves_partial(config, provider):
    """Stop arriving mid-stream: reply is cut short and marked stopped."""
    import asyncio
    import threading

    from personal_ai.conversations.service import ChatService

    with TestClient(create_app(config, provider=provider, manage_runtime=False)) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        cid = new_conv(c)
        c.post(f"/api/conversations/{cid}/messages", json={"content": "x"})  # first exchange, sets title
        chat: ChatService = c.app.state.chat
        provider.reply = "one two three four five six"
        stop = chat.claim(cid)

        async def run():
            seen = []
            async for ev in chat.stream_reply(cid, "chat-small:1b", stop, {}):
                seen.append(ev)
                if ev["type"] == "token" and len(seen) == 3:
                    stop.set()
            return seen

        events = asyncio.run(run())
        done = next(e for e in events if e["type"] == "done")
        assert done["message"]["metadata"]["stopped"] is True
        assert done["message"]["content"] == "one two "
        assert not chat.is_busy(cid)
        assert isinstance(stop, threading.Event)


def test_rename_and_list(client):
    cid = new_conv(client)
    r = client.patch(f"/api/conversations/{cid}", json={"title": "  Trip   plans "})
    assert r.json()["title"] == "Trip plans"
    assert client.patch(f"/api/conversations/{cid}", json={"title": " "}).status_code == 422
    listed = client.get("/api/conversations").json()
    assert listed[0]["id"] == cid and listed[0]["title"] == "Trip plans"


def test_search_messages_and_titles(client, provider):
    a = new_conv(client)
    provider.reply = "Photosynthesis converts sunlight into chemical energy."
    send(client, a, "Explain photosynthesis")
    b = new_conv(client)
    provider.reply = "Sure."
    send(client, b, "Plan a holiday")
    client.patch(f"/api/conversations/{b}", json={"title": "Holiday in Japan"})

    hits = client.get("/api/conversations", params={"q": "sunlight"}).json()
    assert [h["id"] for h in hits] == [a]
    assert "\x02sunlight\x03" in hits[0]["snippet"]
    assert [h["id"] for h in client.get("/api/conversations", params={"q": "japan"}).json()] == [b]
    # Prefix matching, and FTS syntax in input is harmless.
    assert [h["id"] for h in client.get("/api/conversations", params={"q": "photosynth"}).json()] == [a]
    assert client.get("/api/conversations", params={"q": 'AND OR "*'}).status_code == 200


def test_delete_conversation_removes_messages_and_files(client, config):
    cid = new_conv(client)
    data = base64.b64encode(b"hello file").decode()
    send(client, cid, "see file", attachments=[{"name": "notes.txt", "data_base64": data}])
    assert (config.attachments_dir / str(cid)).exists()
    assert client.delete(f"/api/conversations/{cid}").status_code == 204
    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert not (config.attachments_dir / str(cid)).exists()
    hits = client.get("/api/conversations", params={"q": "file"}).json()
    assert hits == []


def test_export_markdown_and_json(client, provider):
    cid = new_conv(client)
    send(client, cid, "Hello!")
    md = client.get(f"/api/conversations/{cid}/export").json()
    assert md["filename"].endswith(".md")
    assert "# Friendly Greeting" in md["content"] and provider.reply in md["content"]
    js = client.get(f"/api/conversations/{cid}/export", params={"format": "json"}).json()
    assert js["filename"].endswith(".json")


def test_summary(client, provider):
    cid = new_conv(client)
    send(client, cid, "Hello!")
    provider.reply = "A greeting was exchanged."
    r = client.post(f"/api/conversations/{cid}/summary")
    assert r.json()["summary"] == "A greeting was exchanged."
    assert client.get(f"/api/conversations/{cid}").json()["summary"] == "A greeting was exchanged."


def test_summary_of_empty_conversation(client):
    cid = new_conv(client)
    assert client.post(f"/api/conversations/{cid}/summary").status_code == 409


def test_text_attachment_goes_into_prompt(client, provider):
    cid = new_conv(client)
    data = base64.b64encode(b"def add(a, b):\n    return a + b\n").decode()
    r = send(client, cid, "Explain this", attachments=[{"name": "math.py", "data_base64": data}])
    assert r.status_code == 200
    prompt = provider.calls[0][1][-1].content
    assert "[Attached file: math.py]" in prompt and "return a + b" in prompt
    att = client.get(f"/api/conversations/{cid}").json()["messages"][0]["metadata"]["attachments"][0]
    file = client.get(f"/api/conversations/{cid}/attachments/{att['id']}")
    assert file.status_code == 200 and b"return a + b" in file.content


PNG = base64.b64encode(
    bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                  "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
).decode()


def test_image_requires_vision_model(client, provider):
    cid = new_conv(client)
    events = read_events(send(client, cid, "What is this?", attachments=[{"name": "a.png", "data_base64": PNG}]))
    assert events[-1]["type"] == "error" and "can't read images" in events[-1]["detail"]


def test_image_sent_to_vision_model(client, provider):
    cid = new_conv(client)
    send(client, cid, "What is this?", model="seeing:4b", attachments=[{"name": "a.png", "data_base64": PNG}])
    chat_call = provider.calls[0]
    assert chat_call[0] == "seeing:4b" and chat_call[1][-1].images == [PNG]


def test_pdf_attachment_text_is_read(client, provider):
    from tests.docs import make_pdf
    cid = new_conv(client)
    pdf = base64.b64encode(make_pdf(["Quarterly sales rose by twelve percent in Wellington."])).decode()
    r = send(client, cid, "Summarise", attachments=[{"name": "report.pdf", "data_base64": pdf}])
    assert r.status_code == 200
    att = read_events(r)[0]["user_message"]["metadata"]["attachments"][0]
    assert att["kind"] == "document" and att["chars"] > 20
    prompt = provider.calls[0][1][-1].content
    assert "[Attached file: report.pdf]" in prompt and "twelve percent in Wellington" in prompt


def test_old_office_formats_explained(client):
    cid = new_conv(client)
    r = send(client, cid, "Read", attachments=[{"name": "cv.doc", "data_base64": PNG}])
    assert r.status_code == 422 and ".docx" in r.json()["detail"]
    # The busy slot is released after the rejection.
    assert send(client, cid, "Hi").status_code == 200


def test_scanned_pdf_attachment_rejected(client):
    from tests.docs import make_pdf
    cid = new_conv(client)
    pdf = base64.b64encode(make_pdf([""])).decode()
    r = send(client, cid, "Read", attachments=[{"name": "scan.pdf", "data_base64": pdf}])
    assert r.status_code == 422 and "OCR" in r.json()["detail"]


def test_binary_file_rejected(client):
    cid = new_conv(client)
    data = base64.b64encode(bytes(range(256))).decode()
    r = send(client, cid, "x", attachments=[{"name": "blob.bin", "data_base64": data}])
    assert r.status_code == 422


def test_title_helpers():
    assert clean_title('Title: "Planning a Trip."\nextra') == "Planning a Trip"
    assert fallback_title("one two three") == "one two three"
    assert fallback_title("a b c d e f g h i j").endswith("…")
