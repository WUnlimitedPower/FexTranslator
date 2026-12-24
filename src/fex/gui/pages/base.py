"""Shared page scaffolding (header metadata, scrolling, host notifications)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget


class BasePage(QWidget):
    page_key = ""
    title = "Page"
    subtitle = ""

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.service = service
        self.host = host
        self.last_notification: tuple[str, str] | None = None

    # ------------------------------------------------------------------ host
    def notify(self, message: str, kind: str = "info") -> None:
        self.last_notification = (str(message), str(kind))
        handler = getattr(self.host, "notify", None)
        if callable(handler):
            try:
                handler(str(message), str(kind))
            except Exception:
                pass

    def navigate(self, page_key: str) -> None:
        handler = getattr(self.host, "navigate", None)
        if callable(handler):
            handler(str(page_key))

    # ------------------------------------------------------------- lifecycle
    def on_show(self) -> None:
        """Called by the main window whenever the page becomes current."""

    def on_hide(self) -> None:
        """Called by the main window when leaving the page."""

    def refresh_engine_info(self, info: dict[str, Any]) -> None:
        """Called by the main window with the latest active-engine snapshot."""

    def shutdown(self) -> None:
        """Called before the window closes; pages stop timers/workers here."""

    def action_button(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - convenience
        from fex.gui.widgets import FexButton

        return FexButton(*args, **kwargs)


class ScrollPage(BasePage):
    """A page whose content lives inside a transparent, borderless scroll area."""

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("PageScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body_widget = QWidget()
        self.body_widget.setObjectName("ScrollBody")
        self.content = QVBoxLayout(self.body_widget)
        self.content.setContentsMargins(0, 0, 8, 14)
        self.content.setSpacing(16)
        self.scroll.setWidget(self.body_widget)
        outer.addWidget(self.scroll)
