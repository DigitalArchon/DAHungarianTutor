# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading Piper and its voices, off the GUI thread, with progress and Cancel."""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from ..tts import piper

log = logging.getLogger(__name__)


class SpeechSetup(QObject):
    """One download at a time. Cancel gives control back at once: the worker may sit in
    a read for up to piper.DOWNLOAD_TIMEOUT, so it is let go of, and nothing it reports
    afterwards counts (it cleans up after itself)."""
    progress = Signal(str)
    percent = Signal(int)              # of the file being fetched; -1 if its size is unknown
    finished = Signal(bool, str)
    _report = Signal(int, str, int)    # from the worker: serial, text, percent
    _done = Signal(int, bool, str)     # from the worker: serial, ok, text

    def __init__(self):
        super().__init__()
        self.serial = 0
        self.stop = threading.Event()
        self.state = ""
        self.running = False
        self.cancelled = False             # the last one ended by Cancel (or quitting)
        self._report.connect(self._reported)
        self._done.connect(self._ended)

    def start(self, voices: list[str]) -> None:
        if self.running:
            return
        self.serial += 1
        serial = self.serial
        self.stop = stop = threading.Event()
        self.running = True
        self.cancelled = False
        self.state = "Starting the download…"
        self.progress.emit(self.state)
        self.percent.emit(-1)

        def report(label: str, done: int, total: int) -> None:
            text = (f"Downloading {label}: {done * 100 // total}%" if total
                    else f"Downloading {label}: {done // (1 << 20)} MB")
            self._emit(self._report, serial, text, done * 100 // total if total else -1)

        def work() -> None:
            try:
                piper.install(voices, report, stop)
                ok = True
                text = "Ready: " + ", ".join(piper.VOICES[n].label
                                             for n in piper.installed_voices())
            except piper.Cancelled:
                ok, text = False, "Download cancelled."
            except piper.TTSError as exc:
                ok, text = False, f"Not installed: {exc}"
            except Exception as exc:     # never end without saying so
                log.exception("speech download")
                ok, text = False, f"Not installed: {exc}"
            self._emit(self._done, serial, ok, text)

        threading.Thread(target=work, name="dateacher-piper", daemon=True).start()

    @staticmethod
    def _emit(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass                         # the app is going: nobody to tell

    def _reported(self, serial: int, text: str, percent: int) -> None:
        if serial != self.serial or not self.running:
            return                       # a download that was let go of
        self.state = text
        self.progress.emit(text)
        self.percent.emit(percent)

    def _ended(self, serial: int, ok: bool, text: str) -> None:
        if serial != self.serial or not self.running:
            return
        self.running = False
        self.state = text
        self.finished.emit(ok, text)

    def cancel(self) -> None:
        if not self.running:
            return
        self.stop.set()
        self.running = False
        self.cancelled = True
        self.state = "Download cancelled."
        self.finished.emit(False, self.state)


class SpeechProgress(QDialog):
    """The download started from the first-start question: how far it is, and Cancel.
    Closing the window doesn't stop it; the end is announced either way."""

    def __init__(self, setup: SpeechSetup, parent=None):
        super().__init__(parent)
        self.setup = setup
        self.setWindowTitle("DAHungarianTutor: speech")
        self.setMinimumWidth(420)
        self.text = QLabel(setup.state or "Starting the download…")
        self.text.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.hint = QLabel("You can close this window: the download carries on, and "
                           "Settings › Audio shows how far it is.", objectName="dim")
        self.hint.setWordWrap(True)
        self.cancel_button = QPushButton("Cancel download")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(setup.cancel)
        self.close_button = QPushButton("Hide")
        self.close_button.clicked.connect(self.hide)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.close_button)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        lay.addWidget(self.bar)
        lay.addWidget(self.hint)
        lay.addLayout(buttons)
        setup.progress.connect(self._progress)
        setup.percent.connect(self._percent)
        setup.finished.connect(self._finished)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

    def restart(self) -> None:
        """Shown again for a new download."""
        self.text.setText(self.setup.state)
        self.bar.setRange(0, 0)
        self.hint.show()
        self.cancel_button.show()
        self.close_button.setText("Hide")

    def _progress(self, text: str) -> None:
        self.text.setText(text)

    def _percent(self, value: int) -> None:
        if value < 0:
            self.bar.setRange(0, 0)          # moving, size unknown
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(value)

    def _finished(self, ok: bool, text: str) -> None:
        if self.setup.cancelled:
            self.hide()
            return
        self.text.setText("Hungarian speech is ready." if ok else
                          f"{text}\n\nYou can try again in Settings › Audio.")
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if ok else 0)
        self.hint.hide()
        self.cancel_button.hide()
        self.close_button.setText("Close")
