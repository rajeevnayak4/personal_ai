#!/usr/bin/env bash
# One-time setup: Python 3.12 backend environment + desktop npm packages.
# Needs: uv (https://docs.astral.sh/uv/) and Node.js 20+. No Homebrew required.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
command -v uv >/dev/null   || { echo "uv not found. Install: curl -LsSf https://astral.sh/uv/install.sh | sh"; exit 1; }
command -v npm >/dev/null  || { echo "Node.js/npm not found. Install Node 20+ from https://nodejs.org"; exit 1; }
echo "==> Backend (Python 3.12 via uv)"
(cd "$ROOT/backend" && uv python install 3.12 && uv sync)
echo "==> Desktop (npm)"
(cd "$ROOT/desktop" && npm install)
if ! [ -x "$HOME/.local/share/ollama/ollama" ] && ! command -v ollama >/dev/null; then
  echo "Ollama (the local AI engine) is not installed. Install it with: scripts/install-ollama.sh"
fi
echo "Done. Run: scripts/dev.sh   (or: cd desktop && npm start)"
