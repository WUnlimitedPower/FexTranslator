"""Shared, themed building blocks for the Fex desktop UI.

All custom-painted widgets read their colours from the active token set, so a
theme switch is a single global operation.  Layouts use QSS where possible and
QPainter only where a polished result needs it.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fex.gui import icons as _icons
from fex.gui.animations.motion import duration as motion_duration
from fex.gui.animations.motion import motion_enabled
from fex.gui.formatting import fmt_int
from fex.gui.themes.state import current_tokens, theme_bus
from fex.gui.themes.tokens import alpha


# ---------------------------------------------------------------------------
# Theme plumbing
# ---------------------------------------------------------------------------
def watch_theme(widget: QWidget) -> None:
    """Repaint ``widget`` whenever the global theme changes."""
    try:
        theme_bus.changed.connect(widget.update)
    except Exception:
        pass


def token_color(name: str, amount: float | None = None, tokens: Any = None) -> QColor:
    tokens = tokens or current_tokens()
    if isinstance(name, QColor):
        colour = QColor(name)
        if amount is not None:
            colour.setAlphaF(max(0.0, min(1.0, float(amount))))
        return colour
    text = str(name or "accent")
    if text.startswith("#"):
        colour = QColor(text)
    else:
        field_names = {f.name for f in tokens.__dataclass_fields__.values()}  # type: ignore[union-attr]
        colour = tokens.color(text if text in field_names else "accent")
    if amount is not None:
        colour.setAlphaF(max(0.0, min(1.0, float(amount))))
    return colour


def repolish(widget: QWidget) -> None:
    """Re-evaluate dynamic-property QSS rules on ``widget``."""
    try:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()
    except RuntimeError:
        pass


def set_kind(widget: QWidget, kind: str) -> None:
    widget.setProperty("kind", str(kind))
    repolish(widget)


def set_tone(widget: QWidget, tone: str) -> None:
    widget.setProperty("tone", str(tone))
    repolish(widget)


def label(
    text: str = "",
    role: str = "body",
    *,
    wrap: bool = False,
    selectable: bool = False,
    object_name: str | None = None,
    align: Qt.AlignmentFlag | None = None,
    parent: QWidget | None = None,
) -> QLabel:
    widget = QLabel(text, parent)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        widget.setCursor(Qt.CursorShape.IBeamCursor)
    else:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    if object_name:
        widget.setObjectName(object_name)
    if align is not None:
        widget.setAlignment(align)
    return widget


# ---------------------------------------------------------------------------
# Containers and labels
# ---------------------------------------------------------------------------
class Card(QFrame):
    """Rounded surface card."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        tone: str = "",
        margins: tuple[int, int, int, int] = (20, 18, 20, 18),
        spacing: int = 12,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        if tone:
            self.setProperty("tone", tone)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)

    def add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self.body.addWidget(widget, stretch)
        return widget


class Panel(QFrame):
    def __init__(self, parent: QWidget | None = None, *, tone: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        if tone:
            self.setProperty("tone", tone)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 12)
        self.body.setSpacing(8)


