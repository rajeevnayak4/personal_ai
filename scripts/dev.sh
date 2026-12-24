#!/usr/bin/env bash
# Development mode: Vite dev server with hot reload + Electron (starts the backend itself).
set -euo pipefail
cd "$(dirname "$0")/../desktop" && npm run dev
