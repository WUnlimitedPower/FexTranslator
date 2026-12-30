"""Vector icons for the Fex desktop UI, drawn with QPainter.

The application deliberately ships no icon theme dependency: every glyph is a
small set of strokes on a 24x24 canvas, rendered with antialiasing at the
requested size and colour.  This keeps the UI consistent on Linux Mint / XFCE
and lets icons follow the active theme accent without reloading bitmap assets.

Public helpers
--------------
``draw_icon(painter, name, rect, color)``
    Paint an icon directly (used by custom-painted buttons, charts, etc.).
``icon(name, color=None, size=20)``
    Build a :class:`QIcon` for native widgets / window chrome.
``brand_pixmap(size)`` / ``draw_brand(...)`` / ``app_icon()``
    The Fex mark (rounded gradient square with an F glyph and a spark).
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from fex.gui.themes.tokens import DEFAULT_ACCENT, darken, lighten

# ---------------------------------------------------------------------------
# Icon catalogue
# ---------------------------------------------------------------------------
ICON_NAMES: tuple[str, ...] = (
    "translate",
    "style",
    "quality",
    "book",
    "history",
    "dashboard",
    "settings",
    "about",
    "sun",
    "moon",
    "system",
    "copy",
    "paste",
    "trash",
    "plus",
    "edit",
    "search",
    "download",
    "upload",
    "play",
    "pause",
    "stop",
    "close",
    "check",
    "chevron_down",
    "chevron_up",
    "chevron_left",
    "chevron_right",
    "arrow_right",
    "arrow_left",
    "menu",
    "sidebar",
    "refresh",
    "cpu",
    "memory",
    "database",
    "activity",
    "folder",
    "file",
    "save",
    "warning",
    "info",
    "sparkles",
    "shield",
    "lock",
    "eye",
    "eye_off",
    "gauge",
    "timer",
    "key",
    "globe",
    "send",
    "filter",
    "external",
)


def _star(p: QPainter, cx: float, cy: float, r: float) -> None:
    """Four-point sparkle (outline)."""
    inner = r * 0.28
    path = QPainterPath()
    path.moveTo(cx, cy - r)
    path.quadTo(cx + inner, cy - inner, cx + r, cy)
    path.quadTo(cx + inner, cy + inner, cx, cy + r)
    path.quadTo(cx - inner, cy + inner, cx - r, cy)
    path.quadTo(cx - inner, cy - inner, cx, cy - r)
    path.closeSubpath()
    p.drawPath(path)


def draw_icon(
    painter: QPainter,
    name: str,
    rect: QRectF | QRectF,
    color: QColor | str,
    stroke: float = 1.75,
) -> None:
    """Draw icon ``name`` centred in ``rect`` using a 24-unit canvas."""
    rect = QRectF(rect)
    if rect.isEmpty():
        return
    color_obj = QColor(color) if not isinstance(color, QColor) else color
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = min(rect.width(), rect.height()) / 24.0
    painter.translate(
        rect.center().x() - 12.0 * scale,
        rect.center().y() - 12.0 * scale,
    )
    painter.scale(scale, scale)
    pen = QPen(color_obj, stroke)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    def line(x1: float, y1: float, x2: float, y2: float) -> None:
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def poly(points: Sequence[tuple[float, float]], closed: bool = False) -> None:
        path = QPainterPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if closed:
            path.closeSubpath()
        painter.drawPath(path)

    def rrect(x: float, y: float, w: float, h: float, r: float = 2.0) -> None:
        painter.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def ellipse(cx: float, cy: float, rx: float, ry: float | None = None) -> None:
        painter.drawEllipse(QPointF(cx, cy), rx, ry if ry is not None else rx)

    def dot(cx: float, cy: float, r: float) -> None:
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color_obj))
        painter.drawEllipse(QPointF(cx, cy), r, r)
        painter.restore()

    def arc(cx: float, cy: float, r: float, start: float, span: float) -> None:
        path = QPainterPath()
        path.arcMoveTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), start)
        path.arcTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), start, span)
        painter.drawPath(path)

    def arrow_head(x: float, y: float, dx: float, dy: float, size: float = 3.0) -> None:
        """Small chevron at (x, y) pointing along (dx, dy)."""
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        bx, by = x - ux * size, y - uy * size
        line(x, y, bx + px * size * 0.7, by + py * size * 0.7)
        line(x, y, bx - px * size * 0.7, by - py * size * 0.7)

    if name == "translate":
        rrect(2.4, 3.2, 12.4, 9.4, 2.6)
        poly([(5.2, 12.6), (5.2, 15.4), (8.8, 12.6)])
        rrect(9.2, 11.2, 12.4, 9.4, 2.6)
        poly([(18.6, 20.6), (18.6, 23.2), (15.2, 20.6)])
        poly([(5.6, 10.1), (7.6, 5.9), (9.6, 10.1)])
        line(6.35, 8.7, 8.85, 8.7)
        line(13.2, 16.5, 18.2, 16.5)
        poly([(16.2, 14.6), (18.3, 16.5), (16.2, 18.4)])
    elif name == "style":
        line(4.2, 19.8, 14.2, 9.8)
        line(14.2, 9.8, 15.4, 8.6)
        _star(painter, 17.6, 5.6, 2.5)
        _star(painter, 20.0, 11.4, 1.7)
        _star(painter, 9.6, 5.0, 1.5)
    elif name == "quality":
        path = QPainterPath()
        path.moveTo(12, 2.8)
        path.lineTo(19.4, 5.7)
        path.lineTo(19.4, 11.2)
        path.cubicTo(19.4, 15.7, 16.4, 19.3, 12, 21.2)
        path.cubicTo(7.6, 19.3, 4.6, 15.7, 4.6, 11.2)
        path.lineTo(4.6, 5.7)
        path.closeSubpath()
        painter.drawPath(path)
        poly([(8.5, 11.7), (11.0, 14.2), (15.6, 8.8)])
    elif name == "shield":
        path = QPainterPath()
        path.moveTo(12, 2.8)
        path.lineTo(19.4, 5.7)
        path.lineTo(19.4, 11.2)
        path.cubicTo(19.4, 15.7, 16.4, 19.3, 12, 21.2)
        path.cubicTo(7.6, 19.3, 4.6, 15.7, 4.6, 11.2)
        path.lineTo(4.6, 5.7)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "book":
        path = QPainterPath()
        path.moveTo(12, 6.0)
        path.cubicTo(10.0, 4.5, 7.0, 4.5, 4.0, 5.5)
        path.lineTo(4.0, 18.6)
        path.cubicTo(7.0, 17.6, 10.0, 17.9, 12, 19.3)
        path.cubicTo(14.0, 17.9, 17.0, 17.6, 20.0, 18.6)
        path.lineTo(20.0, 5.5)
        path.cubicTo(17.0, 4.5, 14.0, 4.5, 12, 6.0)
        path.closeSubpath()
        painter.drawPath(path)
        line(12, 6.0, 12, 19.3)
    elif name == "history":
        arc(12, 12, 8.4, 55, 295)
        arrow_head(17.1, 4.9, -3.0, -2.2, 3.3)
        poly([(12, 7.4), (12, 12.2), (15.3, 14.0)])
    elif name == "dashboard":
        rrect(3.2, 3.2, 7.2, 8.6, 2.0)
        rrect(13.6, 3.2, 7.2, 5.2, 2.0)
        rrect(13.6, 12.0, 7.2, 8.8, 2.0)
        rrect(3.2, 15.4, 7.2, 5.4, 2.0)
    elif name == "settings":
        for y, knob in ((6.2, 9.0), (12.0, 15.2), (17.8, 8.0)):
            line(4.2, y, 20.0, y)
            painter.setBrush(QBrush(color_obj))
            painter.drawEllipse(QPointF(knob, y), 2.15, 2.15)
            painter.setBrush(Qt.BrushStyle.NoBrush)
    elif name == "about" or name == "info":
        ellipse(12, 12, 8.9)
        line(12, 11.0, 12, 16.8)
        dot(12, 7.8, 1.15)
    elif name == "sun":
        ellipse(12, 12, 4.0)
        for index in range(8):
            angle = math.radians(index * 45)
            x1, y1 = 12 + math.cos(angle) * 6.3, 12 + math.sin(angle) * 6.3
            x2, y2 = 12 + math.cos(angle) * 8.6, 12 + math.sin(angle) * 8.6
            line(x1, y1, x2, y2)
    elif name == "moon":
        outer = QPainterPath()
        outer.addEllipse(QPointF(12, 12), 8.6, 8.6)
        cut = QPainterPath()
        cut.addEllipse(QPointF(16.6, 8.4), 7.2, 7.2)
        crescent = outer.subtracted(cut)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color_obj))
        painter.drawPath(crescent)
        painter.restore()
    elif name == "system":
        rrect(2.6, 4.0, 18.8, 12.8, 2.2)
        line(8.6, 20.2, 15.4, 20.2)
        line(12, 16.8, 12, 20.2)
    elif name == "copy":
        rrect(8.4, 8.4, 11.6, 11.6, 2.6)
        poly([(5.8, 15.6), (4.2, 15.6), (4.2, 4.4), (15.4, 4.4), (15.4, 6.0)])
    elif name == "paste":
        rrect(4.8, 4.8, 14.4, 16.2, 2.6)
        rrect(8.4, 3.0, 6.8, 3.8, 1.5)
        line(8.4, 10.6, 15.6, 10.6)
        line(8.4, 14.0, 15.6, 14.0)
        line(8.4, 17.3, 12.8, 17.3)
    elif name == "trash":
        line(4.0, 6.8, 20.0, 6.8)
        poly([(9.2, 6.8), (9.2, 4.2), (14.8, 4.2), (14.8, 6.8)])
        poly([(6.4, 6.8), (7.4, 20.4), (16.6, 20.4), (17.6, 6.8)])
        line(10.4, 10.6, 10.4, 17.0)
        line(13.6, 10.6, 13.6, 17.0)
    elif name == "plus":
        line(12, 4.6, 12, 19.4)
        line(4.6, 12, 19.4, 12)
    elif name == "edit":
        poly([(4.0, 20.0), (4.8, 15.6), (16.0, 4.4), (19.6, 8.0), (8.4, 19.2)], closed=True)
        line(13.6, 6.8, 17.2, 10.4)
    elif name == "search":
        ellipse(10.8, 10.8, 6.2)
        line(15.4, 15.4, 20.6, 20.6)
    elif name == "download":
        line(12, 3.4, 12, 15.2)
        poly([(7.4, 10.6), (12, 15.2), (16.6, 10.6)])
        line(4.0, 20.4, 20.0, 20.4)
    elif name == "upload":
        line(12, 15.6, 12, 3.8)
        poly([(7.4, 8.4), (12, 3.8), (16.6, 8.4)])
        line(4.0, 20.4, 20.0, 20.4)
    elif name == "play":
        painter.save()
        painter.setBrush(QBrush(color_obj))
        painter.setPen(Qt.PenStyle.NoPen)
        poly([(8.0, 4.8), (19.2, 12.0), (8.0, 19.2)], closed=True)
        painter.restore()
    elif name == "pause":
        line(8.6, 5.0, 8.6, 19.0)
        line(15.4, 5.0, 15.4, 19.0)
    elif name == "stop":
        painter.save()
        painter.setBrush(QBrush(color_obj))
        painter.setPen(Qt.PenStyle.NoPen)
        rrect(6.4, 6.4, 11.2, 11.2, 2.0)
        painter.restore()
    elif name == "close":
        line(5.6, 5.6, 18.4, 18.4)
        line(18.4, 5.6, 5.6, 18.4)
    elif name == "check":
        poly([(5.0, 12.6), (9.8, 17.2), (19.0, 6.8)])
    elif name == "chevron_down":
        poly([(5.6, 9.0), (12, 15.4), (18.4, 9.0)])
    elif name == "chevron_up":
        poly([(5.6, 15.0), (12, 8.6), (18.4, 15.0)])
    elif name == "chevron_left":
        poly([(15.0, 5.6), (8.6, 12), (15.0, 18.4)])
    elif name == "chevron_right":
        poly([(9.0, 5.6), (15.4, 12), (9.0, 18.4)])
    elif name == "arrow_right":
        line(4.4, 12, 19.4, 12)
        poly([(13.6, 6.2), (19.4, 12), (13.6, 17.8)])
    elif name == "arrow_left":
        line(19.6, 12, 4.6, 12)
        poly([(10.4, 6.2), (4.6, 12), (10.4, 17.8)])
    elif name == "menu":
        line(4.2, 6.6, 19.8, 6.6)
        line(4.2, 12, 19.8, 12)
        line(4.2, 17.4, 19.8, 17.4)
    elif name == "sidebar":
        rrect(3.0, 4.0, 18.0, 16.0, 2.6)
        line(9.2, 4.0, 9.2, 20.0)
    elif name == "refresh":
        arc(12, 12, 7.8, 40, 280)
        arrow_head(18.0, 6.0, -2.8, -2.2, 3.2)
    elif name == "cpu":
        rrect(6.0, 6.0, 12.0, 12.0, 2.2)
        rrect(9.6, 9.6, 4.8, 4.8, 1.0)
        for offset in (9.0, 12.0, 15.0):
            line(offset, 6.0, offset, 3.4)
            line(offset, 18.0, offset, 20.6)
            line(6.0, offset, 3.4, offset)
            line(18.0, offset, 20.6, offset)
    elif name == "memory":
        rrect(3.2, 6.8, 17.6, 9.6, 2.2)
        line(7.0, 16.4, 7.0, 19.4)
        line(11.0, 16.4, 11.0, 19.4)
        line(15.0, 16.4, 15.0, 19.4)
        line(19.0, 16.4, 19.0, 19.4)
        line(7.0, 9.6, 7.0, 13.6)
        line(17.0, 9.6, 17.0, 13.6)
    elif name == "database":
        ellipse(12, 5.6, 7.2, 2.9)
        line(4.8, 5.6, 4.8, 17.4)
        line(19.2, 5.6, 19.2, 17.4)
        path = QPainterPath()
        path.arcMoveTo(QRectF(4.8, 14.4, 14.4, 5.9), 190)
        path.arcTo(QRectF(4.8, 14.4, 14.4, 5.9), 190, 160)
        painter.drawPath(path)
        path = QPainterPath()
        path.arcMoveTo(QRectF(4.8, 8.2, 14.4, 5.9), 190)
        path.arcTo(QRectF(4.8, 8.2, 14.4, 5.9), 190, 160)
        painter.drawPath(path)
    elif name == "activity":
        poly(
            [
                (2.6, 12.2),
                (6.8, 12.2),
                (9.4, 6.0),
                (13.0, 18.0),
                (15.6, 12.2),
                (21.4, 12.2),
            ]
        )
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.0, 7.0)
        path.cubicTo(3.0, 5.9, 3.8, 5.0, 5.0, 5.0)
        path.lineTo(9.4, 5.0)
        path.lineTo(11.4, 7.6)
        path.lineTo(19.0, 7.6)
        path.cubicTo(20.2, 7.6, 21.0, 8.5, 21.0, 9.6)
        path.lineTo(21.0, 17.2)
        path.cubicTo(21.0, 18.4, 20.2, 19.2, 19.0, 19.2)
        path.lineTo(5.0, 19.2)
        path.cubicTo(3.8, 19.2, 3.0, 18.4, 3.0, 17.2)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "file":
        path = QPainterPath()
        path.moveTo(6.0, 3.0)
        path.lineTo(14.2, 3.0)
        path.lineTo(19.0, 7.8)
        path.lineTo(19.0, 19.4)
        path.cubicTo(19.0, 20.3, 18.3, 21.0, 17.4, 21.0)
        path.lineTo(6.0, 21.0)
        path.cubicTo(5.1, 21.0, 4.4, 20.3, 4.4, 19.4)
        path.lineTo(4.4, 4.6)
        path.cubicTo(4.4, 3.7, 5.1, 3.0, 6.0, 3.0)
        path.closeSubpath()
        painter.drawPath(path)
        poly([(14.2, 3.0), (14.2, 7.8), (19.0, 7.8)])
        line(8.0, 13.0, 15.2, 13.0)
        line(8.0, 16.4, 13.2, 16.4)
    elif name == "save":
        path = QPainterPath()
        path.moveTo(5.0, 3.8)
        path.lineTo(16.4, 3.8)
        path.lineTo(20.2, 7.6)
        path.lineTo(20.2, 19.0)
        path.cubicTo(20.2, 20.0, 19.4, 20.8, 18.4, 20.8)
        path.lineTo(5.4, 20.8)
        path.cubicTo(4.4, 20.8, 3.6, 20.0, 3.6, 19.0)
        path.lineTo(3.6, 5.0)
        path.cubicTo(3.6, 4.3, 4.3, 3.8, 5.0, 3.8)
        path.closeSubpath()
        painter.drawPath(path)
        rrect(7.6, 3.8, 7.6, 5.6, 1.0)
        rrect(7.2, 12.4, 9.6, 8.4, 1.2)
    elif name == "warning":
        path = QPainterPath()
        path.moveTo(12.0, 3.4)
        path.lineTo(21.2, 19.6)
        path.lineTo(2.8, 19.6)
        path.closeSubpath()
        painter.drawPath(path)
        line(12, 9.0, 12, 14.2)
        dot(12, 17.0, 1.1)
    elif name == "sparkles":
        _star(painter, 9.4, 13.6, 5.6)
        _star(painter, 18.2, 6.4, 2.8)
        _star(painter, 19.2, 16.8, 2.0)
    elif name == "lock":
        rrect(5.0, 10.4, 14.0, 10.0, 2.6)
        path = QPainterPath()
        path.moveTo(8.0, 10.4)
        path.lineTo(8.0, 8.2)
        path.cubicTo(8.0, 5.9, 9.8, 3.8, 12.0, 3.8)
        path.cubicTo(14.2, 3.8, 16.0, 5.9, 16.0, 8.2)
        path.lineTo(16.0, 10.4)
        painter.drawPath(path)
        dot(12, 15.0, 1.3)
        line(12, 15.0, 12, 17.4)
    elif name == "eye":
        path = QPainterPath()
        path.moveTo(2.4, 12.0)
        path.quadTo(12.0, 3.2, 21.6, 12.0)
        path.quadTo(12.0, 20.8, 2.4, 12.0)
        path.closeSubpath()
        painter.drawPath(path)
        ellipse(12.0, 12.0, 3.0)
    elif name == "eye_off":
        path = QPainterPath()
        path.moveTo(2.4, 12.0)
        path.quadTo(12.0, 3.2, 21.6, 12.0)
        path.quadTo(12.0, 20.8, 2.4, 12.0)
        path.closeSubpath()
        painter.drawPath(path)
        ellipse(12.0, 12.0, 3.0)
        line(4.2, 3.8, 19.8, 20.2)
    elif name == "gauge":
        arc(12, 14.4, 8.4, 0, 180)
        line(12, 14.4, 17.0, 9.2)
        dot(12, 14.4, 1.4)
        line(4.0, 19.0, 20.0, 19.0)
    elif name == "timer":
        ellipse(12, 13.2, 7.6)
        line(12, 13.2, 15.4, 9.8)
        line(12, 13.2, 12, 10.2)
        line(9.6, 3.0, 14.4, 3.0)
        line(12, 3.0, 12, 5.6)
    elif name == "key":
        ellipse(8.0, 15.8, 3.6)
        line(10.6, 13.2, 19.8, 4.0)
        poly([(16.0, 7.8), (18.6, 10.4)])
        poly([(13.6, 10.2), (15.8, 12.4)])
    elif name == "globe":
        ellipse(12, 12, 8.6)
        ellipse(12, 12, 3.8, 8.6)
        line(3.4, 12, 20.6, 12)
    elif name == "send":
        poly([(21.2, 3.2), (2.6, 10.6), (9.6, 12.8), (11.8, 19.8), (15.0, 13.4), (21.2, 3.2)])
        line(9.6, 12.8, 15.0, 13.4)
    elif name == "filter":
        line(4.0, 6.4, 20.0, 6.4)
        line(7.0, 12.0, 17.0, 12.0)
        line(10.0, 17.6, 14.0, 17.6)
    elif name == "external":
        rrect(4.4, 4.8, 15.2, 14.8, 2.4)
        line(11.4, 12.6, 19.6, 4.4)
        poly([(13.4, 4.4), (19.6, 4.4), (19.6, 10.6)])
    else:  # "dot" / unknown fallback
        ellipse(12, 12, 4.2)

    painter.restore()


# ---------------------------------------------------------------------------
# Icon factory for native widgets
# ---------------------------------------------------------------------------
@lru_cache(maxsize=512)
def _icon_pixmap(name: str, color: str, size: int) -> QPixmap:
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    draw_icon(painter, name, QRectF(0, 0, size * scale, size * scale), QColor(color))
    painter.end()
    pixmap.setDevicePixelRatio(float(scale))
    return pixmap


def icon(name: str, color: str | QColor | None = None, size: int = 20) -> QIcon:
    """Return a crisp :class:`QIcon` for ``name`` in ``color``."""
    if color is None:
        try:
            from fex.gui.themes.state import current_tokens

            color = current_tokens().text
        except Exception:
            color = "#e9eff9"
    colour = QColor(color)
    pixmap = _icon_pixmap(name, colour.name(QColor.NameFormat.HexArgb), int(size))
    result = QIcon()
    result.addPixmap(pixmap, QIcon.Mode.Normal, QIcon.State.Off)
    faded = QColor(colour)
    faded.setAlphaF(0.38)
    result.addPixmap(
        _icon_pixmap(name, faded.name(QColor.NameFormat.HexArgb), int(size)),
        QIcon.Mode.Disabled,
        QIcon.State.Off,
    )
    return result


# ---------------------------------------------------------------------------
# Brand mark
# ---------------------------------------------------------------------------
def _paint_brand(painter: QPainter, rect: QRectF, accent: str, *, sparkle: bool = True) -> None:
    s = min(rect.width(), rect.height())
    x = rect.x() + (rect.width() - s) / 2.0
    y = rect.y() + (rect.height() - s) / 2.0
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    box = QRectF(x, y, s, s)
    gradient = QLinearGradient(box.topLeft(), box.bottomRight())
    gradient.setColorAt(0.0, QColor(lighten(accent, 0.22)))
    gradient.setColorAt(0.45, QColor(accent))
    gradient.setColorAt(1.0, QColor(darken(accent, 0.42)))
    radius = s * 0.26
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(gradient))
    painter.drawRoundedRect(box, radius, radius)

    # Soft highlight arc in the top-left corner for a crafted look.
    highlight = QColor(255, 255, 255, 38)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(highlight, max(1.0, s * 0.022)))
    painter.drawRoundedRect(box.adjusted(s * 0.045, s * 0.045, -s * 0.045, -s * 0.045), radius * 0.86, radius * 0.86)

    # Bold "F" built from geometry so it never depends on an installed font.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(QColor("#ffffff")))
    stem_x, stem_y = x + s * 0.29, y + s * 0.24
    stem_w, stem_h = s * 0.115, s * 0.52
    painter.drawRoundedRect(QRectF(stem_x, stem_y, stem_w, stem_h), s * 0.035, s * 0.035)
    painter.drawRoundedRect(
        QRectF(stem_x, stem_y, s * 0.42, s * 0.108), s * 0.05, s * 0.05
    )
    painter.drawRoundedRect(
        QRectF(stem_x, y + s * 0.462, s * 0.33, s * 0.10), s * 0.05, s * 0.05
    )

    if sparkle:
        # A small four-point star near the top-right, plus a dot — the "ex" spark.
        cx, cy, r = x + s * 0.70, y + s * 0.29, s * 0.105
        path = QPainterPath()
        path.moveTo(cx, cy - r)
        path.quadTo(cx + r * 0.24, cy - r * 0.24, cx + r, cy)
        path.quadTo(cx + r * 0.24, cy + r * 0.24, cx, cy + r)
        path.quadTo(cx - r * 0.24, cy + r * 0.24, cx - r, cy)
        path.quadTo(cx - r * 0.24, cy - r * 0.24, cx, cy - r)
        path.closeSubpath()
        painter.setBrush(QBrush(QColor(255, 255, 255, 235)))
        painter.drawPath(path)
        painter.drawEllipse(QPointF(x + s * 0.72, y + s * 0.735), s * 0.042, s * 0.042)
        painter.setBrush(QBrush(QColor(255, 255, 255, 150)))
        painter.drawEllipse(QPointF(x + s * 0.62, y + s * 0.42), s * 0.028, s * 0.028)
    painter.restore()


def _bundled_glyph(size: int) -> QPixmap | None:
    """The project's canonical brand artwork (``resources/icons/fex*.png``)."""
    try:
        from fex.core.paths import resource_dir

        directory = resource_dir() / "icons"
        for name in (
            f"fex-{size}.png",
            "fex-256.png",
            "fex-128.png",
            "fex-512.png",
            "fex.png",
        ):
            path = directory / name
            if path.is_file():
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    if pixmap.width() != size or pixmap.height() != size:
                        pixmap = pixmap.scaled(
                            size,
                            size,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    return pixmap
    except Exception:
        pass
    return None


def brand_pixmap(size: int = 256, accent: str | None = None) -> QPixmap:
    """The Fex app icon as a square pixmap.

    The bundled artwork from ``resources/icons`` is preferred so the sidebar,
    window icon and launcher icon always match; a QPainter-drawn mark is the
    fallback for unusual installs.
    """
    if accent is None:
        glyph = _bundled_glyph(size)
        if glyph is not None:
            return glyph
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _paint_brand(painter, QRectF(0, 0, size, size), accent or DEFAULT_ACCENT)
    painter.end()
    return pixmap


def draw_brand(painter: QPainter, rect: QRectF, accent: str | None = None) -> None:
    """Paint the Fex mark into ``rect`` (bundled artwork, or vector fallback)."""
    rect = QRectF(rect)
    if rect.isEmpty():
        return
    size = max(16, int(round(min(rect.width(), rect.height()) * 2)))
    pixmap = brand_pixmap(size, accent)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    target = QRectF(rect)
    target.setSize(pixmap.size().scaled(rect.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio))
    target.moveCenter(rect.center())
    painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
    painter.restore()


def app_icon() -> QIcon:
    """Window/taskbar icon, using generated PNGs when present."""
    result = QIcon()
    try:
        from fex.core.paths import resource_dir

        directory = resource_dir() / "icons"
        for name in (
            "fex-16.png",
            "fex-24.png",
            "fex-32.png",
            "fex-48.png",
            "fex-64.png",
            "fex-128.png",
            "fex-256.png",
            "fex-512.png",
            "fex.png",
        ):
            path = directory / name
            if path.is_file():
                result.addFile(str(path))
    except Exception:
        pass
    if not result.isNull() and result.availableSizes():
        return result
    for size in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(brand_pixmap(size))
    return result


def write_ui_asset_files(directory: Path) -> list[Path]:
    """Write small baked assets the stylesheet references (checkbox tick)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    pixmap = QPixmap(36, 36)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    draw_icon(painter, "check", QRectF(5, 5, 26, 26), QColor("#ffffff"), stroke=3.0)
    painter.end()
    target = directory / "check-white.png"
    if pixmap.save(str(target)):
        written.append(target)
    return written


def write_app_icon_files(directory: Path, sizes: Iterable[int] = (32, 64, 128, 256)) -> list[Path]:
    """Write PNG app icons (used by packaging and the screenshot tooling)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    source: QPixmap | None = None
    for name in ("fex.png", "fex-512.png"):
        candidate = directory / name
        if candidate.is_file():
            loaded = QPixmap(str(candidate))
            if not loaded.isNull():
                source = loaded
                break
    if source is None:
        source = brand_pixmap(512)
    written: list[Path] = []
    for size in sizes:
        scaled = source.scaled(
            int(size),
            int(size),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        target = directory / f"fex-{int(size)}.png"
        if scaled.save(str(target)):
            written.append(target)
    return written
