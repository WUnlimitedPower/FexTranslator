#!/usr/bin/env bash
# Make the source-checkout CLI available on PATH for this user (no root needed).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="$HOME/.local/bin"
mkdir -p "$BIN"
ln -sfn "$ROOT/fex" "$BIN/fex"
ln -sfn "$ROOT/run.sh" "$BIN/fex-gui"
echo "✓ Installed: $BIN/fex -> $ROOT/fex"
echo "✓ Installed: $BIN/fex-gui -> $ROOT/run.sh"
echo "  Ensure ~/.local/bin is on PATH (it usually is on Linux Mint)."
