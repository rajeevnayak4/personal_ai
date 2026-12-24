"""Scripted AIProvider used only by tests."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re

from personal_ai.ai_engine import (
    AIProvider, ChatChunk, ChatMessage, GenerationOptions, ModelInfo, ProviderError, ProviderUnavailable,
)


class FakeProvider(AIProvider):
    name = "fake"

    def __init__(self):
        self.reachable = True
        self.models = {
            "chat-small:1b": ["completion"],
            "seeing:4b": ["completion", "vision"],
            "embedder": ["embedding"],
            "nomic-embed-text": ["embedding"],
        }
        # Structured-output replies: extraction candidates and reconcile answers.
        self.extraction: list[dict] = []
        self.relation = "different"
        self.category = {"category": "study", "summary": "Lecture notes about photosynthesis."}
        self.embed_calls: list[list[str]] = []
        self.plans: list[dict | str] = []   # agent plans, returned in order (a str is sent as-is)
        self.reply = "Hello there! How can I help?"
        self.title = "Friendly Greeting"
        self.fail_after: int | None = None  # raise after N chunks
        self.chunk_delay = 0.0
        self.calls: list[tuple[str, list[ChatMessage], GenerationOptions]] = []
        self.running: list[str] = []
        self.unloaded: list[str] = []
        self.deleted: list[str] = []

    def _check(self):
        if not self.reachable:
            raise ProviderUnavailable("Ollama is not running")

    def status(self) -> dict:
        return {"reachable": self.reachable, "version": "test", "url": "http://127.0.0.1:0"}

    def list_models(self):
        self._check()
        return [ModelInfo(name=n, size_bytes=1_000_000_000) for n in sorted(self.models)]

    def model_details(self, model):
        self._check()
        if model not in self.models:
            raise ProviderError(f"model '{model}' not found")
        return {"name": model, "capabilities": self.models[model], "context_length": 8192}

    def running_models(self):
        self._check()
        return [{"name": n, "size_bytes": 1, "expires_at": None} for n in self.running]

    async def chat_stream(self, model, messages, options):
        self._check()
        self.calls.append((model, messages, options))
        is_title = options.max_tokens == 24
        if options.format is not None:
            props = options.format.get("properties", {})
            if "steps" in props:
                plan = self.plans.pop(0) if self.plans else {"goal": "", "steps": [], "then": "done"}
                text = plan if isinstance(plan, str) else json.dumps(plan)
            elif "memories" in props:
                text = json.dumps({"memories": self.extraction})
            elif "category" in props:
                text = json.dumps(self.category)
            else:
                text = json.dumps({"relation": self.relation})
            yield ChatChunk(content=text)
            yield ChatChunk(done=True, stats={})
            return
        text = self.title if is_title else self.reply
        words = text.split(" ")
        for i, w in enumerate(words):
            if self.fail_after is not None and i >= self.fail_after and not is_title:
                raise ProviderError("model crashed")
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)
            yield ChatChunk(content=w + (" " if i < len(words) - 1 else ""))
        yield ChatChunk(done=True, stats={"eval_count": len(words), "eval_duration": 1_000_000_000})

    def embed(self, model, texts):
        """Deterministic bag-of-words vectors: shared words => similar vectors."""
        self._check()
        if model not in self.models:
            raise ProviderError("model not found")
        self.embed_calls.append(texts)
        out = []
        for t in texts:
            t = re.sub(r"^search_(query|document): ", "", t)
            v = [0.0] * 64
            for w in re.findall(r"[a-z]+", t.lower()):
                if w in {"the", "user", "a", "an", "is", "at", "of", "to", "my", "i", "what", "do", "on"}:
                    continue
                v[int(hashlib.md5(w[:5].encode()).hexdigest(), 16) % 64] += 1.0
            out.append(v)
        return out

    def pull_model(self, model):
        self._check()
        yield {"status": "pulling manifest"}
        yield {"status": "downloading", "digest": "sha256:a", "total": 100, "completed": 50}
        yield {"status": "downloading", "digest": "sha256:a", "total": 100, "completed": 100}
        self.models[model] = ["completion"]
        yield {"status": "success"}

    def delete_model(self, model):
        self._check()
        if model not in self.models:
            raise ProviderError("model not found")
        del self.models[model]
        self.deleted.append(model)

    def unload_model(self, model):
        self.unloaded.append(model)
        if model in self.running:
            self.running.remove(model)
