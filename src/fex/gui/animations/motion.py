"""Motion helpers: every animation in the UI goes through this module.

The effective motion switch is ``appearance.animations and not appearance.reduced_motion``.
When it is off, :class:`Anim` jumps straight to the target value and the
one-shot animation helpers do not create a ``QPropertyAnimation`` at all — the
UI stays fully functional, just instant.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import (
    QAbstractAnimation,
    QByteArray,
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
    QPointF,
    Property,
    QPropertyAnimation,
    QRectF,
    Signal,
)
from PySide6.QtWidgets import QGraphicsEffect, QGraphicsOpacityEffect, QWidget

_enabled = True


class MotionBus(QObject):
    changed = Signal(bool)


motion_bus = MotionBus()


def motion_enabled() -> bool:
    return _enabled


def set_motion_enabled(enabled: bool) -> None:
    """Set the effective motion switch (idempotent)."""
    global _enabled
    value = bool(enabled)
    if value != _enabled:
        _enabled = value
        motion_bus.changed.emit(value)


def effective_motion(animations: bool, reduced_motion: bool) -> bool:
    """Reduced motion always wins over the animations preference."""
    return bool(animations) and not bool(reduced_motion)


def duration(ms: int) -> int:
    return int(ms) if _enabled else 0


class Anim:
    """A retargetable single-property animation.

    ``Anim(widget, "hoverProgress").to(1.0, 140)`` animates the Qt property
    (declared with ``Property``) and immediately jumps when motion is off.
    """

    def __init__(self, target: QObject, prop: str) -> None:
        self.target = target
        self.prop = prop
        self._animation: QPropertyAnimation | None = None

    @property
    def animation(self) -> QPropertyAnimation | None:
        return self._animation

    def stop(self) -> None:
        if self._animation is not None:
            try:
                self._animation.stop()
            except RuntimeError:
                pass
            self._animation = None

    def to(
        self,
        end: Any,
        ms: int = 180,
        easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
        *,
        start: Any = None,
        on_finished: Callable[[], None] | None = None,
    ) -> QPropertyAnimation | None:
        if not _enabled or int(ms) <= 0:
            self.stop()
            self.target.setProperty(self.prop, end)
            if on_finished is not None:
                on_finished()
            return None
        current = self.target.property(self.prop) if start is None else start
        if self._animation is not None:
            try:
                self._animation.stop()
            except RuntimeError:
                self._animation = None
        animation = QPropertyAnimation(self.target, QByteArray(self.prop.encode("ascii")), self.target)
        animation.setDuration(int(ms))
        animation.setStartValue(current)
        animation.setEndValue(end)
        animation.setEasingCurve(easing)
        if on_finished is not None:
            animation.finished.connect(on_finished)
        self._animation = animation
        animation.start(QAbstractAnimation.DeletionPolicy.KeepWhenStopped)
        return animation


def make_opacity(widget: QWidget, value: float = 0.0) -> QGraphicsOpacityEffect:
    """Attach a lightweight opacity effect and return it."""
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(value)
    widget.setGraphicsEffect(effect)
    return effect


def fade_in(widget: QWidget, ms: int = 220, start: float = 0.0, on_finished: Callable[[], None] | None = None) -> QPropertyAnimation | None:
    """Fade a widget in; instant when motion is disabled."""
    effect = widget.graphicsEffect()
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = make_opacity(widget, 1.0 if not _enabled else start)
    if not _enabled:
        effect.setOpacity(1.0)
        if on_finished is not None:
            on_finished()
        return None
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(int(ms))
    animation.setStartValue(effect.opacity())
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    if on_finished is not None:
        animation.finished.connect(on_finished)
    animation.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return animation


class SlideFadeEffect(QGraphicsEffect):
    """Translate + fade a widget's rendering without touching its layout.

    Used for page transitions and lightweight panel reveals.  ``offset`` is
    the vertical displacement in pixels (positive = starts lower, slides up),
    ``opacity`` is 0..1.  Both are Qt properties so they can be driven by
    :class:`QPropertyAnimation` inside a :class:`QParallelAnimationGroup`.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._offset = 0.0
        self._opacity = 1.0

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    def _get_opacity(self) -> float:
        return self._opacity

    def _set_opacity(self, value: float) -> None:
        self._opacity = max(0.0, min(1.0, float(value)))
        self.update()

    offset = Property(float, _get_offset, _set_offset)
    opacity = Property(float, _get_opacity, _set_opacity)

    def boundingRectFor(self, rect: QRectF) -> QRectF:  # noqa: N802 - Qt API name
        margin = abs(self._offset) + 2.0
        return QRectF(rect).adjusted(0.0, -margin, 0.0, margin)

    def draw(self, painter: Any) -> None:  # Qt virtual
        pixmap = self.sourcePixmap()
        if pixmap is None or pixmap.isNull():
            return
        painter.save()
        painter.setOpacity(self._opacity)
        painter.drawPixmap(QPointF(0.0, self._offset), pixmap)
        painter.restore()


def page_transition(
    widget: QWidget,
    ms: int = 210,
    offset: float = 18.0,
    on_finished: Callable[[], None] | None = None,
) -> QParallelAnimationGroup | None:
    """Fade + slide ``widget`` in using real Qt animations.

    Returns the running :class:`QParallelAnimationGroup`, or ``None`` when
    motion is disabled (the widget is shown instantly in that case).
    """
    if widget is None:
        if on_finished is not None:
            on_finished()
        return None
    previous = getattr(widget, "_fex_transition", None)
    if previous is not None:
        try:
            previous.stop()
        except RuntimeError:
            pass
        widget._fex_transition = None  # type: ignore[attr-defined]
    if not _enabled or int(ms) <= 0:
        try:
            widget.setGraphicsEffect(None)
        except RuntimeError:
            pass
        if on_finished is not None:
            on_finished()
        return None
    effect = SlideFadeEffect(widget)
    effect._set_offset(float(offset))
    effect._set_opacity(0.0)
    widget.setGraphicsEffect(effect)

    group = QParallelAnimationGroup(widget)
    slide = QPropertyAnimation(effect, b"offset", group)
    slide.setDuration(int(ms))
    slide.setStartValue(float(offset))
    slide.setEndValue(0.0)
    slide.setEasingCurve(QEasingCurve.Type.OutCubic)
    fade = QPropertyAnimation(effect, b"opacity", group)
    fade.setDuration(int(ms))
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(slide)
    group.addAnimation(fade)

    def _cleanup() -> None:
        try:
            if widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)
        except RuntimeError:
            pass
        try:
            widget._fex_transition = None  # type: ignore[attr-defined]
        except RuntimeError:
            pass
        if on_finished is not None:
            on_finished()

    group.finished.connect(_cleanup)
    widget._fex_transition = group  # type: ignore[attr-defined]
    group.start()
    return group


def slide_in_from_right(
    widget: QWidget,
    ms: int = 240,
    distance: int = 26,
    on_finished: Callable[[], None] | None = None,
) -> QPropertyAnimation | None:
    """Fade/slide a transient widget (e.g. a toast) in from the right."""
    if not _enabled or int(ms) <= 0:
        widget.setGraphicsEffect(None)
        if on_finished is not None:
            on_finished()
        return None
    effect = widget.graphicsEffect()
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = make_opacity(widget, 0.0)
    effect.setOpacity(0.0)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(int(ms))
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    if on_finished is not None:
        animation.finished.connect(on_finished)
    animation.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return animation
