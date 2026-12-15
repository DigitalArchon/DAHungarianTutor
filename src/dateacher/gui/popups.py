# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tooltips and drop-down lists where they belong on Wayland at a size other than 100%.

The size setting scales the app with QT_SCALE_FACTOR (gui/size.py). On Wayland, Qt
(6.11, and 6.12 still) tells the desktop where a tooltip or a drop-down list goes by
a rectangle in the window ("parent control geometry", qtooltip.cpp, qcombobox.cpp)
that it gives unscaled, where the rest of the placement is scaled. So the pop-up
landed at its place divided by the factor: at 120% a button's tooltip opened right on
the pointer, and the smallest movement onto it closed it (the button saw the pointer
leave); at 200% a drop-down list opened far above its box. Menus don't use that
rectangle, and are placed right.

Qt reads an override for the rectangle from the pop-up window's
_q_waylandPopupAnchorRect property whenever it places the pop-up
(QWaylandXdgSurface::createPositioner): this sets it, scaled, as the pop-up is
shown, and again when a tooltip already open moves on to another widget.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QWidget

ANCHOR = "_q_waylandPopupAnchorRect"
# Qt's own rectangle for a tooltip at p: 4 x 24, with p at its bottom right
# (QTipLabel::placeTip), so the tooltip opens at p unless the screen's edge is near.
TIP_ANCHOR = QRect(-4, -24, 4, 24)


def factor(environ=None) -> float:
    """The scale Qt adds on top of the desktop's (QT_SCALE_FACTOR, as gui/size.py set
    it): 1 when there is none or it can't be read."""
    env = os.environ if environ is None else environ
    try:
        value = float(env.get("QT_SCALE_FACTOR", "") or 1)
    except ValueError:
        return 1.0
    return value if 0 < value <= 10 else 1.0


def scaled(rect: QRect, scale: float) -> QRect:
    return QRect(round(rect.x() * scale), round(rect.y() * scale),
                 max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale)))


def tip_anchor(tip: QWidget) -> QRect | None:
    """The tooltip's rectangle in its parent window, as Qt makes it (unscaled)."""
    handle = tip.windowHandle()
    parent = handle.transientParent() if handle is not None else None
    if parent is None:
        return None
    at = tip.pos() - parent.mapToGlobal(QPoint(0, 0))
    return TIP_ANCHOR.translated(at)


def list_anchor(container: QWidget) -> QRect | None:
    """A drop-down list's rectangle: its box, in the box's window (unscaled)."""
    combo = container.parentWidget()
    if not isinstance(combo, QComboBox):
        return None
    return QRect(combo.mapTo(combo.window(), QPoint(0, 0)), combo.size())


class PopupPlacement(QObject):
    """An application event filter that gives each tooltip and drop-down list its
    rectangle, scaled, before the desktop is told where it goes."""

    def __init__(self, scale: float, parent: QObject | None = None):
        super().__init__(parent)
        self.scale = scale
        self.busy = False

    def anchor(self, widget: QWidget) -> QRect | None:
        if widget.windowType() == Qt.WindowType.ToolTip:
            return tip_anchor(widget)
        if widget.windowType() == Qt.WindowType.Popup:
            return list_anchor(widget)
        return None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        kind = event.type()
        if (self.busy or kind not in (QEvent.Type.Show, QEvent.Type.Move)
                or not isinstance(obj, QWidget) or not obj.isWindow()):
            return False
        # Where the desktop put it (spontaneous) needs nothing.
        if kind == QEvent.Type.Move and (event.spontaneous() or not obj.isVisible()):
            return False
        rect = self.anchor(obj)
        handle = obj.windowHandle()
        if rect is None or handle is None:
            return False
        handle.setProperty(ANCHOR, scaled(rect, self.scale))
        if kind == QEvent.Type.Move:
            # An open tooltip moved on to another widget: Qt placed it before this
            # saw the move, with the old rectangle. Placing it again reads the new.
            self.busy = True
            try:
                here = obj.pos()
                obj.move(here + QPoint(1, 0))
                obj.move(here)
            finally:
                self.busy = False
        return False


def needed(platform: str, scale: float) -> bool:
    return platform.startswith("wayland") and abs(scale - 1) > 1e-6


def install(app) -> PopupPlacement | None:
    """After the QApplication is made. Returns the filter (keep it alive), or None where
    pop-ups are placed right already (X11, Windows, or 100%)."""
    scale = factor()
    if not needed(QGuiApplication.platformName(), scale):
        return None
    placement = PopupPlacement(scale, app)
    app.installEventFilter(placement)
    return placement
