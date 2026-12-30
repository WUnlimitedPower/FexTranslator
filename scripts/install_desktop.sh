#!/usr/bin/env bash
# Install a per-user Fex Translator desktop launcher and icon (no root needed).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="auto"
for arg in "$@"; do
    case "$arg" in
        --source) MODE="source" ;;
        --bundle) MODE="bundle" ;;
        -h|--help)
            echo "Usage: scripts/install_desktop.sh [--source|--bundle]"
            exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done
BUNDLE="$ROOT/dist/FexTranslator/FexTranslator"
if [ "$MODE" = "auto" ]; then
    if [ -x "$BUNDLE" ]; then MODE="bundle"; else MODE="source"; fi
fi
if [ "$MODE" = "bundle" ]; then
    if [ ! -x "$BUNDLE" ]; then
        echo "Bundle not found: $BUNDLE" >&2
        echo "Build it first with: scripts/build_app.sh" >&2
        exit 1
    fi
    EXEC="$BUNDLE"
else
    EXEC="$ROOT/run.sh"
fi
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor"
mkdir -p "$APPS" "$ICONS/scalable/apps"
ICON_SRC=""
for candidate in "$ROOT/resources/icons/fex-256.png" "$ROOT/packaging/icons/fex-256.png"; do
    if [ -f "$candidate" ]; then ICON_SRC="$candidate"; break; fi
done
if [ -z "$ICON_SRC" ]; then
    echo "No icon found (resources/icons/fex-256.png or packaging/icons/fex-256.png)" >&2
    exit 1
fi
# Install every generated size so launchers, taskbar/panel and tab switchers
# can pick the crisp native PNG instead of downscaling a single bitmap.
for size in 16 24 32 48 64 128 256 512; do
    src=""
    for candidate in "$ROOT/resources/icons/fex-${size}.png" "$ROOT/packaging/icons/fex-${size}.png"; do
        if [ -f "$candidate" ]; then src="$candidate"; break; fi
    done
    if [ -n "$src" ]; then
        mkdir -p "$ICONS/${size}x${size}/apps"
        cp -f "$src" "$ICONS/${size}x${size}/apps/fex-translator.png"
    fi
done
SVG_SRC=""
for candidate in "$ROOT/resources/icons/fex.svg" "$ROOT/packaging/fex-icon.svg"; do
    if [ -f "$candidate" ]; then SVG_SRC="$candidate"; break; fi
done
if [ -n "$SVG_SRC" ]; then cp -f "$SVG_SRC" "$ICONS/scalable/apps/fex-translator.svg"; fi
TMP="$(mktemp)"
sed "s|@EXEC@|$EXEC|g" "$ROOT/packaging/fex-translator.desktop.in" > "$TMP"
install -m 644 "$TMP" "$APPS/fex-translator.desktop"
DESKTOP_DIR="${XDG_DESKTOP_DIR:-}"
if [ -z "$DESKTOP_DIR" ]; then DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"; fi
if [ -z "$DESKTOP_DIR" ]; then DESKTOP_DIR="$HOME/Desktop"; fi
if [ -d "$DESKTOP_DIR" ]; then
    DESKTOP_FILE="$DESKTOP_DIR/Fex Translator.desktop"
    sed "s|@EXEC@|$EXEC|g" "$ROOT/packaging/fex-translator.desktop.in" > "$DESKTOP_FILE"
    # A desktop shortcut needs an absolute icon path (unlike the themed menu entry).
    sed -i "s|^Icon=.*|Icon=$ICONS/256x256/apps/fex-translator.png|" "$DESKTOP_FILE"
    chmod 755 "$DESKTOP_FILE"
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_FILE" metadata::trusted true >/dev/null 2>&1 || true
    fi
    echo "✓ Installed desktop shortcut: $DESKTOP_FILE"
fi
rm -f "$TMP"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS" >/dev/null 2>&1 || true
fi
echo "✓ Installed desktop launcher: $APPS/fex-translator.desktop"
echo "  Exec: $EXEC"
echo "  Icons: $ICONS/{16..512}x{16..512}/apps/fex-translator.png (+ scalable)"
echo "  If the menu entry does not appear immediately, log out/in or run: xfce4-panel --restart"
