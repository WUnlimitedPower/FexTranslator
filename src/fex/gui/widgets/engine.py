"""Engine status chip shared by the top bar and the Translator page."""

from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from fex.gui.fonts import make_font
from fex.gui.themes.state import current_font_sizes, current_tokens
from fex.gui.widgets.base import watch_theme

_STATE_COLOURS = {
    "ready": "success",
    "idle": "info",
    "busy": "warning",
    "error": "danger",
    "unavailable": "danger",
    "unknown": "faint",
}


def _normalise_state(info: Mapping[str, Any]) -> str:
    state = str(info.get("state") or "").strip().lower()
    if state and state != "unknown":
        return state
    available = info.get("available")
    if available is False:
        return "unavailable"
    if info.get("ready"):
        return "ready"
    if bool(info.get("model_loaded")):
        return "busy"
    if available:
        return "idle"
    return "unknown"


class EngineChip(QWidget):
    """Pill showing the active engine and its state (no fake metrics)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name = "Checking…"
        self._state = "unknown"
        self._info: dict[str, Any] = {}
        self._hover = 0.0
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setToolTip("Engine status")
        watch_theme(self)

    def set_info(self, info: Mapping[str, Any] | None) -> None:
        data = dict(info or {})
        self._info = data
        self._name = str(data.get("display_name") or data.get("name") or "No engine")
        self._state = _normalise_state(data)
        tooltip_lines = [self._name, f"State: {self._state}"]
        model = data.get("model_name")
        if model:
            tooltip_lines.append(f"Model: {model}")
        backend = data.get("backend")
        if backend:
            tooltip_lines.append(f"Backend: {backend}")
        if data.get("error"):
            tooltip_lines.append(f"Error: {data['error']}")
        self.setToolTip("\n".join(tooltip_lines))
        self.setAccessibleName(f"Engine {self._name}, {self._state}")
        self.updateGeometry()
        self.update()

    def set_engine(self, info: Mapping[str, Any] | None) -> None:
        self.set_info(info)

    def text(self) -> str:
        return f"{self._name} · {self._state}"

    def engine_name(self) -> str:
        return self._name

    def state(self) -> str:
        return self._state

    def _font(self):
        return make_font(max(11, current_font_sizes().get("caption", 11)))

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetricsF(self._font())
        width = 14 + 8 + 7 + metrics.horizontalAdvance(self._name) + 10 + metrics.horizontalAdvance(self._state) + 14
        return QSize(int(width), 32)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(QColor(tokens.surface2))
        painter.setPen(QPen(QColor(tokens.border), 1.0))
        painter.drawRoundedRect(rect, 16.0, 16.0)
        colour_name = _STATE_COLOURS.get(self._state, "faint")
        dot_colour = QColor(getattr(tokens, colour_name, tokens.faint))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_colour)
        painter.drawEllipse(QRectF(rect.left() + 13.0, rect.center().y() - 3.5, 7.0, 7.0))
        font = self._font()
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        x = rect.left() + 13.0 + 7.0 + 6.0
        painter.setPen(QColor(tokens.text))
        painter.drawText(
            QRectF(x, rect.top(), metrics.horizontalAdvance(self._name) + 2, rect.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self._name,
        )
        x += metrics.horizontalAdvance(self._name) + 10.0
        state_colour = QColor(
            getattr(tokens, _STATE_COLOURS.get(self._state, "faint"), tokens.faint)
            if self._state in {"ready", "busy", "error", "unavailable"}
            else tokens.muted
        )
        painter.setPen(state_colour)
        painter.drawText(
            QRectF(x, rect.top(), metrics.horizontalAdvance(self._state) + 4, rect.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self._state,
        )
        painter.end()
