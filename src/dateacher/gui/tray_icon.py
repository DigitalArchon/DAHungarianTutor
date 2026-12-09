# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray icon, with a badge for snoozed lessons: a few, then many.

A few is yellow with a dark figure, many red with a white one: told apart by more
than hue (2.6:1 between the two, and the figures the other way round). Panels draw
the icon at 16 to 24 px, so each size is drawn on its own, the badge larger and its
figure bolder the smaller the icon: scaled down from 64 px, the number couldn't be
read at 22. Paused, the logo itself fades (not a grey square over the panel) and a
pause mark goes in its corner.
"""

from __future__ import annotations

from importlib import resources

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

from . import theme

SIZE = 64
SIZES = (16, 22, 24, 32, 48, 64)


def base_pixmap(size: int = SIZE) -> QPixmap:
    data = resources.files("dateacher.resources").joinpath("dateacher.svg").read_bytes()
    pix = QPixmap()
    pix.loadFromData(data, "SVG")
    return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


def many(debt: int, cap: int) -> bool:
    return debt >= max(4, cap // 2)


def badge_colour(debt: int, cap: int) -> str:
    return theme.colour("badge_many" if many(debt, cap) else "badge_few")


def draw(size: int, debt: int = 0, cap: int = 10, paused: bool = False) -> QPixmap:
    """The icon at `size` pixels."""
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
        painter.setBrush(QColor("#16181d"))
        painter.drawEllipse(QRectF(0, 0, d, d))
        painter.setBrush(QColor("#ffffff"))
        bar_w, bar_h = d * 0.16, d * 0.5
        for x in (d * 0.3, d * 0.54):
            painter.drawRect(QRectF(x, (d - bar_h) / 2, bar_w, bar_h))
    if debt:
        d = size * (0.62 if small else 0.53)
        rect = QRectF(size - d, size - d, d, d)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(badge_colour(debt, cap)))
        painter.drawEllipse(rect)
        text = str(min(debt, 99)) if not small or debt < 10 else "9+"
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(7, round(d * (0.74 if len(text) == 1 else 0.56))))
        painter.setFont(font)
        painter.setPen(QColor(theme.colour("badge_many_text" if many(debt, cap)
                                           else "badge_few_text")))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return pix


def icon(debt: int = 0, cap: int = 10, paused: bool = False) -> QIcon:
    if not debt and not paused:
        return QIcon(base_pixmap())
    result = QIcon()
    for size in SIZES:
        result.addPixmap(draw(size, debt, cap, paused))
    return result
