"""Progress, toasts and expandable panels."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QTimer,
    QVariantAnimation,
    Qt,
    Property,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fex.gui.animations.motion import Anim, motion_enabled
from fex.gui.themes.state import current_tokens
from fex.gui.widgets.base import IconBadge, label, watch_theme
from fex.gui.widgets.buttons import FexButton


class FexProgressBar(QWidget):
    """Thin progress bar with a QPropertyAnimation-driven fill and shimmer."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 8) -> None:
        super().__init__(parent)
        self._height = int(height)
        self._value = 0.0
        self._shown = 0.0
        self._indeterminate = False
        self._phase = 0.0
        self._anim = Anim(self, "shownValue")
        self._shimmer: QVariantAnimation | None = None
        self.setFixedHeight(self._height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        watch_theme(self)

    def _get_shown(self) -> float:
        return self._shown

    def _set_shown(self, value: float) -> None:
        self._shown = max(0.0, min(1.0, float(value)))
        self.update()

    shownValue = Property(float, _get_shown, _set_shown)

    def _get_phase(self) -> float:
        return self._phase

    def _set_phase(self, value: float) -> None:
        self._phase = float(value)
        self.update()

    phase = Property(float, _get_phase, _set_phase)

    @property
    def value(self) -> float:
        return self._value

    def set_value(self, value: float) -> None:
        self._value = max(0.0, min(1.0, float(value or 0.0)))
        self._anim.to(self._value, 240, QEasingCurve.Type.OutCubic)

    def reset(self) -> None:
        self._anim.stop()
        self._value = 0.0
        self._shown = 0.0
        self.update()

    def set_indeterminate(self, active: bool) -> None:
        active = bool(active)
        if active == self._indeterminate:
            return
        self._indeterminate = active
        if active:
            self._start_shimmer()
        else:
            self._stop_shimmer()
        self.update()

    def is_indeterminate(self) -> bool:
        return self._indeterminate

    def _start_shimmer(self) -> None:
        self._stop_shimmer()
        if not motion_enabled():
            self._phase = 0.35
            return
        animation = QVariantAnimation(self)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setDuration(1250)
        animation.setLoopCount(-1)
        animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        animation.valueChanged.connect(self._on_phase)
        self._shimmer = animation
        animation.start()

    def _on_phase(self, value: Any) -> None:
        try:
            self._phase = float(value)
            self.update()
        except RuntimeError:
            pass

    def _stop_shimmer(self) -> None:
        if self._shimmer is not None:
            try:
                self._shimmer.stop()
                self._shimmer.deleteLater()
            except RuntimeError:
                pass
            self._shimmer = None

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        self._stop_shimmer()
        super().hideEvent(event)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if self._indeterminate and self._shimmer is None:
            self._start_shimmer()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.0, 0.5, 0.0, -0.5)
        radius = rect.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens.surface3))
        painter.drawRoundedRect(rect, radius, radius)
        painter.setClipRect(rect)
        if self._indeterminate:
            chunk_width = max(rect.width() * 0.34, rect.height() * 2.0)
            travel = rect.width() + chunk_width
            x = rect.left() - chunk_width + travel * self._phase
            chunk = QRectF(x, rect.top(), chunk_width, rect.height())
        else:
            if self._shown <= 0.0001:
                painter.end()
                return
            chunk = QRectF(rect.left(), rect.top(), max(rect.width() * self._shown, rect.height()), rect.height())
        gradient = QLinearGradient(chunk.topLeft(), chunk.topRight())
        gradient.setColorAt(0.0, QColor(tokens.accent))
        gradient.setColorAt(1.0, QColor(tokens.accent_hover))
        painter.setBrush(gradient)
        painter.drawRoundedRect(chunk, radius, radius)
        painter.end()


# ---------------------------------------------------------------------------
# Toasts
# ---------------------------------------------------------------------------
_TOAST_KINDS = {
    "info": ("accent", "info"),
    "success": ("success", "check"),
    "warning": ("warning", "warning"),
    "error": ("danger", "warning"),
}


