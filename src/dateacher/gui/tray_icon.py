# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray icon, with a badge for snoozed lessons: a few, then many.

A few is yellow with a dark figure, many red with a white one: told apart by more
than hue (2.6:1 between the two, and the figures the other way round). Panels draw
the icon at 16 to 24 px, so each size is drawn on its own, the badge larger and its
figure bolder the smaller the icon: scaled down from 64 px, the number couldn't be
read at 22. Paused, the logo itself fades (not a grey square over the panel) and a
pause mark goes in its corner. Silenced, the logo stays as it is (lessons still fall
due) and a crossed-out bell goes in that corner: they wait in the tray.
"""

from __future__ import annotations

from importlib import resources

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

from . import theme

SIZE = 64
SIZES = (16, 22, 24, 32, 48, 64)
MANY = 5                # this many snoozed lessons or more: the red badge
MARK_DARK = "#16181d"   # the disc behind the pause and silence marks
MARK_LIGHT = "#ffffff"


def base_pixmap(size: int = SIZE) -> QPixmap:
    data = resources.files("dateacher.resources").joinpath("dateacher.svg").read_bytes()
    pix = QPixmap()
    pix.loadFromData(data, "SVG")
    return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


def many(debt: int) -> bool:
    return debt >= MANY


def badge_colour(debt: int) -> str:
    return theme.colour("badge_many" if many(debt) else "badge_few")


def _bell(painter: QPainter, d: float, small: bool) -> None:
    """A crossed-out bell in a dark disc `d` across, top left: silenced. Small, the
    bell is bigger and plainer (no clapper, the stroke only a cut), or it blurs into
    a smudge at 22 px."""
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(MARK_DARK))
    painter.drawEllipse(QRectF(0, 0, d, d))
    # x from the middle, y from the top: the body's top, its widest, the rim's.
    top, half, rim, rim_y = ((0.14, 0.24, 0.38, 0.74) if small
                             else (0.23, 0.19, 0.28, 0.70))
    bell = QPainterPath()
    p = [QPointF((0.5 + x) * d, y * d) for x, y in (
        (-rim, rim_y), (rim, rim_y), (half, rim_y - 0.08), (half, rim_y - 0.15),
        (half, rim_y - 0.24), (half, top + 0.08), (half * 0.45, top), (0, top),
        (-half * 0.45, top), (-half, top + 0.08), (-half, rim_y - 0.24),
        (-half, rim_y - 0.15), (-half, rim_y - 0.08), (-rim, rim_y))]
    bell.moveTo(p[0])
    bell.lineTo(p[1])
    for i in (2, 5, 8, 11):
        bell.cubicTo(p[i], p[i + 1], p[i + 2])
    bell.closeSubpath()
    painter.setBrush(QColor(MARK_LIGHT))
    painter.drawPath(bell)
    if not small:
        painter.drawEllipse(QPointF(0.5 * d, 0.76 * d), 0.08 * d, 0.07 * d)
    # The stroke. Large: light, with a dark edge so it cuts through the bell. Small, a
    # light line a pixel wide at 45 degrees comes out as a checkerboard: only the cut.
    a, b = QPointF(0.18 * d, 0.16 * d), QPointF(0.84 * d, 0.86 * d)
    strokes = ((MARK_DARK, 0.16),) if small else ((MARK_DARK, 0.2), (MARK_LIGHT, 0.09))
    for colour, width in strokes:
        painter.setPen(QPen(QColor(colour), width * d, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawLine(a, b)
    painter.setPen(Qt.PenStyle.NoPen)


def draw(size: int, debt: int = 0, paused: bool = False, silenced: bool = False) -> QPixmap:
    """The icon at `size` pixels. Paused (or studying) comes before silenced: no
    lesson falls due then."""
    logo = base_pixmap(size)
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(0.4 if paused else 1.0)
    painter.drawPixmap(0, 0, logo)
    painter.setOpacity(1.0)
    small = size <= 32
    if paused:
        # Two bars in a dark disc, top left: paused, at any size and on any panel.
        d = size * (0.5 if small else 0.42)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(MARK_DARK))
        painter.drawEllipse(QRectF(0, 0, d, d))
        painter.setBrush(QColor(MARK_LIGHT))
        bar_w, bar_h = d * 0.16, d * 0.5
        for x in (d * 0.3, d * 0.54):
            painter.drawRect(QRectF(x, (d - bar_h) / 2, bar_w, bar_h))
    elif silenced:
        _bell(painter, size * (0.5 if small else 0.42), small)
    if debt:
        d = size * (0.62 if small else 0.53)
        rect = QRectF(size - d, size - d, d, d)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(badge_colour(debt)))
        painter.drawEllipse(rect)
        most = 9 if small else 99                    # past that: 9+ or 99+
        text = str(debt) if debt <= most else f"{most}+"
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(7, round(d * {1: 0.74, 2: 0.56}.get(len(text), 0.42))))
        painter.setFont(font)
        painter.setPen(QColor(theme.colour("badge_many_text" if many(debt)
                                           else "badge_few_text")))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return pix


def icon(debt: int = 0, paused: bool = False, silenced: bool = False) -> QIcon:
    if not debt and not paused and not silenced:
        return QIcon(base_pixmap())
    result = QIcon()
    for size in SIZES:
        result.addPixmap(draw(size, debt, paused, silenced))
    return result
