# Compatibility Report

Inspected on 2026-12-24 on the target machine.

## Hardware and OS

| Item | Value | Implication |
|---|---|---|
| CPU | Intel Core i5-8259U @ 2.30 GHz, 4 cores / 8 threads, x86_64 | CPU-only inference. Supports AVX2, FMA, F16C, which llama.cpp/Ollama use for fast CPU inference. |
| GPU | Intel Iris Plus 655 (1.5 GB shared) | Not usable for LLM acceleration. Plan for CPU inference. |
| RAM | 16 GB (about 6–7 GB free during normal use) | Comfortable for 3–4B models; 7–8B models at 4-bit work but are slow. Load one chat model at a time. |
| macOS | 15.8.3 (Sequoia), build 24H241 | Supported by Electron 45 and current Ollama builds. |
| Disk | 398 GB free | No constraint. Each model needs about 2–5 GB. |

## Installed tooling

| Tool | Status | Decision |
|---|---|---|
| Homebrew | **Not installed** | Not needed. Nothing in the project depends on it. |
| Python | 3.14.10 (system framework), 3.15 (uv) | **Backend pinned to Python 3.12** (installed via uv into `backend/.venv`). PyTorch, which later phases may need for local speech models, stopped publishing Intel-Mac wheels after 2.2.x, and those only support Python ≤ 3.12. |
| uv | 0.13.13 | Manages the Python version and dependencies. |
| Node.js / npm | 22.23 / 10.9 | Used for Electron 45, Vite 8, React 19, TypeScript 7. |
| Git | 2.39.5 (Apple) | Available. |
| SQLite | 3.43 (system); Python's bundled sqlite3 | Supports WAL, FTS5 and JSON, which later phases use. |
| Xcode CLT | Installed | Enough for native npm/pip builds if one is ever needed. |
| Ollama | **Not installed** | Installed in Phase 2 from the official macOS download (no Homebrew). |
| Tesseract (OCR), ffmpeg | Not installed | Needed in Phases 4 and 7. They'll be installed then, without Homebrew. |

## Model recommendations for this Mac (for Phase 2+)

Rough CPU-only speeds for a 4-bit model on an i5-8259U:

| Role | Size class | Expected speed | Notes |
|---|---|---|---|
| Everyday chat (default) | 3–4B parameters, Q4 (≈2–3 GB RAM) | ≈8–15 tokens/s | Responsive enough for streaming chat. |
| Higher-quality answers | 7–8B, Q4 (≈5 GB RAM) | ≈3–6 tokens/s | Use when quality matters more than speed. |
| Coding | 3–7B coder model, Q4 | as above | Load it in place of the chat model, not alongside it. |
| Embeddings | Small embedding model (≈100–300 MB) | fast | Can stay loaded next to a chat model. |
| 13B+ | — | <2 tokens/s, memory pressure | Not recommended. |

In Phase 2 the app will list the models Ollama actually offers at that point and recommend them from measured free RAM. It won't rely on a hardcoded list.

## Risks and how they are handled

- **Slow inference on CPU**: stream every response, default to a small model, load only one large model at a time, and show resource use in the UI.
- **Python wheel availability on Intel macOS**: Python is pinned to 3.12. Embeddings will go through Ollama instead of PyTorch, so the core features don't need torch at all.
- **Intel support ending upstream** (Electron, Ollama): versions are pinned in lockfiles (`desktop/package-lock.json`, `backend/uv.lock`), so a working setup stays reproducible.
