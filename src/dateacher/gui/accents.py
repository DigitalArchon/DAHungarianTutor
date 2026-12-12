# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hungarian's accented vowels from an English keyboard: Alt and the vowel types its
first accented form, and pressed again straight away, the next (Alt+O: ó, ö, ő).
Shift makes it a capital. A row of letter buttons (LetterBar) types them by mouse.
Every box a learner types Hungarian into has both: lessons, grammar practice,
conversation practice, Ask, and the edit dialogs' Hungarian fields."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QWidget

HUNGARIAN_LETTERS = "áéíóöőúüű"
FORMS = {Qt.Key.Key_A: "á", Qt.Key.Key_E: "é", Qt.Key.Key_I: "í", Qt.Key.Key_O: "óöő",
         Qt.Key.Key_U: "úüű"}
VOWEL = {"á": "A", "é": "E", "í": "I", "ó": "O", "ö": "O", "ő": "O", "ú": "U", "ü": "U",
         "ű": "U"}

Edit = QLineEdit | QPlainTextEdit


def tooltip(ch: str) -> str:
    """The letter button's tooltip: its key too."""
    vowel = VOWEL[ch]
    forms = FORMS[getattr(Qt.Key, f"Key_{vowel}")]
    again = forms.index(ch)
    key = f"Alt+{vowel}" + (f" {again + 1} times" if again else "")
    return f"Type {ch} ({key}; with Shift: {ch.upper()})"


def _writable(edit: Edit) -> bool:
    return not edit.isReadOnly() and edit.isEnabled()


def _cursor(edit: Edit) -> tuple[int, str, bool]:
    """(cursor position, the letter before it, whether text is selected)."""
    if isinstance(edit, QLineEdit):
        pos = edit.cursorPosition()
        return pos, edit.text()[pos - 1:pos] if pos else "", edit.hasSelectedText()
    cursor = edit.textCursor()
    pos = cursor.position()
    before = edit.document().characterAt(pos - 1) if pos else ""
    return pos, before, cursor.hasSelection()


def _insert(edit: Edit, text: str, replace_before: bool = False) -> None:
    """Type `text` at the cursor (over the selection), or over the letter before it."""
    if isinstance(edit, QLineEdit):
        if replace_before:
            pos = edit.cursorPosition()
            edit.setSelection(pos - 1, 1)
        edit.insert(text)
        return
    cursor = edit.textCursor()
    if replace_before:
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor)
    cursor.insertText(text)
    edit.setTextCursor(cursor)


class AccentKeys(QObject):
    """Installed on a line or text edit: Alt+vowel types the accented forms."""

    def __init__(self, edit: Edit):
        super().__init__(edit)
        self.edit = edit
        self.last: tuple[int, int] | None = None     # (key, cursor) after the last one
        edit.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.edit:
            if event.type() == QEvent.Type.ShortcutOverride and self._ours(event):
                # Claimed before the window's shortcuts see it: in a dialog with an
                # "&English" label, Alt+E in the Hungarian field types é, not a jump.
                event.accept()
                return True
            if event.type() == QEvent.Type.KeyPress:
                return self.key(event)
        return False

    @staticmethod
    def _ours(event) -> bool:
        mods = event.modifiers()
        return (Qt.Key(event.key()) in FORMS
                and bool(mods & Qt.KeyboardModifier.AltModifier)
                and not mods & (Qt.KeyboardModifier.ControlModifier
                                | Qt.KeyboardModifier.MetaModifier))

    def key(self, event) -> bool:
        """Handle a key press; True if it was Alt and a vowel."""
        if not self._ours(event):
            return False
        edit = self.edit
        if not _writable(edit):
            return True
        key = Qt.Key(event.key())
        forms = FORMS[key]
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            forms = forms.upper()
        pos, before, selected = _cursor(edit)
        if (self.last == (key, pos) and before and before in forms and len(forms) > 1
                and not selected):
            _insert(edit, forms[(forms.index(before) + 1) % len(forms)],
                    replace_before=True)                 # again: the next form
        else:
            _insert(edit, forms[0])
        self.last = (key, _cursor(edit)[0])
        return True


class LetterBar(QWidget):
    """A row of buttons for the letters an English keyboard doesn't have: a click types
    one at the cursor (Shift: the capital). The buttons never take the keyboard: the
    letter goes into whichever of `edits` last had it (the first, to begin with). Each
    edit also gets AccentKeys (`self.keys`, in the same order)."""

    def __init__(self, *edits: Edit, parent: QWidget | None = None):
        super().__init__(parent)
        if not edits:
            raise ValueError("LetterBar needs a box to type into")
        self.edits = list(edits)
        self.target = self.edits[0]
        self.keys = [AccentKeys(e) for e in self.edits]
        for e in self.edits:
            e.installEventFilter(self)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.buttons: list[QPushButton] = []
        for ch in HUNGARIAN_LETTERS:
            b = QPushButton(ch, objectName="letterButton")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setToolTip(tooltip(ch))
            b.setAccessibleName(f"Type {ch}")
            b.clicked.connect(lambda _on=False, ch=ch: self.type_letter(ch))
            row.addWidget(b)
            self.buttons.append(b)
        row.addStretch(1)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn and obj in self.edits:
            self.target = obj
        return False

    def type_letter(self, ch: str) -> None:
        edit = self.target
        if not _writable(edit) or not edit.isVisible():
            return
        shift = QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
        _insert(edit, ch.upper() if shift else ch)
        edit.setFocus(Qt.FocusReason.OtherFocusReason)
