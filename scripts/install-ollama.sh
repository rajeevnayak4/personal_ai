#!/usr/bin/env bash
# Installs the official Ollama CLI (no admin rights, no Homebrew, no menu-bar app)
# into ~/.local/share/ollama, verifying the download's SHA-256 against GitHub's
# published digest, and disables Ollama's cloud features.
# Usage: scripts/install-ollama.sh [version]   (default: latest release)
set -euo pipefail
VERSION="${1:-latest}"
DEST="$HOME/.local/share/ollama"
API="https://api.github.com/repos/ollama/ollama/releases/${VERSION/#latest/latest}"
[ "$VERSION" != "latest" ] && API="https://api.github.com/repos/ollama/ollama/releases/tags/$VERSION"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
echo "==> Looking up Ollama release ($VERSION)"
read -r URL DIGEST TAG < <(curl -fsSL "$API" | /usr/bin/python3 -c '
import json, sys
d = json.load(sys.stdin)
a = next(a for a in d["assets"] if a["name"] == "ollama-darwin.tgz")
print(a["browser_download_url"], (a.get("digest") or "").removeprefix("sha256:"), d["tag_name"])')
[ -n "$DIGEST" ] || { echo "No checksum published for this release; refusing to install."; exit 1; }

echo "==> Downloading $TAG"
curl -fL --progress-bar -o "$TMP/ollama.tgz" "$URL"
ACTUAL="$(shasum -a 256 "$TMP/ollama.tgz" | awk '{print $1}')"
[ "$ACTUAL" = "$DIGEST" ] || { echo "Checksum mismatch (expected $DIGEST, got $ACTUAL)"; exit 1; }
echo "    checksum OK"

mkdir -p "$DEST"
tar -xzf "$TMP/ollama.tgz" -C "$DEST"
xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true

mkdir -p "$HOME/.ollama"
if [ ! -f "$HOME/.ollama/server.json" ]; then
  echo '{"disable_ollama_cloud": true}' > "$HOME/.ollama/server.json"
fi
echo "==> Installed $("$DEST/ollama" --version 2>&1 | tail -1 | sed 's/Warning: client version is //') to $DEST"
echo "    Cloud features disabled. My Personal AI starts Ollama automatically."
