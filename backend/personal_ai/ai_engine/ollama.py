"""Ollama implementation of :class:`AIProvider` (HTTP API on loopback)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator

import httpx

from .base import (
    AIProvider, ChatChunk, ChatMessage, GenerationOptions, ModelInfo, ProviderError, ProviderUnavailable,
)

DEFAULT_URL = "http://127.0.0.1:11434"


def is_cloud_model(name: str, entry: dict | None = None) -> bool:
    """Ollama cloud models run on remote servers; this app never uses them."""
    base = name.lower()
    return base.endswith("-cloud") or ":cloud" in base or "-cloud:" in base or bool(entry and entry.get("remote_host"))


def _refuse_cloud(model: str) -> None:
    if is_cloud_model(model):
        raise ProviderError(f"'{model}' is an Ollama cloud model. Only local models are allowed.")


def _error_text(resp: httpx.Response) -> str:
    try:
        return resp.json().get("error") or resp.text
    except Exception:
        return resp.text or f"HTTP {resp.status_code}"


class OllamaProvider(AIProvider):
    name = "ollama"

    def __init__(self, base_url: str = DEFAULT_URL):
        if not base_url.startswith(("http://127.0.0.1", "http://localhost")):
            raise ValueError("Ollama must be reached over loopback")
        self.base_url = base_url
        self._client = httpx.Client(base_url=base_url, timeout=httpx.Timeout(30, connect=2))

    # ---- helpers -----------------------------------------------------
    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            resp = self._client.request(method, path, **kw)
        except httpx.TransportError as exc:
            raise ProviderUnavailable("Ollama is not running") from exc
        if resp.status_code >= 400:
            raise ProviderError(_error_text(resp))
        return resp

    # ---- AIProvider --------------------------------------------------
    def status(self) -> dict:
        try:
            version = self._client.get("/api/version", timeout=1.5).json().get("version")
            return {"reachable": True, "version": version, "url": self.base_url}
        except Exception:
            return {"reachable": False, "version": None, "url": self.base_url}

    def list_models(self) -> list[ModelInfo]:
        data = self._request("GET", "/api/tags").json()
        models = []
        for m in data.get("models", []):
            if is_cloud_model(m["name"], m):
                continue
            d = m.get("details") or {}
            models.append(ModelInfo(
                name=m["name"], size_bytes=m.get("size", 0), parameter_size=d.get("parameter_size"),
                quantization=d.get("quantization_level"), family=d.get("family"), modified_at=m.get("modified_at"),
            ))
        return sorted(models, key=lambda m: m.name)

    def model_details(self, model: str) -> dict:
        data = self._request("POST", "/api/show", json={"model": model}).json()
        info = data.get("model_info") or {}
        ctx = next((v for k, v in info.items() if k.endswith(".context_length")), None)
        return {
            "name": model,
            "capabilities": data.get("capabilities") or ["completion"],
            "context_length": ctx,
            "details": data.get("details") or {},
            "parameters": data.get("parameters"),
        }

    def running_models(self) -> list[dict]:
        data = self._request("GET", "/api/ps").json()
        return [
            {"name": m["name"], "size_bytes": m.get("size", 0), "expires_at": m.get("expires_at")}
            for m in data.get("models", [])
        ]

    async def chat_stream(
        self, model: str, messages: list[ChatMessage], options: GenerationOptions
    ) -> AsyncIterator[ChatChunk]:
        _refuse_cloud(model)
        payload: dict = {
            "model": model,
            "stream": True,
            "keep_alive": options.keep_alive,
            "messages": [
                {"role": m.role, "content": m.content, **({"images": m.images} if m.images else {})}
                for m in messages
            ],
            "options": {"temperature": options.temperature, "num_ctx": options.context_length},
        }
        if options.max_tokens:
            payload["options"]["num_predict"] = options.max_tokens
        if options.think is not None:
            payload["think"] = options.think
        if options.format is not None:
            payload["format"] = options.format
        # No read timeout: the first token can take a while on CPU while the
        # model loads; the user can always stop generation.
        timeout = httpx.Timeout(None, connect=2)
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=timeout) as client:
                async with client.stream("POST", "/api/chat", json=payload) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise ProviderError(_error_text(resp))
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        data = json.loads(line)
                        if data.get("error"):
                            raise ProviderError(data["error"])
                        msg = data.get("message") or {}
                        if data.get("done"):
                            yield ChatChunk(content=msg.get("content", ""), done=True, stats={
                                k: data.get(k) for k in (
                                    "total_duration", "load_duration", "prompt_eval_count",
                                    "eval_count", "eval_duration", "done_reason",
                                )
                            })
                            return
                        yield ChatChunk(content=msg.get("content", ""), thinking=msg.get("thinking", ""))
        except httpx.TransportError as exc:
            raise ProviderUnavailable("Ollama is not running") from exc

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        _refuse_cloud(model)
        if not texts:
            return []
        data = self._request("POST", "/api/embed", json={"model": model, "input": texts, "keep_alive": "30m"},
                             timeout=httpx.Timeout(120, connect=2)).json()
        vectors = data.get("embeddings") or []
        if len(vectors) != len(texts):
            raise ProviderError("Embedding model returned an unexpected number of vectors")
        return vectors

    def pull_model(self, model: str) -> Iterator[dict]:
        _refuse_cloud(model)
        try:
            with self._client.stream("POST", "/api/pull", json={"model": model, "stream": True},
                                     timeout=httpx.Timeout(None, connect=2)) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    raise ProviderError(_error_text(resp))
                for line in resp.iter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise ProviderError(data["error"])
                    yield data
        except httpx.TransportError as exc:
            raise ProviderUnavailable("Ollama is not running") from exc

    def delete_model(self, model: str) -> None:
        self._request("DELETE", "/api/delete", json={"model": model})

    def unload_model(self, model: str) -> None:
        self._request("POST", "/api/generate", json={"model": model, "keep_alive": 0})
