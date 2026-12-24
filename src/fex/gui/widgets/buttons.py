"""Custom-painted controls with lightweight hover/press/selection motion.

FexButton, IconButton, ToggleSwitch, SegmentedControl, FexComboBox, FexSpinBox
and SearchField are drawn with QPainter so their look stays consistent across
Linux Mint / XFCE, light and dark themes and any accent colour.  Each control
animates a small float property through :class:`fex.gui.animations.Anim`, which
automatically becomes an instant jump when reduced motion is enabled.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Property,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from fex.gui import icons as _icons
from fex.gui.animations.motion import Anim, motion_enabled
from fex.gui.fonts import make_font
from fex.gui.themes.state import current_font_sizes, current_tokens, theme_bus
from fex.gui.themes.tokens import darken, lighten, mix

_HOVER_MS = 130
_PRESS_MS = 80


def _blend(first: QColor, second: QColor, amount: float) -> QColor:
    amount = max(0.0, min(1.0, float(amount)))
    return QColor(
        int(round(first.red() + (second.red() - first.red()) * amount)),
        int(round(first.green() + (second.green() - first.green()) * amount)),
        int(round(first.blue() + (second.blue() - first.blue()) * amount)),
        int(round(first.alpha() + (second.alpha() - first.alpha()) * amount)),
    )


def _with_alpha(colour: QColor | str, amount: float) -> QColor:
    result = QColor(colour) if not isinstance(colour, QColor) else QColor(colour)
    result.setAlphaF(max(0.0, min(1.0, float(amount))))
    return result


class FexButton(QPushButton):
    """Primary/secondary/ghost/danger button with animated hover and press."""

    _SIZES = {
        "sm": {"px": "small", "pad": 11, "height": 32, "icon": 15, "gap": 7},
        "md": {"px": "button", "pad": 15, "height": 38, "icon": 17, "gap": 8},
        "lg": {"px": "body", "pad": 19, "height": 44, "icon": 18, "gap": 9},
    }

    def __init__(
        self,
        text: str = "",
        icon_name: str | None = None,
        *,
        kind: str = "secondary",
        size: str = "md",
        parent: QWidget | None = None,
        text_align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignCenter,
        tooltip: str = "",
        checkable: bool = False,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._kind = kind if kind in {"primary", "secondary", "ghost", "soft", "danger", "success"} else "secondary"
        self._size_key = size if size in self._SIZES else "md"
        self._text_align = text_align
        self._hover = 0.0
        self._press = 0.0
        self._busy = False
        self._spin_value = 0.0
        self._spinner: QVariantAnimation | None = None
        self._hover_anim = Anim(self, "hoverProgress")
        self._press_anim = Anim(self, "pressProgress")
        self.setText(text)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if tooltip:
            self.setToolTip(tooltip)
        self.setAccessibleName(text or (tooltip or icon_name or "Button"))
        theme_bus.changed.connect(self.update)
        self.setMinimumHeight(self._SIZES[self._size_key]["height"])

    # ------------------------------------------------------------- properties
    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = max(0.0, min(1.0, float(value)))
        self.update()

    def _get_press(self) -> float:
        return self._press

    def _set_press(self, value: float) -> None:
        self._press = max(0.0, min(1.0, float(value)))
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)
    pressProgress = Property(float, _get_press, _set_press)

    # ---------------------------------------------------------------- helpers
    def setText(self, text: str) -> None:  # noqa: N802 - Qt API name
        super().setText(text)
        self.updateGeometry()
        self.update()

    def set_icon(self, name: str | None) -> None:
        self._icon_name = name
        self.updateGeometry()
        self.update()

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self.update()

    def set_busy(self, busy: bool) -> None:
        busy = bool(busy)
        if busy == self._busy:
            return
        self._busy = busy
        self.setEnabled(not busy)
        if busy:
            self._start_spinner()
        else:
            self._stop_spinner()
        self.update()

    def is_busy(self) -> bool:
        return self._busy

    def _start_spinner(self) -> None:
        self._stop_spinner()
        if not motion_enabled():
            self._spin_value = 0.0
            return
        animation = QVariantAnimation(self)
        animation.setStartValue(0.0)
        animation.setEndValue(360.0)
        animation.setDuration(900)
        animation.setLoopCount(-1)
        animation.valueChanged.connect(self._on_spin)
        self._spinner = animation
        animation.start()

    def _on_spin(self, value: Any) -> None:
        try:
            self._spin_value = float(value)
            self.update()
        except RuntimeError:
            pass

    def _stop_spinner(self) -> None:
        if self._spinner is not None:
            try:
                self._spinner.stop()
                self._spinner.deleteLater()
            except RuntimeError:
                pass
            self._spinner = None

    # ---------------------------------------------------------------- geometry
    def _font(self) -> QFont:
        sizes = current_font_sizes()
        pixel = sizes.get(self._SIZES[self._size_key]["px"], 12)
        weight = QFont.Weight.DemiBold if self._kind in {"primary", "success"} else QFont.Weight.Medium
        return make_font(pixel, weight)

    def sizeHint(self) -> QSize:  # noqa: N802
        spec = self._SIZES[self._size_key]
        metrics = QFontMetricsF(self._font())
        text_width = metrics.horizontalAdvance(self.text()) if self.text() else 0.0
        icon_width = spec["icon"] if (self._icon_name or self._busy) else 0
        gap = spec["gap"] if (text_width > 0 and icon_width > 0) else 0
        padding = spec["pad"] if text_width > 0 else max(9, spec["pad"] - 4)
        width = int(round(text_width + icon_width + gap + padding * 2))
        return QSize(max(width, spec["height"]), spec["height"])

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    # ------------------------------------------------------------------ events
    def enterEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled():
            self._hover_anim.to(1.0, _HOVER_MS)
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_anim.to(0.0, _HOVER_MS)
        super().leaveEvent(event)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self._press_anim.to(1.0, _PRESS_MS)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
        self._press_anim.to(0.0, 160)
        super().mouseReleaseEvent(event)

    def changeEvent(self, event: Any) -> None:  # noqa: N802
        super().changeEvent(event)
        if not self.isEnabled():
            self._hover_anim.to(0.0, 0)
            self._press_anim.to(0.0, 0)
        self.update()

    def focusInEvent(self, event: Any) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        if self._busy:
            self._stop_spinner()
        super().hideEvent(event)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if self._busy and self._spinner is None:
            self._start_spinner()

    # ------------------------------------------------------------------- paint
    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 12.0 if self._size_key != "sm" else 10.0
        enabled = self.isEnabled()
        hover, press = self._hover, self._press

        fill = QColor(Qt.GlobalColor.transparent)
        border = QColor(Qt.GlobalColor.transparent)
        text_hex = tokens.text
        icon_hex = tokens.text
        gradient = None

        if not enabled and not self._busy:
            fill = QColor(tokens.surface2)
            border = QColor(tokens.border)
            text_hex = tokens.faint
            icon_hex = tokens.faint
        elif not enabled and self._busy:
            # A busy primary button keeps its accent; it is disabled only to
            # block re-clicks while the worker runs.
            fill = QColor(tokens.accent)
            border = QColor(tokens.accent)
            text_hex = tokens.on_accent
            icon_hex = tokens.on_accent
            gradient = (lighten(tokens.accent, 0.06), tokens.accent)
        elif self._kind == "primary":
            base = mix(tokens.accent, tokens.accent_hover, hover * 0.85)
            base = mix(base, tokens.accent_pressed, press * 0.6)
            fill = QColor(base)
            border = QColor(mix(base, "#ffffff", 0.10))
            text_hex = tokens.on_accent
            icon_hex = tokens.on_accent
            gradient = (lighten(base, 0.07), base)
        elif self._kind == "success":
            base = mix(tokens.success, lighten(tokens.success, 0.14), hover * 0.8)
            base = mix(base, darken(tokens.success, 0.18), press * 0.6)
            fill = QColor(base)
            border = QColor(mix(base, "#ffffff", 0.12))
            text_hex = tokens.on_accent
            icon_hex = tokens.on_accent
            gradient = (lighten(base, 0.05), base)
        elif self._kind == "soft":
            fill = _with_alpha(QColor(tokens.accent), 0.14 + 0.07 * hover + 0.05 * press)
            border = _with_alpha(QColor(tokens.accent), 0.26 + 0.16 * hover)
            text_hex = tokens.accent_text
            icon_hex = tokens.accent_text
        elif self._kind == "danger":
            fill = _with_alpha(QColor(tokens.danger), 0.14 + 0.55 * hover + 0.15 * press)
            border = _with_alpha(QColor(tokens.danger), 0.26 + 0.5 * hover)
            text_hex = tokens.danger if hover < 0.55 else tokens.on_accent
            icon_hex = tokens.danger if hover < 0.55 else tokens.on_accent
        elif self._kind == "ghost":
            if hover > 0.001 or press > 0.001:
                fill = _with_alpha(QColor(tokens.text), 0.055 * hover + 0.04 * press)
            border = QColor(Qt.GlobalColor.transparent)
            text_hex = mix(tokens.muted, tokens.text, max(hover, press))
            icon_hex = mix(tokens.muted, tokens.text, max(hover, press))
        else:  # secondary
            base = mix(tokens.surface2, tokens.surface3, hover)
            base = mix(base, darken(tokens.surface3, 0.04), press * 0.7)
            fill = QColor(base)
            border = QColor(mix(tokens.border, tokens.border_strong, hover))
            text_hex = tokens.text
            icon_hex = tokens.text

        if self.hasFocus() and enabled:
            border = QColor(tokens.accent)

        if gradient is not None:
            gradient_obj = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            gradient_obj.setColorAt(0.0, QColor(gradient[0]))
            gradient_obj.setColorAt(1.0, QColor(gradient[1]))
            painter.setBrush(gradient_obj)
        else:
            painter.setBrush(fill)
        if fill.alpha() > 0 or gradient is not None:
            pen = QPen(border, 1.0)
            if not enabled and not self._busy:
                pen = QPen(border, 1.0)
            painter.setPen(pen)
            painter.drawRoundedRect(rect, radius, radius)
        elif self.hasFocus() and enabled:
            painter.setPen(QPen(QColor(tokens.accent), 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, radius, radius)

        # Subtle press feedback even on transparent buttons.
        if press > 0.001 and disabled_none(fill) and self._kind == "ghost":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_with_alpha(QColor(tokens.text), 0.04 * press))
            painter.drawRoundedRect(rect, radius, radius)

        spec = self._SIZES[self._size_key]
        font = self._font()
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        text = self.text()
        text_width = metrics.horizontalAdvance(text) if text else 0.0
        icon_width = spec["icon"] if (self._icon_name or self._busy) else 0
        gap = spec["gap"] if (text_width > 0 and icon_width > 0) else 0
        total = icon_width + gap + text_width
        padding = spec["pad"] if text_width > 0 else max(9, spec["pad"] - 4)
        if self._text_align & Qt.AlignmentFlag.AlignLeft:
            content_x = rect.left() + padding
        else:
            content_x = rect.center().x() - total / 2.0
        center_y = rect.center().y()

        icon_rect = QRectF(content_x, center_y - spec["icon"] / 2.0, spec["icon"], spec["icon"])
        if self._busy:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            spin_rect = icon_rect.adjusted(1.0, 1.0, -1.0, -1.0)
            painter.setPen(QPen(_with_alpha(QColor(icon_hex), 0.22), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawEllipse(spin_rect.adjusted(1.0, 1.0, -1.0, -1.0))
            painter.setPen(QPen(QColor(icon_hex), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(spin_rect, int(-self._spin_value * 16), int(280 * 16))
        elif self._icon_name:
            _icons.draw_icon(painter, self._icon_name, icon_rect, QColor(icon_hex), stroke=1.8)

        if text:
            text_x = content_x + icon_width + gap
            painter.setPen(QColor(text_hex))
            text_rect = QRectF(text_x, rect.top(), text_width + 3.0, rect.height())
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
        painter.end()


def disabled_none(colour: QColor) -> bool:
    return colour.alpha() == 0


class IconButton(QPushButton):
    """Square icon-only button (tooltips supply the accessible name)."""

    def __init__(
        self,
        icon_name: str,
        tooltip: str = "",
        *,
        size: int = 34,
        icon_size: int = 18,
        tone: str = "muted",
        parent: QWidget | None = None,
        checkable: bool = False,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._size = int(size)
        self._icon_size = int(icon_size)
        self._tone = tone
        self._hover = 0.0
        self._press = 0.0
        self._hover_anim = Anim(self, "hoverProgress")
        self._press_anim = Anim(self, "pressProgress")
        self.setFixedSize(self._size, self._size)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)
        self.toggled.connect(lambda _: self.update())
        theme_bus.changed.connect(self.update)

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = max(0.0, min(1.0, float(value)))
        self.update()

    def _get_press(self) -> float:
        return self._press

    def _set_press(self, value: float) -> None:
        self._press = max(0.0, min(1.0, float(value)))
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)
    pressProgress = Property(float, _get_press, _set_press)

    def set_icon(self, name: str) -> None:
        self._icon_name = name
        self.update()

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self.update()

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled():
            self._hover_anim.to(1.0, _HOVER_MS)
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_anim.to(0.0, _HOVER_MS)
        super().leaveEvent(event)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled():
            self._press_anim.to(1.0, _PRESS_MS)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
        self._press_anim.to(0.0, 150)
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event: Any) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rect.width() * 0.30
        enabled = self.isEnabled()
        active = self.isChecked() if self.isCheckable() else False
        fill = QColor(Qt.GlobalColor.transparent)
        border = QColor(Qt.GlobalColor.transparent)
        icon_hex = tokens.muted if self._tone == "muted" else getattr(tokens, self._tone, tokens.text)
        if not enabled:
            icon_hex = tokens.faint
        elif active:
            fill = _with_alpha(QColor(tokens.accent), 0.18)
            border = _with_alpha(QColor(tokens.accent), 0.42)
            icon_hex = tokens.accent_text
        else:
            if self._hover > 0.001 or self._press > 0.001:
                fill = _with_alpha(QColor(tokens.text), 0.065 * self._hover + 0.045 * self._press)
            if self._hover > 0.5:
                icon_hex = tokens.text
            if self._tone != "muted":
                icon_hex = getattr(tokens, self._tone, tokens.text)
        if fill.alpha() > 0:
            painter.setPen(QPen(border if border.alpha() > 0 else Qt.PenStyle.NoPen))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, radius, radius)
        if self.hasFocus() and enabled:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(_with_alpha(QColor(tokens.accent), 0.65), 1.2))
            painter.drawRoundedRect(rect, radius, radius)
        pad = (rect.width() - self._icon_size) / 2.0
        _icons.draw_icon(
            painter,
            self._icon_name,
            rect.adjusted(pad, pad, -pad, -pad),
            QColor(icon_hex),
            stroke=1.8,
        )
        painter.end()


class ToggleSwitch(QAbstractButton):
    """Animated on/off switch."""

    def __init__(
        self,
        checked: bool = False,
        *,
        parent: QWidget | None = None,
        tooltip: str = "",
    ) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self._knob = 1.0 if checked else 0.0
        self._hover = 0.0
        self._knob_anim = Anim(self, "knobProgress")
        self._hover_anim = Anim(self, "hoverProgress")
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)
        self.toggled.connect(self._on_toggled)
        theme_bus.changed.connect(self.update)

    def _get_knob(self) -> float:
        return self._knob

    def _set_knob(self, value: float) -> None:
        self._knob = max(0.0, min(1.0, float(value)))
        self.update()

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = max(0.0, min(1.0, float(value)))
        self.update()

    knobProgress = Property(float, _get_knob, _set_knob)
    hoverProgress = Property(float, _get_hover, _set_hover)

    def _on_toggled(self, checked: bool) -> None:
        self._knob_anim.to(1.0 if checked else 0.0, 170, QEasingCurve.Type.OutCubic)

    def set_checked_silent(self, checked: bool) -> None:
        self.blockSignals(True)
        self.setChecked(bool(checked))
        self.blockSignals(False)
        self._knob_anim.stop()
        self._knob = 1.0 if checked else 0.0
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(46, 26)

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled():
            self._hover_anim.to(1.0, _HOVER_MS)
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_anim.to(0.0, _HOVER_MS)
        super().leaveEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 2.0, -1.0, -2.0)
        radius = rect.height() / 2.0
        enabled = self.isEnabled()
        on_colour = mix(tokens.accent, tokens.accent_hover, self._hover * 0.6)
        off_colour = mix(tokens.surface3, tokens.surface2, self._hover * 0.5)
        track = _blend(QColor(off_colour), QColor(on_colour), self._knob)
        if not enabled:
            track.setAlphaF(0.5)
        painter.setPen(QPen(_with_alpha(QColor(tokens.border_strong), 0.7 + 0.2 * self._knob), 1.0))
        painter.setBrush(track)
        painter.drawRoundedRect(rect, radius, radius)
        knob_radius = rect.height() / 2.0 - 3.0
        left = rect.left() + 3.0 + knob_radius
        right = rect.right() - 3.0 - knob_radius
        cx = left + (right - left) * self._knob
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QPointF(cx, rect.center().y()), knob_radius, knob_radius)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(_with_alpha(QColor(tokens.accent), 0.7), 1.2))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6), 13.0, 13.0)
        painter.end()


class SegmentedControl(QWidget):
    """A compact animated segmented selector (e.g. System / Dark / Light)."""

    valueChanged = Signal(str)

    def __init__(
        self,
        options: Sequence[tuple[str, str]] | Sequence[str],
        *,
        value: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._values: list[str] = []
        self._labels: list[str] = []
        for option in options:
            if isinstance(option, (tuple, list)) and len(option) == 2:
                self._values.append(str(option[0]))
                self._labels.append(str(option[1]))
            else:
                self._values.append(str(option))
                self._labels.append(str(option).title())
        self._index = 0
        if value in self._values:
            self._index = self._values.index(value)
        self._position = float(self._index)
        self._hover_index = -1
        self._anim = Anim(self, "position")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._segment_widths = self._measure()
        self.setFixedSize(sum(self._segment_widths) + 8, 38)
        theme_bus.changed.connect(self.update)

    def _font(self) -> QFont:
        return make_font(current_font_sizes().get("button", 12), QFont.Weight.DemiBold)

    def _measure(self) -> list[int]:
        metrics = QFontMetricsF(self._font())
        return [max(74, int(metrics.horizontalAdvance(text)) + 34) for text in self._labels]

    def _get_position(self) -> float:
        return self._position

    def _set_position(self, value: float) -> None:
        self._position = float(value)
        self.update()

    position = Property(float, _get_position, _set_position)

    def value(self) -> str:
        if not self._values:
            return ""
        return self._values[max(0, min(len(self._values) - 1, self._index))]

    def set_value(self, value: str, *, emit: bool = False) -> None:
        if value not in self._values:
            return
        index = self._values.index(value)
        if index == self._index:
            return
        self._index = index
        self._anim.to(float(index), 170, QEasingCurve.Type.OutCubic)
        if emit:
            self.valueChanged.emit(value)

    def _segment_at(self, x: float) -> int:
        cursor = 4.0
        for index, width in enumerate(self._segment_widths):
            cursor += width
            if x < cursor:
                return index
        return len(self._segment_widths) - 1

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._segment_at(event.position().x())
            if 0 <= index < len(self._values):
                self._index = index
                self._anim.to(float(index), 170, QEasingCurve.Type.OutCubic)
                self.valueChanged.emit(self._values[index])
            self.setFocus()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        index = self._segment_at(event.position().x())
        if index != self._hover_index:
            self._hover_index = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_index = -1
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self._values:
            delta = -1 if event.key() == Qt.Key.Key_Left else 1
            index = max(0, min(len(self._values) - 1, self._index + delta))
            if index != self._index:
                self._index = index
                self._anim.to(float(index), 170, QEasingCurve.Type.OutCubic)
                self.valueChanged.emit(self._values[index])
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(QColor(tokens.surface2))
        painter.setPen(QPen(QColor(tokens.border), 1.0))
        painter.drawRoundedRect(outer, 12.0, 12.0)
        if self._hover_index >= 0 and self._hover_index != self._index:
            x = 4.0 + sum(self._segment_widths[: self._hover_index])
            hover_rect = QRectF(x, outer.top() + 3.0, self._segment_widths[self._hover_index], outer.height() - 6.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_with_alpha(QColor(tokens.text), 0.05))
            painter.drawRoundedRect(hover_rect, 9.0, 9.0)
        x = 4.0 + sum(self._segment_widths[: self._index]) + (
            self._position - float(self._index)
        ) * (self._segment_widths[self._index] if self._segment_widths else 0.0)
        width = self._segment_widths[self._index] if self._segment_widths else 0.0
        pill = QRectF(x + 1.0, outer.top() + 3.0, width - 2.0, outer.height() - 6.0)
        painter.setBrush(_with_alpha(QColor(tokens.accent), 0.18 if tokens.is_dark else 0.14))
        painter.setPen(QPen(_with_alpha(QColor(tokens.accent), 0.40), 1.0))
        painter.drawRoundedRect(pill, 9.0, 9.0)
        painter.setFont(self._font())
        cursor = 4.0
        for index, (text, width) in enumerate(zip(self._labels, self._segment_widths)):
            text_rect = QRectF(cursor, outer.top(), width, outer.height())
            painter.setPen(QColor(tokens.text if index == self._index else tokens.muted))
            painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignCenter), text)
            cursor += width
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(_with_alpha(QColor(tokens.accent), 0.65), 1.2))
            painter.drawRoundedRect(outer.adjusted(1.0, 1.0, -1.0, -1.0), 11.0, 11.0)
        painter.end()


class FexComboBox(QComboBox):
    """QComboBox with a themed vector chevron (native arrow hidden via QSS)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("fex", "true")
        self.setObjectName("FexCombo")
        theme_bus.changed.connect(self.update)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        super().paintEvent(event)
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEditable():
            # Cover any native arrow the platform style might draw; the chevron
            # below is the one true arrow for Fex combo boxes.
            background = QColor(tokens.input_bg if self.isEnabled() else tokens.surface2)
            painter.fillRect(QRectF(self.width() - 31.0, 4.0, 26.0, self.height() - 8.0), background)
        colour = tokens.muted if self.isEnabled() else tokens.faint
        rect = QRectF(self.width() - 28.0, (self.height() - 15.0) / 2.0, 15.0, 15.0)
        _icons.draw_icon(painter, "chevron_down", rect, QColor(colour), stroke=1.6)
        painter.end()


