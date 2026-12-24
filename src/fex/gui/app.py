"""Entry point for the Fex Translator desktop application.

``fex.gui.app.main()`` is the console-script target ``fex-gui``.  The real
service is constructed here, so importing this module never touches the
engine, storage or language stack until the window is actually launched.
"""

from __future__ import annotations

import sys
from typing import Any, Sequence

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from fex.gui import icons
from fex.gui.fonts import apply_application_font, ensure_fonts
from fex.gui.main_window import MainWindow
from fex.version import APP_NAME, APP_VERSION, CREATOR, DESCRIPTION

__all__ = ["create_application", "main", "MainWindow"]


def create_application(argv: Sequence[str] | None = None) -> QApplication:
    """Create (or return) the shared QApplication with fonts and identity set."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(list(argv) if argv is not None else list(sys.argv))
    QCoreApplication.setApplicationName(APP_NAME)
    QGuiApplication.setApplicationDisplayName(APP_NAME)
    QCoreApplication.setOrganizationName(CREATOR)
    QCoreApplication.setApplicationVersion(APP_VERSION)
    try:
        # Fusion keeps the custom stylesheet predictable on Linux Mint / XFCE
        # and gives file dialogs a readable, consistent base style.
        app.setStyle("Fusion")
    except Exception:
        pass
    ensure_fonts()
    apply_application_font(app, 1.0)
    app.setWindowIcon(icons.app_icon())
    return app


def build_main_window(service: Any) -> MainWindow:
    return MainWindow(service)


def main(argv: Sequence[str] | None = None, *, service: Any | None = None) -> int:
    """Launch Fex Translator and return the Qt exit code.

    ``service`` is an optional injection point for tests and the screenshot
    harness; the shipped entry point calls this with no arguments.
    """
    app = create_application(argv)
    if service is None:
        try:
            from fex.app.service import FexService

            service = FexService()
        except Exception as exc:  # noqa: BLE001 - show a readable startup error
            QMessageBox.critical(
                None,
                APP_NAME,
                "Fex Translator could not start.\n\n"
                f"{type(exc).__name__}: {exc}\n\n"
                "Make sure the application's dependencies are installed, then try again.",
            )
            return 1
    window = MainWindow(service)
    window.show()
    try:
        app.aboutToQuit.connect(service.shutdown)
    except Exception:
        pass
    try:
        code = app.exec()
    finally:
        try:
            window.shutdown()
        except Exception:
            pass
        try:
            service.shutdown()
        except Exception:
            pass
    return int(code)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
