"""Global, application-level theme state shared by widgets.

A single :class:`QApplication` has one stylesheet and palette, so the active
token set is process-wide.  :class:`ThemeBus` lets custom-painted widgets in
every page refresh themselves when the theme changes.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from .qss import build_qss
from .tokens import DEFAULT_ACCENT, Tokens, build_tokens, font_sizes, valid_hex

_active_tokens: Tokens = build_tokens("dark", DEFAULT_ACCENT)
_active_font_scale: float = 1.0
_active_mode_setting: str = "dark"


class ThemeBus(QObject):
    """Emits the new token set whenever :func:`apply_theme` runs."""

    changed = Signal(object)


theme_bus = ThemeBus()


def current_tokens() -> Tokens:
    return _active_tokens


def current_font_scale() -> float:
    return _active_font_scale


def current_font_sizes() -> dict[str, int]:
    return font_sizes(_active_font_scale)


def detect_system_mode() -> str:
    """Best-effort follow-system detection (Qt 6.5+ colour scheme, else palette)."""
    app = QApplication.instance()
    try:
        hints = app.styleHints() if app is not None else None
        scheme = hints.colorScheme() if hints is not None and hasattr(hints, "colorScheme") else None
        if scheme is not None:
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
            if scheme == Qt.ColorScheme.Light:
                return "light"
    except Exception:
        pass
    try:
        colour = app.palette().color(QPalette.ColorRole.Window) if app is not None else None
        if colour is not None and colour.lightness() < 128:
            return "dark"
    except Exception:
        pass
    # The product's signature look is dark; use it when the platform is silent.
    return "dark"


def resolve_mode(setting: str) -> str:
    value = str(setting or "system").strip().lower()
    if value == "light":
        return "light"
    if value == "dark":
        return "dark"
    return detect_system_mode()


def _palette(tokens: Tokens) -> QPalette:
    palette = QPalette()
    role = QPalette.ColorRole
    c = lambda hexv: QColor(hexv)  # noqa: E731
    palette.setColor(role.Window, c(tokens.bg))
    palette.setColor(role.WindowText, c(tokens.text))
    palette.setColor(role.Base, c(tokens.input_bg))
    palette.setColor(role.AlternateBase, c(tokens.surface2))
    palette.setColor(role.Text, c(tokens.text))
    palette.setColor(role.PlaceholderText, c(tokens.faint))
    palette.setColor(role.Button, c(tokens.surface2))
    palette.setColor(role.ButtonText, c(tokens.text))
    palette.setColor(role.BrightText, c("#ffffff"))
    palette.setColor(role.Highlight, c(tokens.accent))
    palette.setColor(role.HighlightedText, c(tokens.on_accent))
    palette.setColor(role.ToolTipBase, c(tokens.surface2))
    palette.setColor(role.ToolTipText, c(tokens.text))
    palette.setColor(role.Link, c(tokens.accent_text))
    palette.setColor(role.LinkVisited, c(tokens.accent_text))
    palette.setColor(role.Mid, c(tokens.border_strong))
    palette.setColor(role.Dark, c(tokens.border_strong))
    palette.setColor(role.Light, c(tokens.surface3))
    for group in (QPalette.ColorGroup.Disabled,):
        palette.setColor(group, role.Text, c(tokens.faint))
        palette.setColor(group, role.ButtonText, c(tokens.faint))
        palette.setColor(group, role.WindowText, c(tokens.faint))
    return palette


def apply_theme(app: QApplication, mode: str = "dark", accent: str = DEFAULT_ACCENT, font_scale: float = 1.0) -> Tokens:
    """Apply tokens globally: palette + stylesheet + bus notification."""
    global _active_tokens, _active_font_scale
    accent = valid_hex(accent)
    try:
        _active_font_scale = min(1.4, max(0.85, float(font_scale)))
    except (TypeError, ValueError):
        _active_font_scale = 1.0
    tokens = build_tokens("light" if mode == "light" else "dark", accent)
    app.setPalette(_palette(tokens))
    app.setStyleSheet(build_qss(tokens, _active_font_scale))
    _active_tokens = tokens
    theme_bus.changed.emit(tokens)
    return tokens