class Toast(QWidget):
    """A single transient notification card."""

    def __init__(self, text: str, kind: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.kind = kind if kind in _TOAST_KINDS else "info"
        tone, icon = _TOAST_KINDS[self.kind]
        self._tone = tone
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity_effect)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 16, 12)
        layout.setSpacing(11)
        self.badge = IconBadge(icon, tone, 30)
        layout.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        self.text_label = QLabel(str(text or ""))
        self.text_label.setProperty("role", "body")
        self.text_label.setWordWrap(True)
        self.text_label.setMaximumWidth(330)
        self.text_label.setStyleSheet("background: transparent;")
        layout.addWidget(self.text_label, 1)
        self._timer: QTimer | None = None
        self._group: QParallelAnimationGroup | None = None
        self._target_pos = QPoint(0, 0)
        self.setFixedWidth(386)
        self.adjustSize()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        color = getattr(tokens, self._tone, tokens.accent)
        painter.setPen(QPen(QColor(color), 1.0))
        from fex.gui.widgets.base import token_color

        fill = QColor(tokens.surface)
        fill.setAlphaF(0.98)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect.adjusted(0, 0, 0, -2), 14.0, 14.0)
        # Coloured accent strip on the left edge.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(token_color(color, 0.9))
        painter.drawRoundedRect(QRectF(rect.left() + 0.0, rect.top() + 9.0, 3.0, rect.height() - 20.0), 1.5, 1.5)
        painter.end()


