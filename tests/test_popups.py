# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tooltips and drop-down lists on Wayland at a size other than 100% (gui/popups.py).

Qt gave the desktop their rectangle unscaled: at 120% a tooltip opened on the pointer
and closed at the smallest movement, at 200% a list opened far above its box. The
filter gives Qt the rectangle scaled, as the pop-up is shown or a tooltip moves on.
"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QComboBox, QLabel, QMenu, QVBoxLayout, QWidget

from dateacher.gui import popups


@pytest.fixture
def placement(qapp):
    keeper = popups.PopupPlacement(1.5)
    qapp.installEventFilter(keeper)
    yield keeper
    qapp.removeEventFilter(keeper)


@pytest.fixture
def window(qtbot):
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.addSpacing(40)
    w.combo = QComboBox()
    w.combo.addItems(["egy", "kettő", "három"])
    lay.addWidget(w.combo)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    return w


def test_the_scale_is_read_from_what_the_size_setting_asked_qt_for():
    assert popups.factor({"QT_SCALE_FACTOR": "1.2"}) == 1.2
    assert popups.factor({}) == 1.0
    assert popups.factor({"QT_SCALE_FACTOR": ""}) == 1.0
    assert popups.factor({"QT_SCALE_FACTOR": "big"}) == 1.0
    assert popups.factor({"QT_SCALE_FACTOR": "-2"}) == 1.0


def test_only_wayland_at_another_size_needs_it(qapp):
    assert popups.needed("wayland", 1.2) and popups.needed("wayland-egl", 2.0)
    assert not popups.needed("wayland", 1.0)
    assert not popups.needed("xcb", 1.5) and not popups.needed("windows", 1.5)
    assert popups.install(qapp) is None              # the tests run offscreen


def test_a_drop_down_list_gets_its_box_scaled(placement, window, qtbot):
    combo = window.combo
    combo.showPopup()
    container = combo.view().window()
    qtbot.waitUntil(container.isVisible)
    box = QRect(combo.mapTo(window, QPoint(0, 0)), combo.size())
    assert container.windowHandle().property(popups.ANCHOR) == popups.scaled(box, 1.5)
    combo.hidePopup()


def test_a_menu_is_left_alone(placement, window, qtbot):
    menu = QMenu(window)
    menu.addAction("Első")
    menu.popup(window.mapToGlobal(QPoint(10, 10)))
    qtbot.waitUntil(menu.isVisible)
    assert menu.windowHandle().property(popups.ANCHOR) is None
    menu.close()


def test_a_tooltip_gets_its_rectangle_scaled_and_again_when_it_moves_on(
        placement, window, qtbot):
    tip = QLabel("Count this lesson as done", None, Qt.WindowType.ToolTip)
    qtbot.addWidget(tip)
    tip.winId()                                       # its window, to give a parent
    tip.windowHandle().setTransientParent(window.windowHandle())
    origin = window.windowHandle().mapToGlobal(QPoint(0, 0))
    tip.move(origin + QPoint(100, 60))
    tip.show()
    qtbot.waitUntil(tip.isVisible)
    rect = popups.TIP_ANCHOR.translated(100, 60)
    assert tip.windowHandle().property(popups.ANCHOR) == popups.scaled(rect, 1.5)
    # Reused for another widget while open: the new place, and the tooltip stays there.
    tip.move(origin + QPoint(300, 60))
    rect = popups.TIP_ANCHOR.translated(300, 60)
    assert tip.windowHandle().property(popups.ANCHOR) == popups.scaled(rect, 1.5)
    assert tip.pos() == origin + QPoint(300, 60)


def test_scaled_never_gives_an_empty_rectangle():
    assert popups.scaled(QRect(-4, -24, 4, 24), 1.2) == QRect(-5, -29, 5, 29)
    assert popups.scaled(QRect(10, 10, 1, 1), 0.3).size().isValid()
