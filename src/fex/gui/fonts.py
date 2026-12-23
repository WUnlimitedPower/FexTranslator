"""Vazirmatn font loading for the Fex desktop UI."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from fex.core.paths import AppPaths, resource_dir

_FONT_FILES = (
    "Vazirmatn-Regular.ttf",
    "Vazirmatn-Medium.ttf",
    "Vazirmatn-SemiBold.ttf",
    "Vazirmatn-Bold.ttf",
)
_loaded = False
_family = "Vazirmatn"


def fonts_directory() -> Path:
    return resource_dir() / "fonts"


def ensure_fonts() -> str:
    """Register the bundled Vazirmatn faces once; return the family name."""
    global _loaded, _family
    if _loaded:
        return _family
    directory = fonts_directory()
    loaded: list[str] = []
    for name in _FONT_FILES:
        path = directory / name
        if path.is_file():
            font_id = QFontDatabase.addApplicationFont(str(path))
            if font_id >= 0:
                loaded.extend(QFontDatabase.applicationFontFamilies(font_id))
    if loaded:
        # Prefer the plain family name so weights resolve through the loaded faces.
        _family = "Vazirmatn" if "Vazirmatn" in loaded else loaded[0]
    _loaded = True
    return _family


def font_family() -> str:
    return ensure_fonts()


def make_font(px: int, weight: QFont.Weight | int = QFont.Weight.Normal) -> QFont:
    font = QFont(font_family())
    font.setPixelSize(max(8, int(px)))
    try:
        font.setWeight(QFont.Weight(weight))
    except Exception:
        font.setBold(int(weight) >= int(QFont.Weight.DemiBold))
    return font


def apply_application_font(app: QApplication | None = None, scale: float = 1.0) -> QFont:
    """Set the default UI font (family + scaled point size)."""
    app = app or QApplication.instance()
    family = ensure_fonts()
    font = QFont(family)
    try:
        font.setPointSizeF(10.0 * min(1.4, max(0.85, float(scale))))
    except (TypeError, ValueError):
        font.setPointSizeF(10.0)
    if app is not None:
        app.setFont(font)
    return font


def app_icon_paths() -> list[Path]:
    paths = AppPaths.default()
    icons = paths.resource_dir / "icons"
    return [icons / "fex-256.png", icons / "fex-64.png"]
