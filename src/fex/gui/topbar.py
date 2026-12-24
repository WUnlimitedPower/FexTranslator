"""Top bar showing the active page title and the local-only status."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from fex.gui.widgets import Badge, label


class TopBar(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setFixedHeight(78)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(28, 13, 28, 12)
        layout.setSpacing(14)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        self.title_label = label("", "page_title")
        self.subtitle_label = label("", "page_subtitle")
        text_column.addWidget(self.title_label)
        text_column.addWidget(self.subtitle_label)
        layout.addLayout(text_column, 1)
        self.offline_badge = Badge("Offline · local", "success")
        self.offline_badge.setToolTip("All translation and analysis runs on this machine.")
        layout.addWidget(self.offline_badge, 0)

    def set_page(self, title: str, subtitle: str = "") -> None:
        self.title_label.setText(str(title or ""))
        self.subtitle_label.setText(str(subtitle or ""))
        self.subtitle_label.setVisible(bool(str(subtitle or "").strip()))
