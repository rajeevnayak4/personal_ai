"""Provider-independent interface to local AI runtimes.

The rest of the application only talks to :class:`AIProvider`. Supporting a
different local engine means writing one new subclass; nothing else changes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """The runtime returned an error (bad model name, failed load, ...)."""


class ProviderUnavailable(ProviderError):
    """The runtime is not running or cannot be reached."""


@dataclass
class ChatMessage:
    role: str  # system | user | assistant
    content: str
    images: list[str] = field(default_factory=list)  # base64-encoded


@dataclass
class GenerationOptions:
    temperature: float = 0.7
    context_length: int = 4096
    keep_alive: str = "10m"
    think: bool | None = None  # None: model default / not supported
    max_tokens: int | None = None
    # JSON schema the reply must follow (structured output), if any.
    format: dict | None = None


@dataclass
class ChatChunk:
    content: str = ""
    thinking: str = ""
    done: bool = False
    stats: dict[str, Any] | None = None


@dataclass
class ModelInfo:
    name: str
    size_bytes: int
    parameter_size: str | None = None
    quantization: str | None = None
    family: str | None = None
    modified_at: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class AIProvider(ABC):
    name: str = "provider"

    @abstractmethod
    def status(self) -> dict:
        """``{"reachable": bool, "version": str | None, ...}``. Never raises."""

    @abstractmethod
    def list_models(self) -> list[ModelInfo]: ...

    @abstractmethod
    def model_details(self, model: str) -> dict:
        """``{"capabilities": [...], "context_length": int | None, ...}``"""

    @abstractmethod
    def running_models(self) -> list[dict]:
        """Models currently loaded in memory: ``[{"name", "size_bytes", "expires_at"}]``."""

    @abstractmethod
    def chat_stream(
        self, model: str, messages: list[ChatMessage], options: GenerationOptions
    ) -> AsyncIterator[ChatChunk]:
        """Stream a reply. The final chunk has ``done=True`` and stats."""

    async def complete(self, model: str, messages: list[ChatMessage], options: GenerationOptions) -> str:
        parts = [c.content async for c in self.chat_stream(model, messages, options)]
        return "".join(parts).strip()

    @abstractmethod
    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        """One embedding vector per input text."""

    @abstractmethod
    def pull_model(self, model: str) -> Iterator[dict]:
        """Download a model, yielding ``{"status", "completed", "total"}`` progress."""

    @abstractmethod
    def delete_model(self, model: str) -> None: ...

    @abstractmethod
    def unload_model(self, model: str) -> None: ...