class Badge(QLabel):
    """Small pill label with semantic colour."""

    def __init__(self, text: str = "", kind: str = "accent", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Badge")
        self.setProperty("kind", kind)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def set_kind(self, kind: str) -> None:
        set_kind(self, kind)

    def set(self, text: str, kind: str | None = None) -> None:
        self.setText(text)
        if kind is not None:
            set_kind(self, kind)


class IconGlyph(QWidget):
    """A single vector icon painted in a token colour."""

    def __init__(
        self,
        name: str = "info",
        color: str = "muted",
        size: int = 18,
        parent: QWidget | None = None,
        stroke: float = 1.75,
    ) -> None:
        super().__init__(parent)
        self._name = name
        self._color = color
        self._stroke = stroke
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        watch_theme(self)

    def set_icon(self, name: str, color: str | None = None) -> None:
        self._name = name
        if color is not None:
            self._color = color
        self.update()

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _icons.draw_icon(
            painter,
            self._name,
            QRectF(self.rect()),
            token_color(self._color),
            stroke=self._stroke,
        )
        painter.end()


class IconBadge(QWidget):
    """A soft rounded tile carrying an icon."""

    def __init__(
        self,
        icon: str = "info",
        tone: str = "accent",
        size: int = 38,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon = icon
        self._tone = tone
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        watch_theme(self)

    def set_icon(self, icon: str, tone: str | None = None) -> None:
        self._icon = icon
        if tone is not None:
            self._tone = tone
        self.update()

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self.update()

    def _tone_colour(self, tokens: Any) -> QColor:
        mapping = {
            "accent": tokens.accent,
            "success": tokens.success,
            "warning": tokens.warning,
            "danger": tokens.danger,
            "info": tokens.info,
            "violet": tokens.violet,
            "neutral": tokens.muted,
            "muted": tokens.muted,
        }
        return token_color(mapping.get(self._tone, tokens.accent), tokens=tokens)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        colour = self._tone_colour(tokens)
        fill = QColor(colour)
        fill.setAlphaF(0.20 if tokens.is_dark else 0.14)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        radius = rect.width() * 0.32
        painter.drawRoundedRect(rect, radius, radius)
        pad = rect.width() * 0.24
        icon_rect = rect.adjusted(pad, pad, -pad, -pad)
        _icons.draw_icon(painter, self._icon, icon_rect, colour, stroke=1.9)
        painter.end()


class HLine(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Divider")
        self.setFixedHeight(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class SectionHeader(QWidget):
    """Title + optional subtitle with a right-aligned action slot."""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
        *,
        trailing: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        self.title_label = label(title, "h3")
        text_column.addWidget(self.title_label)
        self.subtitle_label = label(subtitle, "caption", wrap=True)
        self.subtitle_label.setVisible(bool(subtitle))
        text_column.addWidget(self.subtitle_label)
        layout.addLayout(text_column, 1)
        self._trailing = trailing
        if trailing is not None:
            layout.addWidget(trailing, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))


class InfoBanner(QFrame):
    """Inline message banner (hidden while empty)."""

    def __init__(
        self,
        text: str = "",
        *,
        tone: str = "accent",
        icon: str = "info",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("InfoBanner")
        self.setProperty("tone", tone)
        self._icon_name = icon
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)
        self.icon = IconGlyph(icon, "accent", 18)
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.text_label = label(text, "body", wrap=True)
        layout.addWidget(self.text_label, 1)
        self.setVisible(bool(text))

    def show_message(self, text: str, *, tone: str = "accent", icon: str | None = None) -> None:
        self.text_label.setText(str(text or ""))
        self._icon_name = icon or {"warning": "warning", "danger": "warning", "success": "check"}.get(
            tone, "info"
        )
        self.icon.set_icon(self._icon_name, tone if tone != "accent" else "accent")
        set_tone(self, tone)
        self.setVisible(bool(str(text or "").strip()))

    def clear(self) -> None:
        self.text_label.clear()
        self.setVisible(False)


class SettingRow(QFrame):
    """One settings line: title + description on the left, control on the right."""

    def __init__(
        self,
        title: str,
        description: str = "",
        control: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 12)
        layout.setSpacing(18)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        self.title_label = label(title, "body")
        text_column.addWidget(self.title_label)
        self.description_label = label(description, "caption", wrap=True)
        self.description_label.setVisible(bool(description))
        text_column.addWidget(self.description_label)
        layout.addLayout(text_column, 1)
        self.control = control
        if control is not None:
            layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class KeyValueRow(QWidget):
    def __init__(
        self,
        key: str,
        value: str = "—",
        parent: QWidget | None = None,
        *,
        selectable: bool = False,
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(14)
        self.key_label = label(key, "small")
        layout.addWidget(self.key_label, 1)
        self.value_label = label(
            value, "value", selectable=selectable, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        layout.addWidget(self.value_label, 0)

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)


class EmptyState(QWidget):
    """Centered empty-state with icon, title, hint and an optional action."""

    def __init__(
        self,
        icon: str = "sparkles",
        title: str = "Nothing here yet",
        hint: str = "",
        parent: QWidget | None = None,
        *,
        tone: str = "accent",
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 26, 24, 26)
        layout.setSpacing(10)
        layout.addStretch(1)
        badge = IconBadge(icon, tone, 52)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title_label = label(title, "h3", object_name="EmptyTitle", align=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.title_label)
        self.hint_label = label(hint, "small", wrap=True, object_name="EmptyHint", align=Qt.AlignmentFlag.AlignHCenter)
        self.hint_label.setVisible(bool(hint))
        layout.addWidget(self.hint_label)
        self.action = None
        self._action_layout = layout
        layout.addStretch(1)

    def set_action(self, widget: QWidget) -> None:
        if self.action is not None:
            try:
                self.action.setParent(None)
                self.action.deleteLater()
            except RuntimeError:
                pass
        self.action = widget
        self._action_layout.insertWidget(
            self._action_layout.count() - 1, widget, 0, Qt.AlignmentFlag.AlignHCenter
        )


class StatCard(Card):
    """Metric tile with an optional animated count-up value."""

    def __init__(
        self,
        title: str,
        value: str = "—",
        *,
        icon: str = "activity",
        tone: str = "accent",
        subtitle: str = "",
        parent: QWidget | None = None,
        compact: bool = False,
    ) -> None:
        super().__init__(parent, margins=(18, 15, 18, 15), spacing=8)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        self.title_label = label(title, "caption")
        top.addWidget(self.title_label, 1)
        self.badge = IconBadge(icon, tone, 32)
        top.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(top)
        self.value_label = label(value, "stat" if not compact else "stat_sm")
        self.value_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.body.addWidget(self.value_label)
        self.subtitle_label = label(subtitle, "caption", wrap=False)
        self.subtitle_label.setVisible(bool(subtitle))
        self.body.addWidget(self.subtitle_label)
        self.body.addStretch(1)
        self._current_number: float | None = None
        self._animation: QVariantAnimation | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(112)

    def set_value(self, value: str, subtitle: str | None = None) -> None:
        self._stop_animation()
        self._current_number = None
        self.value_label.setText(str(value if value is not None else "—"))
        if subtitle is not None:
            self.set_subtitle(subtitle)

    def set_subtitle(self, subtitle: str) -> None:
        self.subtitle_label.setText(str(subtitle or ""))
        self.subtitle_label.setVisible(bool(str(subtitle or "").strip()))

    def _stop_animation(self) -> None:
        if self._animation is not None:
            try:
                self._animation.stop()
            except RuntimeError:
                pass
            self._animation = None

    def set_number(
        self,
        value: float | int | None,
        *,
        formatter: Callable[[Any], str] = fmt_int,
        subtitle: str | None = None,
        animate: bool = True,
        duration_ms: int = 650,
    ) -> None:
        if value is None:
            self.set_value("N/A", subtitle)
            return
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            self.set_value("N/A", subtitle)
            return
        if subtitle is not None:
            self.set_subtitle(subtitle)
        if not animate or not motion_enabled() or int(duration_ms) <= 0:
            self._stop_animation()
            self._current_number = numeric
            self.value_label.setText(formatter(numeric))
            return
        self._stop_animation()
        start = self._current_number if self._current_number is not None else 0.0
        if start == numeric:
            self.value_label.setText(formatter(numeric))
            self._current_number = numeric
            return
        animation = QVariantAnimation(self)
        animation.setStartValue(float(start))
        animation.setEndValue(float(numeric))
        animation.setDuration(int(duration_ms))
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.valueChanged.connect(lambda val: self.value_label.setText(formatter(val)))
        animation.finished.connect(lambda: self.value_label.setText(formatter(numeric)))
        self._animation = animation
        self._current_number = numeric
        animation.start()

    def value_text(self) -> str:
        return self.value_label.text()
