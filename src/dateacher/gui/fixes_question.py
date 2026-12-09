# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Before an import of add-ons DAHungarianTutor recognises: it has fixes for their cards;
use them (ticked, as recommended), or import an add-on exactly as it is."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

INTRO = ("DAHungarianTutor recognises what you're importing, and has fixes for its cards: "
         "meanings, examples and notes put right where they were wrong, unclear or copied "
         "from a course. Your own corrections always come first.\n\n"
         "Import with the fixes (recommended), or untick an add-on to import it exactly as "
         "its publisher made it. Either way it is a deck of its own, beside DAHungarianTutor's.")


class FixesQuestion(QDialog):
    def __init__(self, recognised: list[dict], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("DAHungarianTutor: fixes for these add-ons")
        layout = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.boxes: dict[str, QCheckBox] = {}
        for r in recognised:
            # "&" would mark a shortcut letter ("A1+ & A2+" showed as "A1+ _A2+").
            name = r["name"].replace("&", "&&")
            box = QCheckBox(f"{name}: {r['fixes']:,} recommended fixes")
            box.setChecked(True)
            layout.addWidget(box)
            self.boxes[r["addon"]] = box
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("&Import")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def as_is(self) -> list[str]:
        """The add-ons to import as they are (unticked)."""
        return [addon for addon, box in self.boxes.items() if not box.isChecked()]


def ask(recognised: list[dict], parent: QWidget | None = None) -> list[str] | None:
    """The add-ons to import as they are, or None if the import was cancelled. Nothing to
    ask (no recognised add-on has fixes): none."""
    if not recognised:
        return []
    question = FixesQuestion(recognised, parent)
    return question.as_is() if question.exec() == QDialog.DialogCode.Accepted else None