class FexSpinBox(QSpinBox):
    """QSpinBox with themed stepper chevrons and transparent hit areas."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("fex", "true")
        self.setObjectName("FexSpin")
        self.setAccelerated(True)
        theme_bus.changed.connect(self.update)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        super().paintEvent(event)
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        background = QColor(tokens.input_bg if self.isEnabled() else tokens.surface2)
        painter.fillRect(QRectF(self.width() - 27.0, 4.0, 23.0, self.height() - 8.0), background)
        colour = tokens.muted if self.isEnabled() else tokens.faint
        half = self.height() / 2.0
        _icons.draw_icon(
            painter,
            "chevron_up",
            QRectF(self.width() - 25.0, 3.0, 14.0, 14.0),
            QColor(colour),
            stroke=1.5,
        )
        _icons.draw_icon(
            painter,
            "chevron_down",
            QRectF(self.width() - 25.0, half + 1.0, 14.0, 14.0),
            QColor(colour),
            stroke=1.5,
        )
        painter.end()


class SearchField(QLineEdit):
    """Search input with a painted leading icon and a themed clear action."""

    def __init__(
        self,
        placeholder: str = "Search…",
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SearchField")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(False)
        self.setAccessibleName(placeholder)
        self._clear_action = QAction(self)
        self._clear_action.setToolTip("Clear search")
        self._clear_action.setText("Clear")
        self._clear_action.triggered.connect(self.clear)
        self.addAction(self._clear_action, QLineEdit.ActionPosition.TrailingPosition)
        self._clear_action.setVisible(False)
        self.textChanged.connect(self._sync_clear_action)
        theme_bus.changed.connect(self._refresh_icon)
        self._refresh_icon()

    def _refresh_icon(self, *_: Any) -> None:
        try:
            self._clear_action.setIcon(_icons.icon("close", current_tokens().muted, 14))
            self.update()
        except RuntimeError:
            pass

    def _sync_clear_action(self, text: str) -> None:
        self._clear_action.setVisible(bool(text))

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        super().paintEvent(event)
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _icons.draw_icon(
            painter,
            "search",
            QRectF(11.0, (self.height() - 16.0) / 2.0, 16.0, 16.0),
            QColor(tokens.faint),
            stroke=1.7,
        )
        painter.end()
