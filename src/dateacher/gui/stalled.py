# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The question asked when DAHungarianTutor's windows stop answering (gui/stall_guard.py).

A process of its own (python -I -m dateacher.gui.stalled), started with the app while
all is well and idle until asked: once a share has stopped answering, a new process
can't be started (starting one closes the app's files in it, and closing a file on such
a share waits for the share). It reads nothing of the learner's profile.

On its standard input, a line each: "ask" shows the question, "hide" takes it away; the
end of the input (the app has gone) ends it. On its standard output, the learner's
answer, a line each: "quit" or "wait". After "quit", if the app hasn't gone a moment
later (the system doesn't let it end yet), it says so, until the app has gone.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable

# Quit chosen, and the app still there a moment later: the system doesn't let a process
# waiting for some shares (a "hard" NFS mount) end, even killed, until they answer.
ENDING_AFTER_MS = 3000
ENDING = ("DAHungarianTutor is ending, but its files are on a drive or a network share that "
          "isn't answering, and the system doesn't let it end until that answers. Its "
          "windows go away as soon as it does.")

TEXT = ("DAHungarianTutor hasn't answered for a while. Its files may be on a drive or a "
        "network share that stopped answering.\n\n"
        "You can wait for it, or quit DAHungarianTutor now. If you quit, an answer it was "
        "saving may be lost; everything saved before is kept.")


def box():
    from PySide6.QtWidgets import QMessageBox
    question = QMessageBox(QMessageBox.Icon.Warning, "DAHungarianTutor isn't answering", TEXT)
    quit_button = question.addButton("Quit DAHungarianTutor",
                                     QMessageBox.ButtonRole.DestructiveRole)
    wait = question.addButton("Wait", QMessageBox.ButtonRole.RejectRole)
    question.setDefaultButton(wait)
    question.setEscapeButton(wait)
    return question, quit_button


class Lines:
    """Lines from a file descriptor, read as they come (no buffering ahead)."""

    def __init__(self, fd: int):
        self.fd, self.rest = fd, b""

    def read(self) -> list[str] | None:
        """The whole lines that came; None at the end of the input."""
        data = os.read(self.fd, 4096)
        if not data:
            return None
        *lines, self.rest = (self.rest + data).split(b"\n")
        return [line.decode(errors="replace").strip() for line in lines]


class Question:
    """The question and what it does with the app's lines; `say` takes its answers."""

    def __init__(self, say: Callable[[str], None]):
        from PySide6.QtWidgets import QMessageBox
        self.say = say
        self.ending_after_ms = ENDING_AFTER_MS
        self.box, self.quit_button = box()
        self.box.finished.connect(self._answered)
        self.ending = QMessageBox(QMessageBox.Icon.Information, "DAHungarianTutor is ending",
                                  ENDING)
        self._hiding = False                     # taken away by the app: no answer

    def act(self, commands: list[str]) -> None:
        for command in commands:
            if command == "ask" and not self.box.isVisible():
                self.box.open()
            elif command == "hide" and self.box.isVisible():
                self._hiding = True
                self.box.done(0)
                self._hiding = False

    def gone(self) -> None:
        """The app has gone: no one to answer."""
        self._hiding = True
        self.box.done(0)
        self.ending.done(0)

    def _answered(self, _result: int) -> None:
        if self._hiding:
            return
        answer = "quit" if self.box.clickedButton() is self.quit_button else "wait"
        self.say(answer)
        if answer == "quit":
            from PySide6.QtCore import QTimer
            QTimer.singleShot(self.ending_after_ms, self.ending.open)   # unless gone


def main() -> int:
    lines = Lines(sys.stdin.fileno())
    pending: list[str] = []
    while "ask" not in pending:                  # nothing loaded until it's needed
        got = lines.read()
        if got is None:
            return 0
        pending = got
    from PySide6.QtCore import QSocketNotifier
    from PySide6.QtWidgets import QApplication

    from . import plain_text
    app = QApplication(sys.argv[:1])
    app.setApplicationName("DAHungarianTutor")
    app.setQuitOnLastWindowClosed(False)
    plain_text.install(app)
    question = Question(lambda answer: print(answer, flush=True))

    def received(got) -> None:
        if got is None:
            question.gone()
            app.quit()
        else:
            question.act(got)

    if os.name == "nt":
        # QSocketNotifier only accepts sockets on Windows. The pipe reader must
        # never block the dialog or call widgets on its own thread.
        import threading

        from PySide6.QtCore import QObject, Qt, Signal

        class Reader(QObject):
            arrived = Signal(object)

            def read(self):
                try:
                    while (got := lines.read()) is not None:
                        self.arrived.emit(got)
                finally:
                    self.arrived.emit(None)

        reader = Reader()
        reader.arrived.connect(received, Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=reader.read, daemon=True).start()
    else:
        notifier = QSocketNotifier(lines.fd, QSocketNotifier.Type.Read)
        notifier.activated.connect(lambda: received(lines.read()))
    question.act(pending[pending.index("ask"):])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
