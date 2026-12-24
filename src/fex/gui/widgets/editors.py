"""Text editors with correct English LTR / Persian RTL shaping."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextOption
from PySide6.QtWidgets import QSizePolicy, QTextEdit, QWidget

from fex.gui.fonts import make_font
from fex.gui.themes.state import current_font_sizes, theme_bus


class FexTextEdit(QTextEdit):
    """Plain-text editor with Vazirmatn fonts and explicit bidi direction.

    Qt's text engine (HarfBuzz) shapes Persian correctly as long as the widget
    has the right layout direction; the document's default text option is set
    explicitly so programmatically inserted text keeps its alignment.
    """

    def __init__(
        self,
        *,
        persian: bool = False,
        placeholder: str = "",
        object_name: str = "",
        min_height: int = 160,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.persian = bool(persian)
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setUndoRedoEnabled(True)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(int(min_height))
        if object_name:
            self.setObjectName(object_name)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self._apply_direction()
        self.refresh_font()
        theme_bus.changed.connect(self._on_theme)

    def _apply_direction(self) -> None:
        direction = Qt.LayoutDirection.RightToLeft if self.persian else Qt.LayoutDirection.LeftToRight
        alignment = Qt.AlignmentFlag.AlignRight if self.persian else Qt.AlignmentFlag.AlignLeft
        self.setLayoutDirection(direction)
        self.setAlignment(alignment)
        option = self.document().defaultTextOption()
        option.setTextDirection(direction)
        option.setAlignment(alignment)
        self.document().setDefaultTextOption(option)

    def refresh_font(self) -> None:
        sizes = current_font_sizes()
        pixel = sizes.get("editor_fa" if self.persian else "editor", 14)
        font = make_font(pixel, weight=QFont.Weight.Normal)
        self.setFont(font)
        try:
            self.document().setDefaultFont(font)
        except Exception:
            pass

    def _on_theme(self, *_: Any) -> None:
        try:
            self.refresh_font()
            self.update()
        except RuntimeError:
            pass

    def set_persian_text(self, text: str) -> None:
        """Replace the text and re-assert the right-to-left base direction."""
        self.setPlainText(str(text or ""))
        self._apply_direction()

    def set_ltr_text(self, text: str) -> None:
        self.setPlainText(str(text or ""))
        self._apply_direction()
