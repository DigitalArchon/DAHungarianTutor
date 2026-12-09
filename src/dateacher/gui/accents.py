# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hungarian's accented vowels from an English keyboard: Alt and the vowel types its
first accented form, and pressed again straight away, the next (Alt+O: ó, ö, ő).
Shift makes it a capital. The lesson window and conversation practice use it."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QLineEdit

HUNGARIAN_LETTERS = "áéíóöőúüű"
FORMS = {Qt.Key.Key_A: "á", Qt.Key.Key_E: "é", Qt.Key.Key_I: "í", Qt.Key.Key_O: "óöő",
         Qt.Key.Key_U: "úüű"}
VOWEL = {"á": "A", "é": "E", "í": "I", "ó": "O", "ö": "O", "ő": "O", "ú": "U", "ü": "U",
         "ű": "U"}


def tooltip(ch: str) -> str:
    """The letter button's tooltip: its key too."""
    vowel = VOWEL[ch]
    forms = FORMS[getattr(Qt.Key, f"Key_{vowel}")]
    again = forms.index(ch)
    key = f"Alt+{vowel}" + (f" {again + 1} times" if again else "")
    return f"Type {ch} ({key}; with Shift: {ch.upper()})"


class AccentKeys(QObject):
    """Installed on a line edit: Alt+vowel types the accented forms."""

    def __init__(self, edit: QLineEdit):
        super().__init__(edit)
        self.edit = edit
        self.last: tuple[int, int] | None = None     # (key, cursor) after the last one
        edit.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.edit and event.type() == QEvent.Type.KeyPress:
            return self.key(event)
        return False

    def key(self, event) -> bool:
        """Handle a key press; True if it was Alt and a vowel."""
        mods = event.modifiers()
        key = Qt.Key(event.key())
        if (key not in FORMS or not mods & Qt.KeyboardModifier.AltModifier
                or mods & (Qt.KeyboardModifier.ControlModifier
                           | Qt.KeyboardModifier.MetaModifier)):
            return False
        edit = self.edit
        if edit.isReadOnly() or not edit.isEnabled():
            return True
        forms = FORMS[key]
        if mods & Qt.KeyboardModifier.ShiftModifier:
            forms = forms.upper()
        pos = edit.cursorPosition()
        before = edit.text()[pos - 1:pos] if pos else ""
        if (self.last == (key, pos) and before in forms and len(forms) > 1
                and not edit.hasSelectedText()):
            edit.setSelection(pos - 1, 1)                # again: the next form
            edit.insert(forms[(forms.index(before) + 1) % len(forms)])
        else:
            edit.insert(forms[0])
        self.last = (key, edit.cursorPosition())
        return True
