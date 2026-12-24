"""Curated local models and RAM-based recommendations.

Names and download sizes were checked against the Ollama registry on
2026-12-24. Any other model name can still be downloaded by name.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

GB = 1_000_000_000


@dataclass(frozen=True)
class CatalogModel:
    name: str
    role: str  # chat | coding | vision | embedding
    download_gb: float
    summary: str
    vision: bool = False

    @property
    def est_ram_gb(self) -> float:
        # Weights plus KV cache and runtime overhead at a 4k context.
        return round(self.download_gb * 1.2 + (0.2 if self.role == "embedding" else 0.8), 1)


CATALOG: tuple[CatalogModel, ...] = (
    CatalogModel("llama3.2:3b", "chat", 2.02, "Fast everyday chat. Good default for CPU-only Macs."),
    CatalogModel("qwen3:4b-instruct", "chat", 2.50, "Stronger reasoning and writing; a little slower."),
    CatalogModel("phi4-mini:3.8b", "chat", 2.49, "Compact model good at maths and reasoning."),
    CatalogModel("granite4:micro", "chat", 2.10, "Concise, reliable answers; good at following instructions."),
    CatalogModel("llama3.2:1b", "chat", 1.32, "Very fast, basic quality. For quick drafts."),
    CatalogModel("gemma3:4b", "vision", 3.35, "Understands images as well as text.", vision=True),
    CatalogModel("qwen3-vl:4b", "vision", 3.34, "Image understanding, including text in images.", vision=True),
    CatalogModel("llama3.1:8b", "chat", 4.92, "Higher quality, noticeably slower on CPU."),
    CatalogModel("qwen3:8b", "chat", 5.23, "Higher quality reasoning, slow on CPU."),
    CatalogModel("qwen2.5-coder:3b", "coding", 1.93, "Code generation and explanation; fast."),
    CatalogModel("qwen2.5-coder:7b", "coding", 4.68, "Better code quality; slow on CPU."),
    CatalogModel("nomic-embed-text", "embedding", 0.27, "Text embeddings for memory and search (Phase 3)."),
    CatalogModel("embeddinggemma", "embedding", 0.62, "Multilingual embeddings for memory and search."),
)


def fit_for(est_ram_gb: float, total_ram_gb: float) -> str:
    """good: comfortable alongside normal use; heavy: works but slow and
    memory-hungry; too_large: likely to cause swapping."""
    if est_ram_gb <= total_ram_gb * 0.35:
        return "good"
    if est_ram_gb <= total_ram_gb * 0.6:
        return "heavy"
    return "too_large"


def recommendations(total_ram_bytes: int, installed: set[str]) -> list[dict]:
    total_gb = total_ram_bytes / GB
    out = []
    for m in CATALOG:
        out.append({
            **asdict(m),
            "est_ram_gb": m.est_ram_gb,
            "fit": fit_for(m.est_ram_gb, total_gb),
            "installed": m.name in installed or (":" not in m.name and f"{m.name}:latest" in installed),
            "recommended": m.name in ("llama3.2:3b", "nomic-embed-text") or (m.vision and m.name == "gemma3:4b"),
        })
    return out
