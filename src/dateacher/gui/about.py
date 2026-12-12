# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""About DAHungarianTutor: its version, its licence, and the credits for what it ships (the
deck's example sentences from Tatoeba, its recordings from Wikimedia Commons, the FSI
course). The credits are read off the GUI thread, with a time limit."""

from __future__ import annotations

import json
import threading
from importlib import metadata, resources

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__

READ_LIMIT = 10.0       # seconds: the files are the app's own, but it may run off a share
CREDITS = (("Example sentences", "deck_credits.txt"),
           ("Recordings", "deck_audio_credits.txt"),
           ("Computer voices", "deck_voices_credits.txt"))


def version() -> str:
    """The installed package's version (its metadata), else the source's."""
    try:
        return metadata.version("dahungariantutor")
    except metadata.PackageNotFoundError:
        return __version__


def fsi_credit() -> str:
    """The FSI course's credit and licence: the header line of resources/fsi.jsonl."""
    with resources.files("dateacher.resources").joinpath("fsi.jsonl").open(
            encoding="utf-8") as f:
        head = json.loads(f.readline())
    return (f"{head.get('deck', 'FSI')}\n\nLicence: {head.get('licence', '')}\n\n"
            f"{head.get('credits', '')}")


def read_credits() -> dict[str, str]:
    files = resources.files("dateacher.resources")
    out = {title: files.joinpath(name).read_text(encoding="utf-8") for title, name in CREDITS}
    out["FSI course"] = fsi_credit()
    return out


class _Reader(QObject):
    done = Signal(int, object)          # serial, {title: text} or the error


class AboutWindow(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("DAHungarianTutor: about")
        self.resize(720, 560)
        head = QLabel(f"DAHungarianTutor {version()}", objectName="heading")
        text = QLabel(
            "Short Hungarian lessons that pop up while you work.\n\n"
            "© 2026 Digital Archon. DAHungarianTutor is free software: you can share and change "
            "it under the GNU General Public License, version 3 or later "
            "(https://www.gnu.org/licenses/gpl-3.0.html). It comes with no warranty.\n\n"
            "The credits below list the vocabulary examples contributed through Tatoeba, "
            "the Wikimedia Commons recordings and their licences, the computer voices "
            "made with Microsoft's MAI-Voice 2.1, and the public-domain FSI course.",
            wordWrap=True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.tabs = QTabWidget()
        self.pages: dict[str, QPlainTextEdit] = {}
        for title in [t for t, _ in CREDITS] + ["FSI course"]:
            page = QPlainTextEdit(readOnly=True)
            page.setPlainText("Reading the credits…")
            page.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            self.pages[title] = page
            self.tabs.addTab(page, title)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addWidget(text)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(buttons)
        self.serial = 0
        self.reader = _Reader(self)
        self.reader.done.connect(self._read)
        self._start()

    def _start(self) -> None:
        self.serial += 1
        serial = self.serial

        def work() -> None:
            try:
                result = read_credits()
            except (OSError, ValueError) as exc:
                result = exc
            try:
                self.reader.done.emit(serial, result)
            except RuntimeError:
                pass                             # the window has gone

        threading.Thread(target=work, name="dateacher-credits", daemon=True).start()
        QTimer.singleShot(int(READ_LIMIT * 1000), self, lambda: self._read(
            serial, TimeoutError(f"no answer from the disk in {READ_LIMIT:g} s")))

    def _read(self, serial: int, result) -> None:
        if serial != self.serial:
            return                               # late, or already given up on
        self.serial += 1
        for title, page in self.pages.items():
            if isinstance(result, Exception):
                page.setPlainText(f"Couldn't read the credits: {result}")
            else:
                page.setPlainText(result.get(title, ""))
