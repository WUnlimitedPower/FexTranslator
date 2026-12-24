"""Lightweight QPainter charts for the Style Analyzer and Dashboard.

Every graph is a plain QWidget with a custom ``paintEvent``: no WebEngine, no
QChart, no GPU effects.  Values are always the real data handed in by the
caller; an empty graph says so instead of drawing invented numbers.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Sequence

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, Property
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from fex.gui.animations.motion import Anim, duration as motion_duration, motion_enabled
from fex.gui.fonts import make_font
from fex.gui.formatting import quality_status_label
from fex.gui.themes.state import current_font_sizes, current_tokens
from fex.gui.widgets.base import token_color, watch_theme


def _tone(tokens: Any, tone: str) -> str:
    return {
        "accent": tokens.accent,
        "success": tokens.success,
        "warning": tokens.warning,
        "danger": tokens.danger,
        "info": tokens.info,
        "violet": tokens.violet,
        "neutral": tokens.muted,
    }.get(str(tone), tokens.accent)


def _quality_tone(score: float | None, accept: float, review: float) -> str:
    if score is None:
        return "neutral"
    if score >= accept:
        return "success"
    if score >= review:
        return "warning"
    return "danger"


class QualityGauge(QWidget):
    """Animated 240° quality score gauge with status text in the middle."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._score: float | None = None
        self._shown = 0.0
        self._status = ""
        self._accept = 80.0
        self._review = 60.0
        self._anim = Anim(self, "shownScore")
        self.setMinimumSize(230, 205)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(205)
        watch_theme(self)

    def _get_shown(self) -> float:
        return self._shown

    def _set_shown(self, value: float) -> None:
        self._shown = max(0.0, min(100.0, float(value)))
        self.update()

    shownScore = Property(float, _get_shown, _set_shown)

    def set_result(
        self,
        score: float | None,
        status: str = "",
        *,
        accept: float = 80.0,
        review: float = 60.0,
        animate: bool = True,
    ) -> None:
        self._accept, self._review = float(accept), float(review)
        self._status = str(status or "")
        if score is None:
            self._anim.stop()
            self._score = None
            self._shown = 0.0
            self.update()
            return
        self._score = max(0.0, min(100.0, float(score)))
        if not animate or not motion_enabled():
            self._anim.stop()
            self._shown = self._score
            self.update()
        else:
            current = self._shown
            self._anim.to(self._score, 850, QEasingCurve.Type.OutCubic, start=current)

    def score(self) -> float | None:
        return self._score

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width, height = self.width(), self.height()
        cx = width / 2.0
        cy = height * 0.62
        radius = min(width * 0.36, height * 0.42)
        rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        pen_width = max(12.0, radius * 0.20)
        start_angle = 210.0
        sweep_total = -240.0

        track_pen = QPen(QColor(tokens.surface3), pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawArc(rect, int(start_angle * 16), int(sweep_total * 16))

        if self._score is not None:
            tone = _quality_tone(self._score, self._accept, self._review)
            colour = QColor(_tone(tokens, tone))
            value_pen = QPen(colour, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(value_pen)
            sweep = sweep_total * (self._shown / 100.0)
            if abs(sweep) > 0.2:
                painter.drawArc(rect, int(start_angle * 16), int(sweep * 16))

        # Centre text.
        fonts = current_font_sizes()
        if self._score is not None:
            value_font = make_font(max(38, int(fonts.get("h1", 26) * 1.65)), QFont.Weight.Bold)
            painter.setFont(value_font)
            painter.setPen(QColor(tokens.text))
            value_text = f"{self._score:.0f}"
            metrics = QFontMetricsF(value_font)
            value_width = metrics.horizontalAdvance(value_text)
            value_rect = QRectF(cx - value_width / 2.0 - 13, cy - metrics.height() * 0.78, value_width, metrics.height())
            painter.drawText(value_rect, int(Qt.AlignmentFlag.AlignCenter), value_text)
            small_font = make_font(max(11, fonts.get("caption", 11)), QFont.Weight.Medium)
            painter.setFont(small_font)
            painter.setPen(QColor(tokens.muted))
            painter.drawText(
                QRectF(value_rect.right() - 2, value_rect.bottom() - 19, 26, 18),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                "/100",
            )
            status_text = (
                quality_status_label(self._status)
                if self._status
                else {80.0: "Acceptable"}.get(0.0, "")
            )
            if not status_text:
                tone = _quality_tone(self._score, self._accept, self._review)
                status_text = {
                    "success": "Acceptable",
                    "warning": "Needs review",
                    "danger": "Not acceptable",
                }.get(tone, "")
            status_font = make_font(max(12, int(fonts.get("body", 13))), QFont.Weight.DemiBold)
            painter.setFont(status_font)
            painter.setPen(QColor(_tone(tokens, _quality_tone(self._score, self._accept, self._review))))
            painter.drawText(
                QRectF(cx - 100, cy + metrics.height() * 0.36, 200, 24),
                int(Qt.AlignmentFlag.AlignCenter),
                status_text,
            )
        else:
            font = make_font(max(16, fonts.get("h2", 18)), QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(tokens.muted))
            painter.drawText(
                QRectF(cx - 105, cy - 24, 210, 24),
                int(Qt.AlignmentFlag.AlignCenter),
                "Not checked yet",
            )
            small_font = make_font(max(11, fonts.get("caption", 11)))
            painter.setFont(small_font)
            painter.setPen(QColor(tokens.faint))
            painter.drawText(
                QRectF(cx - 110, cy + 2, 220, 20),
                int(Qt.AlignmentFlag.AlignCenter),
                "Run a check to see the score",
            )
        painter.end()


class RingChart(QWidget):
    """Animated donut for style percentages."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._segments: list[tuple[str, float, str]] = []
        self._center_title = ""
        self._center_subtitle = ""
        self._reveal = 1.0
        self._anim = Anim(self, "reveal")
        self.setMinimumSize(220, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        watch_theme(self)

    def _get_reveal(self) -> float:
        return self._reveal

    def _set_reveal(self, value: float) -> None:
        self._reveal = max(0.0, min(1.0, float(value)))
        self.update()

    reveal = Property(float, _get_reveal, _set_reveal)

    def set_segments(
        self,
        segments: Sequence[tuple[str, float, str]],
        *,
        center_title: str = "",
        center_subtitle: str = "",
        animate: bool = True,
    ) -> None:
        self._segments = [(str(label), max(0.0, float(value)), str(colour)) for label, value, colour in segments]
        self._center_title = center_title
        self._center_subtitle = center_subtitle
        if animate and motion_enabled():
            self._reveal = 0.0
            self._anim.to(1.0, 800, QEasingCurve.Type.OutCubic, start=0.0)
        else:
            self._anim.stop()
            self._reveal = 1.0
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        size = min(self.width(), self.height())
        cx, cy = self.width() / 2.0, self.height() / 2.0
        radius = size * 0.34
        thickness = max(18.0, size * 0.095)
        rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        painter.setPen(QPen(QColor(tokens.surface3), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        painter.drawEllipse(rect)

        total = sum(value for _label, value, _colour in self._segments)
        if total <= 0:
            painter.end()
            return
        gap = 2.0 if len([s for s in self._segments if s[1] > 0]) > 1 else 0.0
        start = 90.0
        for _label, value, colour in self._segments:
            if value <= 0:
                continue
            sweep = -(value / total) * 360.0 * self._reveal
            if abs(sweep) < 0.1:
                continue
            arc_sweep = sweep - gap if abs(sweep) > gap * 2 else sweep
            pen = QPen(QColor(colour), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect, int((start - gap / 2.0) * 16), int(arc_sweep * 16))
            start += sweep

        # Centre labels.
        fonts = current_font_sizes()
        title_font = make_font(max(15, fonts.get("h3", 14)), QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor(tokens.text))
        title_metrics = QFontMetricsF(title_font)
        title = title_metrics.elidedText(self._center_title, Qt.TextElideMode.ElideRight, int(radius * 1.7))
        painter.drawText(
            QRectF(cx - radius, cy - 22, radius * 2, 26),
            int(Qt.AlignmentFlag.AlignCenter),
            title,
        )
        if self._center_subtitle:
            sub_font = make_font(max(10, fonts.get("caption", 11)))
            painter.setFont(sub_font)
            painter.setPen(QColor(tokens.muted))
            painter.drawText(
                QRectF(cx - radius, cy + 5, radius * 2, 20),
                int(Qt.AlignmentFlag.AlignCenter),
                self._center_subtitle,
            )
        painter.end()


class MeterRow(QWidget):
    """Label + value + animated horizontal meter (CPU, RAM, percentages)."""

    def __init__(
        self,
        label: str,
        *,
        tone: str = "accent",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._label = str(label)
        self._tone = tone
        self._value = 0.0
        self._shown = 0.0
        self._value_text = "—"
        self._anim = Anim(self, "shownValue")
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        watch_theme(self)

    def _get_shown(self) -> float:
        return self._shown

    def _set_shown(self, value: float) -> None:
        self._shown = max(0.0, min(1.0, float(value)))
        self.update()

    shownValue = Property(float, _get_shown, _set_shown)

    def set_value(self, value: float | None, value_text: str | None = None, *, animate: bool = True) -> None:
        if value is None:
            self._value = 0.0
            self._value_text = value_text or "N/A"
            self._anim.stop()
            self._shown = 0.0
            self.update()
            return
        self._value = max(0.0, min(1.0, float(value)))
        self._value_text = value_text if value_text is not None else f"{self._value * 100:.0f}%"
        if animate and motion_enabled():
            self._anim.to(self._value, 520, QEasingCurve.Type.OutCubic)
        else:
            self._anim.stop()
            self._shown = self._value
            self.update()

    def set_label(self, text: str) -> None:
        self._label = str(text)
        self.update()

    def value_text(self) -> str:
        return self._value_text

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fonts = current_font_sizes()
        font = make_font(max(11, fonts.get("small", 12)))
        painter.setFont(font)
        width = self.width()
        painter.setPen(QColor(tokens.text))
        label_metrics = QFontMetricsF(font)
        elided = label_metrics.elidedText(self._label, Qt.TextElideMode.ElideRight, int(width * 0.68))
        painter.drawText(QRectF(0, 0, width * 0.7, 20), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)
        painter.setPen(QColor(tokens.muted))
        painter.drawText(
            QRectF(width * 0.4, 0, width * 0.6, 20),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            self._value_text,
        )
        track = QRectF(0, 25, width, 7)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens.surface3))
        painter.drawRoundedRect(track, 3.5, 3.5)
        fill_width = track.width() * self._shown
        if fill_width > 0.5:
            colour = _tone(tokens, self._tone)
            gradient = QLinearGradient(track.topLeft(), track.topRight())
            gradient.setColorAt(0.0, QColor(colour))
            gradient.setColorAt(1.0, QColor(colour))
            painter.setBrush(gradient)
            painter.drawRoundedRect(QRectF(track.left(), track.top(), max(fill_width, 6.0), track.height()), 3.5, 3.5)
        painter.end()


class MiniBarChart(QWidget):
    """Animated bar chart for recent hext activity (no fake filler bars)."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        empty_text: str = "No recent activity yet.",
        height: int = 190,
    ) -> None:
        super().__init__(parent)
        self._labels: list[str] = []
        self._values: list[float] = []
        self._empty_text = empty_text
        self._reveal = 1.0
        self._anim = Anim(self, "reveal")
        self._suffix = ""
        self.setMinimumHeight(height)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        watch_theme(self)

    def _get_reveal(self) -> float:
        return self._reveal

    def _set_reveal(self, value: float) -> None:
        self._reveal = max(0.0, min(1.0, float(value)))
        self.update()

    reveal = Property(float, _get_reveal, _set_reveal)

    def set_data(
        self,
        labels: Sequence[str],
        values: Sequence[float | None],
        *,
        animate: bool = True,
        suffix: str = "",
    ) -> None:
        self._suffix = suffix
        clean_labels: list[str] = []
        clean_values: list[float] = []
        for index, value in enumerate(values):
            if value is None:
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(number):
                continue
            clean_labels.append(str(labels[index]) if index < len(labels) else "")
            clean_values.append(max(0.0, number))
        self._labels = clean_labels
        self._values = clean_values
        if clean_values and animate and motion_enabled():
            self._reveal = 0.0
            self._anim.to(1.0, 700, QEasingCurve.Type.OutCubic, start=0.0)
        else:
            self._anim.stop()
            self._reveal = 1.0
        self.update()

    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fonts = current_font_sizes()
        if not self._values:
            font = make_font(max(11, fonts.get("small", 12)))
            painter.setFont(font)
            painter.setPen(QColor(tokens.faint))
            painter.drawText(
                QRectF(self.rect()),
                int(Qt.AlignmentFlag.AlignCenter),
                self._empty_text,
            )
            painter.end()
            return
        left, right, top, bottom = 6.0, 6.0, 22.0, 22.0
        plot = QRectF(left, top, self.width() - left - right, self.height() - top - bottom)
        max_value = max(self._values) or 1.0
        small_font = make_font(max(9, fonts.get("tiny", 10)))
        painter.setFont(small_font)
        # Horizontal guide lines.
        guide_pen = QPen(QColor(tokens.border), 1.0, Qt.PenStyle.DashLine)
        guide_pen.setDashPattern([2, 4])
        for fraction in (0.0, 0.5, 1.0):
            y = plot.bottom() - plot.height() * fraction
            painter.setPen(guide_pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        count = len(self._values)
        slot = plot.width() / count
        bar_width = max(8.0, min(34.0, slot * 0.56))
        gradient_top = QColor(tokens.accent)
        gradient_bottom = QColor(tokens.accent)
        gradient_bottom.setAlphaF(0.38)
        label_metrics = QFontMetricsF(small_font)
        for index, (label, value) in enumerate(zip(self._labels, self._values)):
            # Stagger the growth so each bar rises just after the previous one.
            progress = max(0.0, min(1.0, (self._reveal * (count + 2.0) - index) / 2.0))
            progress = 1.0 - (1.0 - progress) ** 3
            height = (value / max_value) * plot.height() * progress
            x = plot.left() + slot * index + (slot - bar_width) / 2.0
            bar = QRectF(x, plot.bottom() - height, bar_width, max(height, 0.0))
            if height > 0.5:
                gradient = QLinearGradient(bar.topLeft(), bar.bottomLeft())
                gradient.setColorAt(0.0, gradient_top)
                gradient.setColorAt(1.0, gradient_bottom)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                radius = min(5.0, bar_width / 2.0)
                path = QPainterPath()
                path.addRoundedRect(bar, radius, radius)
                painter.drawPath(path)
            if count <= 8:
                painter.setPen(QColor(tokens.faint))
                painter.drawText(
                    QRectF(x + bar_width / 2.0 - 24, plot.bottom() + 3.0, 48, 18),
                    int(Qt.AlignmentFlag.AlignCenter),
                    label_metrics.elidedText(label, Qt.TextElideMode.ElideRight, 44),
                )
                if height > 24:
                    painter.setPen(QColor(tokens.muted))
                    value_text = f"{value:.0f}{self._suffix}"
                    painter.drawText(
                        QRectF(x - 8.0, bar.top() - 19.0, bar_width + 16.0, 17.0),
                        int(Qt.AlignmentFlag.AlignCenter),
                        value_text,
                    )
        painter.end()


class LineChart(QWidget):
    """Rolling two-series line chart (system CPU% and RAM%)."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        max_points: int = 60,
        height: int = 170,
        empty_text: str = "Collecting live metrics…",
    ) -> None:
        super().__init__(parent)
        self._cpu: list[float | None] = []
        self._ram: list[float | None] = []
        self._max_points = max(2, int(max_points))
        self._empty_text = empty_text
        self._reveal = 1.0
        self._anim = Anim(self, "reveal")
        self._has_data = False
        self.setMinimumHeight(height)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        watch_theme(self)

    def _get_reveal(self) -> float:
        return self._reveal

    def _set_reveal(self, value: float) -> None:
        self._reveal = max(0.0, min(1.0, float(value)))
        self.update()

    reveal = Property(float, _get_reveal, _set_reveal)

    def set_data(
        self,
        cpu: Sequence[float | None],
        ram: Sequence[float | None],
        *,
        animate: bool | None = None,
    ) -> None:
        self._cpu = [None if value is None else max(0.0, min(100.0, float(value))) for value in cpu][-self._max_points :]
        self._ram = [None if value is None else max(0.0, min(100.0, float(value))) for value in ram][-self._max_points :]
        has_data = any(value is not None for value in self._cpu) or any(value is not None for value in self._ram)
        if animate is None:
            animate = has_data and not self._has_data
        if animate and motion_enabled():
            self._anim.to(1.0, 900, QEasingCurve.Type.OutCubic, start=0.0)
            self._reveal = 0.0
        else:
            self._anim.stop()
            self._reveal = 1.0
        self._has_data = self._has_data or has_data
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fonts = current_font_sizes()
        if not any(value is not None for value in self._cpu + self._ram):
            font = make_font(max(11, fonts.get("small", 12)))
            painter.setFont(font)
            painter.setPen(QColor(tokens.faint))
            painter.drawText(QRectF(self.rect()), int(Qt.AlignmentFlag.AlignCenter), self._empty_text)
            painter.end()
            return
        left, right, top, bottom = 34.0, 10.0, 10.0, 16.0
        plot = QRectF(left, top, self.width() - left - right, self.height() - top - bottom)
        small_font = make_font(max(9, fonts.get("tiny", 10)))
        painter.setFont(small_font)
        guide = QPen(QColor(tokens.border), 1.0, Qt.PenStyle.DashLine)
        guide.setDashPattern([2, 4])
        for fraction in (0.0, 0.5, 1.0):
            y = plot.bottom() - plot.height() * fraction
            painter.setPen(guide)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(tokens.faint))
            painter.drawText(
                QRectF(0, y - 8, left - 6, 16),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                f"{int(fraction * 100)}%",
            )

        def points(series: Sequence[float | None]) -> list[QPointF]:
            result: list[QPointF] = []
            count = len(series)
            if count == 0:
                return result
            for index, value in enumerate(series):
                if value is None:
                    continue
                x = plot.left() + (self._max_points - count + index) / max(1, self._max_points - 1) * plot.width()
                y = plot.bottom() - (value / 100.0) * plot.height()
                # Reveal the line from left to right.
                visible_x = plot.left() + (x - plot.left()) * self._reveal
                result.append(QPointF(min(x, visible_x), y) if self._reveal < 1.0 else QPointF(x, y))
            return result

        cpu_points = points(self._cpu)
        ram_points = points(self._ram)

        def draw_series(series_points: list[QPointF], colour: str, fill: bool) -> None:
            if not series_points:
                return
            path = QPainterPath()
            path.moveTo(series_points[0])
            for point in series_points[1:]:
                path.lineTo(point)
            if fill and len(series_points) > 1:
                area = QPainterPath(path)
                area.lineTo(series_points[-1].x(), plot.bottom())
                area.lineTo(series_points[0].x(), plot.bottom())
                area.closeSubpath()
                gradient = QLinearGradient(0, plot.top(), 0, plot.bottom())
                top_colour = QColor(colour)
                top_colour.setAlphaF(0.18)
                bottom_colour = QColor(colour)
                bottom_colour.setAlphaF(0.0)
                gradient.setColorAt(0.0, top_colour)
                gradient.setColorAt(1.0, bottom_colour)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                painter.drawPath(area)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(colour), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawEllipse(series_points[-1], 3.0, 3.0)

        draw_series(ram_points, tokens.violet, fill=False)
        draw_series(cpu_points, tokens.accent, fill=True)
        painter.end()
