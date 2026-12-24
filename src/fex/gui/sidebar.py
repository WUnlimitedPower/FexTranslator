"""Left navigation sidebar with animated collapse and theme quick-toggle."""

from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    Property,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fex.gui import icons as _icons
from fex.gui.animations.motion import Anim, duration as motion_duration, motion_enabled
from fex.gui.fonts import make_font
from fex.gui.themes.state import current_font_sizes, current_tokens
from fex.gui.themes.tokens import lighten
from fex.gui.widgets import IconButton, label
from fex.gui.widgets.base import watch_theme

from fex.version import APP_VERSION

NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("translator", "Translator", "translate"),
    ("style", "Style Analyzer", "style"),
    ("quality", "Quality Checker", "shield"),
    ("terminology", "Terminology", "book"),
    ("history", "History", "history"),
    ("dashboard", "Dashboard", "dashboard"),
    ("settings", "Settings", "settings"),
    ("about", "About", "about"),
)

_STATE_COLOURS = {
    "ready": "success",
    "idle": "info",
    "busy": "warning",
    "error": "danger",
    "unavailable": "danger",
    "unknown": "faint",
}

SIDEBAR_WIDTH = 252
SIDEBAR_COLLAPSED_WIDTH = 78


def _normalise_state(info: Mapping[str, Any]) -> str:
    state = str(info.get("state") or "").strip().lower()
    if state and state != "unknown":
        return state
    available = info.get("available")
    if available is False:
        return "unavailable"
    if info.get("ready"):
        return "ready"
    if available:
        return "idle"
    return "unknown"


class NavButton(QPushButton):
    """Sidebar navigation button with an animated active indicator."""

    def __init__(self, key: str, text: str, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self._icon_name = icon_name
        self._label_text = text
        self._active = False
        self._active_progress = 0.0
        self._hover = 0.0
        self._press = 0.0
        self._collapsed = False
        self._hover_anim = Anim(self, "hoverProgress")
        self._press_anim = Anim(self, "pressProgress")
        self._active_anim = Anim(self, "activeProgress")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(42)
        self.setToolTip(text)
        self.setAccessibleName(text)
        watch_theme(self)

    # properties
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

    def _get_active(self) -> float:
        return self._active_progress

    def _set_active(self, value: float) -> None:
        self._active_progress = max(0.0, min(1.0, float(value)))
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)
    pressProgress = Property(float, _get_press, _set_press)
    activeProgress = Property(float, _get_active, _set_active)

    def set_active(self, active: bool, *, animate: bool = True) -> None:
        active = bool(active)
        if active == self._active:
            return
        self._active = active
        if animate and motion_enabled():
            self._active_anim.to(1.0 if active else 0.0, 190, QEasingCurve.Type.OutCubic)
        else:
            self._active_anim.stop()
            self._active_progress = 1.0 if active else 0.0
            self.update()

    def is_active(self) -> bool:
        return self._active

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.setToolTip(self._label_text)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(150 if self._collapsed else 200, 42)

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled():
            self._hover_anim.to(1.0, 130)
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_anim.to(0.0, 130)
        super().leaveEvent(event)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if self.isEnabled():
            self._press_anim.to(1.0, 80)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
        self._press_anim.to(0.0, 140)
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
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        active = self._active_progress
        hover, press = self._hover, self._press
        fill = QColor(Qt.GlobalColor.transparent)
        border = QColor(Qt.GlobalColor.transparent)
        if active > 0.001:
            fill = _blend_alpha(fill, QColor(tokens.accent), (0.16 if tokens.is_dark else 0.12) * active)
            border = QColor(tokens.accent)
            border.setAlphaF(0.34 * active)
        hover_alpha = (0.06 * hover + 0.04 * press) * (1.0 - active)
        if hover_alpha > 0.001:
            fill = _blend_alpha(fill, QColor(tokens.text), hover_alpha)
        if fill.alpha() > 0:
            painter.setPen(QPen(border, 1.0) if border.alpha() > 0 else Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 12.0, 12.0)
        if active > 0.5:
            bar = QRectF(rect.left() + 5.0, rect.center().y() - 9.0, 3.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens.accent))
            painter.drawRoundedRect(bar, 1.5, 1.5)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens.accent), 1.2))
            painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), 11.0, 11.0)

        icon_size = 20.0
        if self._collapsed:
            icon_rect = QRectF(rect.center().x() - icon_size / 2.0, rect.center().y() - icon_size / 2.0, icon_size, icon_size)
        else:
            icon_rect = QRectF(rect.left() + 15.0, rect.center().y() - icon_size / 2.0, icon_size, icon_size)
        icon_colour = QColor(tokens.muted)
        icon_colour = _blend_colour(icon_colour, QColor(tokens.text), max(hover, press, active))
        icon_colour = _blend_colour(icon_colour, QColor(tokens.accent), active)
        _icons.draw_icon(painter, self._icon_name, icon_rect, icon_colour, stroke=1.8)
        if not self._collapsed:
            font_px = max(12, current_font_sizes().get("body", 13))
            weight = QFont.Weight.DemiBold if active > 0.5 else QFont.Weight.Medium
            font = make_font(font_px, weight)
            painter.setFont(font)
            metrics = QFontMetricsF(font)
            text_colour = _blend_colour(QColor(tokens.muted), QColor(tokens.text), max(hover, press, active))
            painter.setPen(text_colour)
            text_rect = QRectF(icon_rect.right() + 11.0, rect.top(), rect.right() - icon_rect.right() - 20.0, rect.height())
            elided = metrics.elidedText(self._label_text, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                elided,
            )
        painter.end()