class ToastManager(QObject):
    """Stacks toasts in the bottom-right corner of the host window."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.host = host
        self._toasts: list[Toast] = []
        self.margin = 22
        self.spacing = 10

    def toasts(self) -> list[Toast]:
        return list(self._toasts)

    def count(self) -> int:
        return len(self._toasts)

    def show(self, text: str, kind: str = "info", timeout: int = 3400) -> Toast:
        text = str(text or "").strip()
        if not text:
            text = "Done."
        # Keep at most three visible toasts; retire the oldest one quietly.
        while len(self._toasts) >= 3:
            oldest = self._toasts[0]
            self._remove_now(oldest)
        toast = Toast(text, kind, self.host)
        toast.setVisible(False)
        self._toasts.append(toast)
        self.reposition(animate=False)
        target = QPoint(toast._target_pos)
        toast.move(target.x() + 34, target.y())
        toast.show()
        toast._opacity_effect.setOpacity(0.0)
        group = QParallelAnimationGroup(toast)
        slide = QPropertyAnimation(toast, b"pos", group)
        slide.setDuration(240)
        slide.setStartValue(QPoint(target.x() + 34, target.y()))
        slide.setEndValue(target)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade = QPropertyAnimation(toast._opacity_effect, b"opacity", group)
        fade.setDuration(240)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(slide)
        group.addAnimation(fade)
        toast._group = group
        if motion_enabled():
            group.start()
        else:
            toast.move(target)
            toast._opacity_effect.setOpacity(1.0)
        if timeout and int(timeout) > 0:
            timer = QTimer(toast)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: self.dismiss(toast))
            timer.start(int(timeout))
            toast._timer = timer
        return toast

    def notify(self, text: str, kind: str = "info", timeout: int = 3400) -> Toast:
        return self.show(text, kind=kind, timeout=timeout)

    def reposition(self, animate: bool = True) -> None:
        if not self._toasts:
            return
        bottom = self.host.height() - self.margin
        right = self.host.width() - self.margin
        for toast in reversed(list(self._toasts)):
            try:
                height = toast.height()
                width = toast.width()
            except RuntimeError:
                continue
            x = max(8, right - width)
            y = max(8, bottom - height)
            target = QPoint(int(x), int(y))
            toast._target_pos = target
            if animate:
                group = toast._group
                if group is not None and group.state() == QParallelAnimationGroup.State.Running:
                    continue
            if toast.pos() != target:
                toast.move(target)
            bottom = y - self.spacing

    def dismiss(self, toast: Toast | None) -> None:
        if toast is None or toast not in self._toasts:
            return
        timer = getattr(toast, "_timer", None)
        if timer is not None:
            timer.stop()
        if toast._group is not None:
            try:
                toast._group.stop()
            except RuntimeError:
                pass
        group = QParallelAnimationGroup(toast)
        fade = QPropertyAnimation(toast._opacity_effect, b"opacity", group)
        fade.setDuration(180)
        fade.setStartValue(toast._opacity_effect.opacity())
        fade.setEndValue(0.0)
        slide = QPropertyAnimation(toast, b"pos", group)
        slide.setDuration(180)
        slide.setStartValue(toast.pos())
        slide.setEndValue(QPoint(toast.pos().x() + 24, toast.pos().y()))
        slide.setEasingCurve(QEasingCurve.Type.InCubic)
        group.addAnimation(fade)
        group.addAnimation(slide)
        toast._group = group
        if motion_enabled():
            group.finished.connect(lambda: self._remove_now(toast))
            group.start()
        else:
            self._remove_now(toast)

    def _remove_now(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        timer = getattr(toast, "_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
        try:
            toast.hide()
            toast.deleteLater()
        except RuntimeError:
            pass
        self.reposition()

    def clear(self) -> None:
        for toast in list(self._toasts):
            self._remove_now(toast)


# ---------------------------------------------------------------------------
# Expandable panel
# ---------------------------------------------------------------------------
class CollapsiblePanel(QWidget):
    """Header + body whose height expands/collapses with QPropertyAnimation."""

    def __init__(
        self,
        title: str,
        *,
        expanded: bool = False,
        parent: QWidget | None = None,
        icon: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._expanded = bool(expanded)
        self._animation: QPropertyAnimation | None = None
        self._title_icon = icon
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header_button = FexButton(
            title,
            icon or ("chevron_down" if expanded else "chevron_right"),
            kind="ghost",
            size="sm",
            text_align=Qt.AlignmentFlag.AlignLeft,
            parent=self,
        )
        self.header_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header_button.clicked.connect(self.toggle)
        layout.addWidget(self.header_button)
        self.body = QWidget(self)
        self.body.setObjectName("Transparent")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 10, 0, 4)
        self.body_layout.setSpacing(10)
        layout.addWidget(self.body)
        if not expanded:
            self.body.setMaximumHeight(0)
            self.body.setVisible(False)
            self.header_button.set_icon("chevron_right")

    def is_expanded(self) -> bool:
        return self._expanded

    def add_widget(self, widget: QWidget) -> None:
        self.body_layout.addWidget(widget)

    def _target_height(self) -> int:
        height = self.body_layout.sizeHint().height()
        return max(height, self.body_layout.minimumSize().height())

    def _update_icon(self) -> None:
        if self._title_icon:
            return
        self.header_button.set_icon("chevron_down" if self._expanded else "chevron_right")

    def toggle(self) -> None:
        self.set_expanded(not self._expanded, animate=True)

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        if expanded == self._expanded:
            return
        self._expanded = expanded
        self._update_icon()
        if self._animation is not None:
            try:
                self._animation.stop()
            except RuntimeError:
                pass
            self._animation = None
        target = self._target_height() if expanded else 0
        if not animate or not motion_enabled():
            self.body.setVisible(expanded)
            self.body.setMaximumHeight(16777215 if expanded else 0)
            return
        if expanded:
            self.body.setVisible(True)
            self.body.setMaximumHeight(0)
        animation = QPropertyAnimation(self.body, b"maximumHeight", self)
        animation.setDuration(230)
        animation.setStartValue(self.body.maximumHeight() if not expanded else 0)
        animation.setEndValue(target)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _finish() -> None:
            if self._expanded:
                self.body.setMaximumHeight(16777215)
            else:
                self.body.setMaximumHeight(0)
                self.body.setVisible(False)

        animation.finished.connect(_finish)
        self._animation = animation
        animation.start()
