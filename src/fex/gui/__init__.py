"""Fex Translator desktop UI (PySide6 / Qt Widgets, no WebEngine).

The public entry points are :func:`fex.gui.app.main` and
:class:`fex.gui.main_window.MainWindow`.  Importing this package is cheap: Qt
widgets are only imported when the GUI itself is used.
"""

from __future__ import annotations

__all__ = ["MainWindow", "main"]


def __getattr__(name: str):  # pragma: no cover - convenience lazy import
    if name == "MainWindow":
        from fex.gui.main_window import MainWindow

        return MainWindow
    if name == "main":
        from fex.gui.app import main

        return main
    raise AttributeError(name)
