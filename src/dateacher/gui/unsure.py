# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The red mark on a recording no person has checked yet: one of the deck's computer
voices that a transcriber couldn't confirm (tools/build_voices.py). The recording is
used meanwhile; the mark, hovered or clicked, says it is waiting for review."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QLabel, QToolTip

from . import icons

TEXT = ("A computer voice whose pronunciation no person has checked yet: it may not "
        "be quite right. It is waiting for review.")


def link(size: int = 14) -> str:
    """The mark in a label's rich text, after an example's play link: a link (unsure:),
    as a part of a label has no tooltip of its own (show_tip says it)."""
    return (f'<a href="unsure:" style="text-decoration:none">'
            f'{icons.img("unsure", size=size)}</a>&nbsp;')


def show_tip(href: str, widget) -> None:
    """For a label's linkHovered and linkActivated: the mark's explanation."""
    if href.startswith("unsure:"):
        QToolTip.showText(QCursor.pos(), TEXT, widget)


class Mark(QLabel):
    """The mark beside a Play button, shown while the recording playing is unchecked."""

    def __init__(self, size: int = 18):
        super().__init__(objectName="unsureMark")
        self.size = size
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setToolTip(TEXT)
        self.setAccessibleName("This recording isn't checked yet")
        self.setAccessibleDescription(TEXT)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.hide()

    def mousePressEvent(self, event) -> None:
        # Clicked, as well as hovered: a tap or a click says it too.
        QToolTip.showText(QCursor.pos(), TEXT, self)
        event.accept()

    def show_for(self, unchecked: bool) -> None:
        if unchecked:
            self.setText(icons.img("unsure", size=self.size))   # in today's theme
        self.setVisible(unchecked)
