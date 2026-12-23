"""Motion helpers: every animation in the UI goes through this module.

The effective motion switch is ``appearance.animations and not appearance.reduced_motion``.
When it is off, :class:`Anim` jumps straight to the target value and the
one-shot animation helpers do not create a ``QPropertyAnimation`` at all — the
UI stays fully functional, just instant.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QByteArray, QEasingCurve, QObject, QPropertyAnimation, Signal
from PySide6.QtCore import QAbstractAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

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