def _blend_colour(first: QColor, second: QColor, amount: float) -> QColor:
    amount = max(0.0, min(1.0, float(amount)))
    return QColor(
        int(round(first.red() + (second.red() - first.red()) * amount)),
        int(round(first.green() + (second.green() - first.green()) * amount)),
        int(round(first.blue() + (second.blue() - first.blue()) * amount)),
        int(round(first.alpha() + (second.alpha() - first.alpha()) * amount)),
    )


def _blend_alpha(base: QColor, over: QColor, over_alpha: float) -> QColor:
    """Composite ``over`` (with its own alpha) on top of ``base`` (source-over)."""
    a_over = max(0.0, min(1.0, float(over_alpha) * (over.alphaF() if over.alpha() else 1.0)))
    a_base = base.alphaF()
    out_a = a_over + a_base * (1.0 - a_over)
    if out_a <= 0.0:
        return QColor(0, 0, 0, 0)
    r = (over.redF() * a_over + base.redF() * a_base * (1.0 - a_over)) / out_a
    g = (over.greenF() * a_over + base.greenF() * a_base * (1.0 - a_over)) / out_a
    b = (over.blueF() * a_over + base.blueF() * a_base * (1.0 - a_over)) / out_a
    return QColor.fromRgbF(max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)), max(0.0, min(1.0, out_a)))


