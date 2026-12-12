# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Hungarian letters from an English keyboard (gui/accents.py): the letter buttons
and Alt+vowel, in one-line and many-line boxes, and every box that asks for Hungarian."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from dateacher.gui.accents import HUNGARIAN_LETTERS, LetterBar

alt = Qt.KeyboardModifier.AltModifier
shift = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def boxes(qtbot):
    w = QWidget()
    line, many = QLineEdit(), QPlainTextEdit()
    bar = LetterBar(line, many)
    lay = QVBoxLayout(w)
    for x in (line, many, bar):
        lay.addWidget(x)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    return w, line, many, bar


def test_the_buttons_type_into_the_box_last_in_use(boxes, qtbot):
    _w, line, many, bar = boxes
    assert [b.text() for b in bar.buttons] == list(HUNGARIAN_LETTERS)
    assert all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in bar.buttons)
    qtbot.mouseClick(bar.buttons[0], Qt.MouseButton.LeftButton)             # the first box
    assert line.text() == "á" and line.hasFocus()
    many.setFocus()
    qtbot.waitUntil(lambda: bar.target is many)
    qtbot.keyClicks(many, "k")
    qtbot.mouseClick(bar.buttons[5], Qt.MouseButton.LeftButton, shift)       # Ő
    assert many.toPlainText() == "kŐ" and many.hasFocus() and line.text() == "á"
    many.setReadOnly(True)                                                   # nothing typed
    qtbot.mouseClick(bar.buttons[1], Qt.MouseButton.LeftButton)
    assert many.toPlainText() == "kŐ"


def test_alt_and_a_vowel_in_a_many_line_box(boxes, qtbot):
    _w, _line, many, _bar = boxes
    many.setFocus()
    qtbot.keyClicks(many, "k")
    for expected in ("kó", "kö", "kő", "kó"):
        qtbot.keyClick(many, Qt.Key.Key_O, alt)
        assert many.toPlainText() == expected
    qtbot.keyClick(many, Qt.Key.Key_Return)
    qtbot.keyClick(many, Qt.Key.Key_U, alt | shift)
    assert many.toPlainText() == "kó\nÚ"


def test_alt_vowel_types_the_letter_rather_than_a_label_shortcut(qtbot):
    """The word list's Edit dialog has "&English shown" (Alt+E) and "N&ote" (Alt+O):
    in the Hungarian box, those keys type é and ó."""
    from dateacher.gui.word_list import EditWordDialog
    d = EditWordDialog({"hu": "kav", "en": "coffee", "meanings": '["coffee"]', "note": ""})
    qtbot.addWidget(d)
    d.show()
    qtbot.waitExposed(d)
    d.activateWindow()
    d.hu.setFocus()
    qtbot.waitUntil(d.hu.hasFocus)
    qtbot.keyClick(d.hu, Qt.Key.Key_E, alt)
    qtbot.keyClick(d.hu, Qt.Key.Key_O, alt)
    assert d.hu.text() == "kavéó" and d.hu.hasFocus()
    qtbot.mouseClick(d.letters.buttons[0], Qt.MouseButton.LeftButton)
    assert d.hu.text() == "kavéóá"
    assert d.values() == {"hu": "kavéóá"}
    d.en.setFocus()                                   # an English box: a shortcut as before
    qtbot.waitUntil(d.en.hasFocus)
    qtbot.keyClick(d.en, Qt.Key.Key_O, alt)
    assert d.en.text() == "coffee" and d.note.hasFocus()
