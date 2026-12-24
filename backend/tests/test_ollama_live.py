"""Integration tests against the real local Ollama server.

Skipped automatically when Ollama isn't running or has no chat model.
"""

import asyncio

import pytest

from personal_ai.ai_engine import ChatMessage, GenerationOptions, OllamaProvider, ProviderError

provider = OllamaProvider()
pytestmark = pytest.mark.skipif(not provider.status()["reachable"], reason="Ollama is not running")


def _chat_model() -> str:
    for m in provider.list_models():
        if "completion" in provider.model_details(m.name)["capabilities"]:
            return m.name
    pytest.skip("No chat model installed")


def test_real_streaming_reply():
    model = _chat_model()

    async def run():
        chunks = [c async for c in provider.chat_stream(
            model,
            [ChatMessage("user", "Reply with exactly the word: pineapple")],
            GenerationOptions(temperature=0, context_length=2048, max_tokens=10),
        )]
        return chunks

    chunks = asyncio.run(run())
    assert chunks[-1].done and chunks[-1].stats["eval_count"] > 0
    assert "pineapple" in "".join(c.content for c in chunks).lower()


def test_real_unknown_model_error():
    async def run():
        async for _ in provider.chat_stream("no-such-model:1b", [ChatMessage("user", "hi")], GenerationOptions()):
            pass

    with pytest.raises(ProviderError):
        asyncio.run(run())


def test_real_model_details():
    details = provider.model_details(_chat_model())
    assert "completion" in details["capabilities"]
    assert details["context_length"]