class BrandHeader(QWidget):
    """Logo + product name + direction; collapses to the logo alone."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap = _icons.brand_pixmap(46)
        self._collapsed = False
        self.setFixedHeight(50)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Fex Translator — English to Persian")
        watch_theme(self)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        size = 42.0
        if self._collapsed:
            x = (self.width() - size) / 2.0
        else:
            x = 0.0
        target = QRectF(x, (self.height() - size) / 2.0, size, size)
        if not self._pixmap.isNull():
            painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        if not self._collapsed:
            fonts = current_font_sizes()
            title_font = make_font(max(14, fonts.get("brand", 15)), weight=700)
            painter.setFont(title_font)
            painter.setPen(QColor(tokens.text))
            painter.drawText(
                QRectF(52.0, 3.0, self.width() - 52.0, 24.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                "Fex Translator",
            )
            caption_font = make_font(max(10, fonts.get("caption", 11)))
            painter.setFont(caption_font)
            painter.setPen(QColor(tokens.muted))
            painter.drawText(
                QRectF(52.0, 26.0, self.width() - 52.0, 20.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                "English → Persian",
            )
        painter.end()


class EngineStatusBox(QWidget):
    """Compact engine status block at the bottom of the sidebar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name = "Checking engine…"
        self._state = "unknown"
        self._info: dict[str, Any] = {}
        self._collapsed = False
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip("Engine status")
        watch_theme(self)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.setFixedHeight(40 if collapsed else 58)
        self.update()

    def set_info(self, info: Mapping[str, Any] | None) -> None:
        data = dict(info or {})
        self._info = data
        self._name = str(data.get("display_name") or data.get("name") or "No engine")
        self._state = _normalise_state(data)
        tooltip = f"{self._name}\nState: {self._state}"
        if data.get("model_name"):
            tooltip += f"\nModel: {data['model_name']}"
        if data.get("error"):
            tooltip += f"\nError: {data['error']}"
        self.setToolTip(tooltip)
        self.setAccessibleName(f"Engine {self._name}, {self._state}")
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(QColor(tokens.surface2))
        painter.setPen(QPen(QColor(tokens.border), 1.0))
        radius = 12.0 if self._collapsed else 14.0
        painter.drawRoundedRect(rect, radius, radius)
        colour_name = _STATE_COLOURS.get(self._state, "faint")
        dot_colour = QColor(getattr(tokens, colour_name, tokens.faint))
        if self._collapsed:
            cx, cy = rect.center().x(), rect.center().y()
            # A soft ring around the dot.
            ring = QColor(dot_colour)
            ring.setAlphaF(0.24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ring)
            painter.drawEllipse(QPointF(cx, cy), 8.0, 8.0)
            painter.setBrush(dot_colour)
            painter.drawEllipse(QPointF(cx, cy), 4.0, 4.0)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_colour)
            painter.drawEllipse(QPointF(rect.left() + 16.0, rect.top() + 20.0), 4.0, 4.0)
            fonts = current_font_sizes()
            name_font = make_font(max(11, fonts.get("small", 12)), weight=600)
            painter.setFont(name_font)
            painter.setPen(QColor(tokens.text))
            metrics = QFontMetricsF(name_font)
            name = metrics.elidedText(self._name, Qt.TextElideMode.ElideRight, int(rect.width() - 34.0))
            painter.drawText(
                QRectF(rect.left() + 28.0, rect.top() + 9.0, rect.width() - 34.0, 20.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                name,
            )
            state_font = make_font(max(10, fonts.get("caption", 11)))
            painter.setFont(state_font)
            painter.setPen(QColor(tokens.muted))
            painter.drawText(
                QRectF(rect.left() + 14.0, rect.top() + 30.0, rect.width() - 20.0, 18.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                f"{self._state} · local engine",
            )
        painter.end()


class Sidebar(QWidget):
    navigate = Signal(str)
    themeToggleRequested = Signal()
    collapsedChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self._collapsed = False
        self._width_group: QParallelAnimationGroup | None = None
        self.setFixedWidth(SIDEBAR_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.buttons: dict[str, NavButton] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 18, 16, 16)
        layout.setSpacing(10)
        self.brand = BrandHeader()
        layout.addWidget(self.brand)
        self.section_label = label("WORKSPACE", "eyebrow")
        layout.addWidget(self.section_label)
        nav_layout = QVBoxLayout()
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(4)
        for key, text, icon in NAV_ITEMS:
            button = NavButton(key, text, icon)
            button.clicked.connect(lambda _checked=False, k=key: self._on_nav_clicked(k))
            self.buttons[key] = button
            nav_layout.addWidget(button)
        layout.addLayout(nav_layout)
        layout.addStretch(1)

        self.engine_box = EngineStatusBox()
        layout.addWidget(self.engine_box)

        self.expanded_bottom = QWidget()
        expanded_layout = QHBoxLayout(self.expanded_bottom)
        expanded_layout.setContentsMargins(0, 0, 0, 0)
        expanded_layout.setSpacing(4)
        self.theme_button_expanded = IconButton("moon", "Switch theme", size=34)
        self.collapse_button_expanded = IconButton("sidebar", "Collapse sidebar (Ctrl+B)", size=34)
        expanded_layout.addWidget(self.theme_button_expanded)
        expanded_layout.addWidget(self.collapse_button_expanded)
        expanded_layout.addStretch(1)
        self.version_label = label(f"v{APP_VERSION}", "caption")
        expanded_layout.addWidget(self.version_label)
        layout.addWidget(self.expanded_bottom)

        self.collapsed_bottom = QWidget()
        collapsed_layout = QVBoxLayout(self.collapsed_bottom)
        collapsed_layout.setContentsMargins(0, 0, 0, 0)
        collapsed_layout.setSpacing(6)
        self.theme_button_collapsed = IconButton("moon", "Switch theme", size=34)
        self.collapse_button_collapsed = IconButton("sidebar", "Expand sidebar (Ctrl+B)", size=34)
        collapsed_layout.addWidget(self.theme_button_collapsed, 0, Qt.AlignmentFlag.AlignHCenter)
        collapsed_layout.addWidget(self.collapse_button_collapsed, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.collapsed_bottom)
        self.collapsed_bottom.setVisible(False)

        for button in (self.theme_button_expanded, self.theme_button_collapsed):
            button.clicked.connect(self.themeToggleRequested.emit)
        for button in (self.collapse_button_expanded, self.collapse_button_collapsed):
            button.clicked.connect(self.toggle)

    # -------------------------------------------------------------- navigation
    def _on_nav_clicked(self, key: str) -> None:
        self.set_active(key)
        self.navigate.emit(key)

    def set_active(self, key: str) -> None:
        for name, button in self.buttons.items():
            button.set_active(name == key)

    def set_engine_info(self, info: Mapping[str, Any] | None) -> None:
        self.engine_box.set_info(info)

    def set_resolved_theme(self, mode: str) -> None:
        dark = str(mode).lower() != "light"
        icon = "sun" if dark else "moon"
        tooltip = "Switch to light theme" if dark else "Switch to dark theme"
        for button in (self.theme_button_expanded, self.theme_button_collapsed):
            button.set_icon(icon)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)

    # --------------------------------------------------------------- collapse
    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    def toggle(self, *_: Any) -> None:
        self.set_collapsed(not self._collapsed, animate=True, notify=True)

    def _apply_collapsed_visuals(self) -> None:
        self.brand.set_collapsed(self._collapsed)
        self.section_label.setVisible(not self._collapsed)
        for button in self.buttons.values():
            button.set_collapsed(self._collapsed)
        self.engine_box.set_collapsed(self._collapsed)
        self.expanded_bottom.setVisible(not self._collapsed)
        self.collapsed_bottom.setVisible(self._collapsed)

    def set_collapsed(self, collapsed: bool, *, animate: bool = True, notify: bool = False) -> None:
        collapsed = bool(collapsed)
        target = SIDEBAR_COLLAPSED_WIDTH if collapsed else SIDEBAR_WIDTH
        if collapsed == self._collapsed and self.width() == target:
            return
        changed = collapsed != self._collapsed
        self._collapsed = collapsed
        self._apply_collapsed_visuals()
        if self._width_group is not None:
            try:
                self._width_group.stop()
            except RuntimeError:
                pass
            self._width_group = None
        if animate and motion_enabled() and motion_duration(220) > 0:
            group = QParallelAnimationGroup(self)
            for prop in (b"minimumWidth", b"maximumWidth"):
                animation = QPropertyAnimation(self, prop, group)
                animation.setDuration(220)
                animation.setStartValue(self.width())
                animation.setEndValue(target)
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                group.addAnimation(animation)
            group.finished.connect(lambda: self.setFixedWidth(target))
            self._width_group = group
            group.start()
        else:
            self.setFixedWidth(target)
        if notify and changed:
            self.collapsedChanged.emit(collapsed)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, QColor(tokens.surface))
        gradient.setColorAt(0.55, QColor(tokens.bg_alt))
        gradient.setColorAt(1.0, QColor(tokens.bg))
        painter.fillRect(self.rect(), gradient)
        painter.setPen(QPen(QColor(tokens.border), 1.0))
        painter.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
        # A faint accent wash at the top gives the rail some depth.
        wash = QColor(lighten(tokens.accent, 0.1))
        wash.setAlphaF(0.10 if tokens.is_dark else 0.07)
        gradient2 = QLinearGradient(0, 0, 0, 190)
        gradient2.setColorAt(0.0, wash)
        transparent = QColor(wash)
        transparent.setAlphaF(0.0)
        gradient2.setColorAt(1.0, transparent)
        painter.fillRect(0, 0, self.width() - 1, 190, gradient2)
        painter.end()

    def shutdown(self) -> None:
        if self._width_group is not None:
            try:
                self._width_group.stop()
            except RuntimeError:
                pass
