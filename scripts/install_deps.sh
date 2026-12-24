#!/usr/bin/env bash
# Set up the per-user development/runtime environment for Fex Translator.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Creating .venv (Python 3.11+ required)…"
    python3 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/python" -m pip install --upgrade pip setuptools wheel >/tmp/fex-pip-upgrade.log 2>&1 || true
"$ROOT/.venv/bin/pip" install -e '.[dev]'
echo "✓ Python dependencies installed in $ROOT/.venv"
if command -v flatpak >/dev/null 2>&1; then
    if flatpak info dev.ters.LocalTranslate >/dev/null 2>&1; then
        echo "✓ LocalTranslate Flatpak is installed (primary engine)."
    else
        echo "⚠ LocalTranslate Flatpak (dev.ters.LocalTranslate) is not installed."
        echo "  Install it once with: flatpak install flathub dev.ters.LocalTranslate"
        echo "  Fex also has an optional Argos Translate adapter (extra pip package)."
    fi
else
    echo "⚠ flatpak was not found. The primary engine requires LocalTranslate Flatpak."
fi
echo "Next: ./run.sh  (GUI)  or  ./fex --help  (CLI)"
