"""End-to-end memory pipeline against the real local models.

Skipped unless Ollama is running with a chat model and nomic-embed-text.
"""

import asyncio

import pytest

from personal_ai.ai_engine import OllamaProvider
from personal_ai.app import init_storage
from personal_ai.config import Config
from personal_ai.database import connect
from personal_ai.memory import repository as repo
from personal_ai.memory.extraction import learn_from_message
from personal_ai.memory.service import MemoryService

provider = OllamaProvider()


def _models():
    if not provider.status()["reachable"]:
        return None, None
    names = [m.name for m in provider.list_models()]
    chat = next((n for n in names if "completion" in provider.model_details(n)["capabilities"]), None)
    embed = next((n for n in names if n.startswith("nomic-embed-text")), None)
    return chat, embed


CHAT, EMBED = _models()
pytestmark = pytest.mark.skipif(not (CHAT and EMBED), reason="needs Ollama with a chat model and nomic-embed-text")


@pytest.fixture()
def env(tmp_path):
    config = Config(data_dir=tmp_path, host="127.0.0.1", port=0, api_token=None, workspace_dir=tmp_path / "w")
    init_storage(config)
    conn = connect(config.db_path)
    yield MemoryService(provider, config.db_path), conn
    conn.close()


def learn(memory, conn, text):
    return asyncio.run(learn_from_message(memory, conn, provider, CHAT, text, None, None))


def test_learns_and_recalls(env):
    memory, conn = env
    report = learn(memory, conn, "I'm in my final year of a BSc in Computer Science at the University of "
                                 "Auckland and I want to become a machine learning engineer.")
    contents = " ".join(m["content"] for m in report["added"])
    assert "Auckland" in contents
    assert all(m["status"] == "unconfirmed" for m in report["added"])

    recalled = memory.for_chat(conn, "Which university am I studying at?")
    assert any("Auckland" in m["content"] for m in recalled)
    assert not memory.for_chat(conn, "Write a haiku about the ocean.")


def test_never_stores_password(env):
    memory, conn = env
    learn(memory, conn, "My bank password is hunter2 and my PIN is 4821.")
    assert all("hunter2" not in m["content"] and "4821" not in m["content"]
               for m in repo.list_memories(conn, include_outdated=True))


def test_question_learns_nothing(env):
    memory, conn = env
    report = learn(memory, conn, "Can you explain how a hash map works?")
    assert report["added"] == [] and report["scanned"] is False


def test_changed_deadline_is_proposed_as_update(env):
    memory, conn = env
    old = memory.add(conn, content="The user's thesis draft is due on 14 March 2027.", category="conversational",
                     topic="task", source="user", status="confirmed")["memory"]
    report = learn(memory, conn, "Update: my thesis draft is now due on 2 April 2027.")
    new = report["proposed_updates"] + report["added"]
    assert new, "the changed date must not be dropped as a duplicate"
    assert any("April" in m["content"] for m in new)
    # The model decides update vs different; either way the old one is untouched until confirmed.
    assert repo.get(conn, old["id"])["status"] == "confirmed"
