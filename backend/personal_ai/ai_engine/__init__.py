"""Local AI engine: provider interface, Ollama provider, runtime and model management."""

from .base import (
    AIProvider, ChatChunk, ChatMessage, GenerationOptions, ModelInfo, ProviderError, ProviderUnavailable,
)
from .ollama import OllamaProvider, is_cloud_model

__all__ = [
    "AIProvider", "ChatChunk", "ChatMessage", "GenerationOptions", "ModelInfo",
    "ProviderError", "ProviderUnavailable", "OllamaProvider", "is_cloud_model",
]
