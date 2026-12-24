#!/usr/bin/env bash
# Build a self-contained Linux bundle (PyInstaller one-dir) + tar.gz.
# No root privileges are required. The LocalTranslate Flatpak remains an
# external system dependency (it is the primary translation engine).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
    echo "Create the venv first: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2
    exit 1
fi
if ! "$PY" -c 'import PyInstaller' >/dev/null 2>&1; then
    echo "Installing PyInstaller into .venv (build-only dependency)…"
    "$PY" -m pip install 'pyinstaller>=6.6' >/tmp/fex-pyinstaller-install.log 2>&1 || {
        echo "PyInstaller install failed; see /tmp/fex-pyinstaller-install.log" >&2
        exit 1
    }
fi
# Icon fallback (the GUI owns resources/icons; packaging has a fallback).
ICON="$ROOT/resources/icons/fex-256.png"
if [ ! -f "$ICON" ]; then ICON="$ROOT/packaging/icons/fex-256.png"; fi
if [ ! -f "$ROOT/resources/icons/fex.png" ] && [ -f "$ROOT/packaging/icons/fex-512.png" ]; then
    mkdir -p "$ROOT/resources/icons"
    cp -f "$ROOT/packaging/icons/fex-512.png" "$ROOT/resources/icons/fex.png"
fi
# Clean previous output for this app only.
if [ -d "$ROOT/dist/FexTranslator" ]; then rm -rf "$ROOT/dist/FexTranslator"; fi
if [ -d "$ROOT/build/FexTranslator" ]; then rm -rf "$ROOT/build/FexTranslator"; fi
"$PY" -m PyInstaller \
    --noconfirm --clean --onedir --windowed \
    --name FexTranslator \
    --icon "$ICON" \
    --paths "$ROOT/src" \
    --add-data "$ROOT/resources:resources" \
    --add-data "$ROOT/scripts:scripts" \
    --add-data "$ROOT/tgbridge:tgbridge" \
    --collect-submodules fex \
    --collect-submodules tgbridge \
    --collect-submodules uvicorn \
    --hidden-import fex.cli.main \
    --hidden-import fex.gui.app \
    --hidden-import fex.api.server \
    --hidden-import fex.documents.api \
    --hidden-import fex.integrations.pbridge \
    --exclude-module PySide6.QtWebEngineCore \
    --exclude-module PySide6.QtWebEngineWidgets \
    --exclude-module PySide6.QtWebEngineQuick \
    --exclude-module PySide6.QtWebChannel \
    --exclude-module PySide6.QtPdf \
    --exclude-module PySide6.QtPdfWidgets \
    --exclude-module PySide6.Qt3DCore \
    --exclude-module PySide6.Qt3DRender \
    --exclude-module PySide6.Qt3DInput \
    --exclude-module PySide6.Qt3DLogic \
    --exclude-module PySide6.Qt3DAnimation \
    --exclude-module PySide6.Qt3DExtras \
    --exclude-module PySide6.QtMultimedia \
    --exclude-module PySide6.QtMultimediaWidgets \
    --exclude-module PySide6.QtQuick \
    --exclude-module PySide6.QtQuickWidgets \
    --exclude-module PySide6.QtQml \
    --exclude-module PySide6.QtBluetooth \
    --exclude-module PySide6.QtNfc \
    --exclude-module PySide6.QtPositioning \
    --exclude-module PySide6.QtSerialPort \
    --exclude-module PySide6.QtSensors \
    --exclude-module PySide6.QtWebSockets \
    --exclude-module PySide6.QtSql \
    --exclude-module PySide6.QtTest \
    --exclude-module PySide6.QtDesigner \
    --exclude-module PySide6.QtHelp \
    --distpath "$ROOT/dist" --workpath "$ROOT/build" --specpath "$ROOT/build" \
    "$ROOT/packaging/fex-entry.py"
[ -x "$ROOT/dist/FexTranslator/FexTranslator" ] || { echo "Build did not produce dist/FexTranslator/FexTranslator" >&2; exit 1; }
ln -sfn FexTranslator "$ROOT/dist/FexTranslator/fex"
# A quick non-GUI smoke check: the CLI should report its version/help.
if "$ROOT/dist/FexTranslator/fex" --help >/tmp/fex-bundle-cli-help.txt 2>&1; then
    echo "✓ Bundle CLI responds: $(head -1 /tmp/fex-bundle-cli-help.txt)"
else
    echo "⚠ Bundle CLI smoke check failed; inspect /tmp/fex-bundle-cli-help.txt" >&2
fi
VERSION="$("$PY" -c 'import sys; sys.path.insert(0,"src"); from fex.version import APP_VERSION; print(APP_VERSION)' 2>/dev/null || echo 1.0.0)"
tar -C "$ROOT/dist" -czf "$ROOT/dist/fex-translator-${VERSION}-linux-x64.tar.gz" FexTranslator
echo "✓ Bundle: $ROOT/dist/FexTranslator/FexTranslator"
echo "✓ Archive: $ROOT/dist/fex-translator-${VERSION}-linux-x64.tar.gz"
echo "  Launch with: $ROOT/dist/FexTranslator/FexTranslator"
echo "  CLI via:      $ROOT/dist/FexTranslator/fex --help"
