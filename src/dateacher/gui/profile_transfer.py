# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""File dialogs and background workers for a portable profile."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..profile import ACTIVATED
from . import workers

FILTER = "DAHungarianTutor backups (*.dahungariantutor *.dateacher);;All files (*)"
# Cancel asks the worker to stop (SIGTERM: it removes what it had written); one that
# hasn't stopped by then (stuck on a drive that stopped answering) is killed and let go.
STOP_GRACE_MS = 3000
UNSURE = ("Stopped, but DAHungarianTutor couldn't tell whether the restore had finished. "
          "Open DAHungarianTutor to see which profile it opens.")


def active_generation() -> str | None:
    """The restored profile in use ("" for the original one), read for 2 s at most; None
    if it can't be told."""
    from .. import paths
    from .stall_guard import NotAnswering, within

    def read() -> str:
        try:
            return (paths.profile_root() / ".active-profile").read_text("ascii").strip()
        except FileNotFoundError:
            return ""
    try:
        return within(2, read)
    except (NotAnswering, OSError, UnicodeDecodeError):
        return None


class Transfer(QDialog):
    def __init__(self, path: str, restore: bool):
        super().__init__()
        self.setWindowTitle("Restore DAHungarianTutor backup" if restore
                            else "Back up DAHungarianTutor")
        self.setMinimumWidth(380)
        self.restore = restore
        self.path = path
        self.done = self.cancelled = False
        self.grace_ms = STOP_GRACE_MS
        self.message = QLabel("Restoring your profile…" if restore else "Creating your backup…")
        self.message.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.close_button = QPushButton("Open DAHungarianTutor" if restore else "Close")
        self.close_button.setEnabled(False)
        self.close_button.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        for widget in (self.message, self.bar, self.cancel_button, self.close_button):
            layout.addWidget(widget)
        self.worker = QProcess(self)
        task = "restore-profile" if restore else "export-profile"
        workers.configure(self.worker, sys.executable,
                          ["-I", "-m", "dateacher", task, "--replace", "--", path])
        self.activated = False          # the worker said the restored profile is in use
        # Which profile is in use before: a restore stopped before it said so is judged
        # by whether that changed (_outcome).
        self.before = active_generation() if restore else None
        self.out = b""
        self.worker.readyReadStandardOutput.connect(self._read)
        self.worker.finished.connect(self.finished_transfer)
        self.worker.errorOccurred.connect(self.process_error)
        self.worker.start()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finish(self.worker.errorString())

    def _read(self) -> None:
        self.out += bytes(self.worker.readAllStandardOutput())
        if self.restore and ACTIVATED.encode() in self.out.splitlines():
            self.activated = True

    def finished_transfer(self, code, status):
        if self.done:
            return                      # cancelled and let go of: what it says is no news
        self._read()
        if self.activated:
            # What happened, whatever the exit: a Cancel after the switch can't undo it.
            self.finish(self._restored_text())
        elif not code and status == QProcess.ExitStatus.NormalExit:
            self.finish("Profile restored." if self.restore else f"Backup saved to {self.path}")
        elif self.cancelled:
            self.finish(self._outcome(self._cancelled_text()))
        else:
            text = bytes(self.worker.readAllStandardError()).decode(errors="replace").strip()
            self.finish(self._outcome(text or "The transfer stopped before finishing."))

    def _outcome(self, otherwise: str) -> str:
        """What a restore that ended without saying it switched did: the profile in use
        is looked at (stopped just after switching, it couldn't say so)."""
        if not self.restore:
            return otherwise
        if self.activated:
            return self._restored_text()
        now = active_generation()
        if now is None or self.before is None:
            return UNSURE
        return self._restored_text() if now != self.before else otherwise

    def _restored_text(self) -> str:
        if self.cancelled:
            return ("Profile restored: it was already in use when you cancelled, so the "
                    "backup's profile is the one DAHungarianTutor opens.")
        return "Profile restored."

    def _cancelled_text(self) -> str:
        return ("Cancelled: your profile wasn't changed." if self.restore
                else "Cancelled: no backup was saved.")

    def cancel(self) -> None:
        if self.done or self.cancelled:
            return
        self.cancelled = True
        self.cancel_button.setEnabled(False)
        self.message.setText("Stopping…")
        self.worker.terminate()
        QTimer.singleShot(self.grace_ms, self, self._let_go)

    def _let_go(self) -> None:
        """Still running after being asked to stop: killed, and not waited for."""
        if self.done:
            return
        self.worker.kill()
        self._read()
        self.finish(self._outcome(self._cancelled_text()))

    def finish(self, text):
        self.done = True
        self.message.setText(text)
        self.bar.hide()
        self.cancel_button.hide()
        self.close_button.setEnabled(True)

    def reject(self):
        """Esc or the window's close: Cancel while it runs, close once it's done."""
        if self.done:
            super().reject()
        else:
            self.cancel()


def export_dialog(controller):
    dialog = getattr(controller, "backup_dialog", None)
    if dialog and dialog.isVisible():
        dialog.raise_()
        return
    chooser = QFileDialog(None, "Back up DAHungarianTutor", str(Path.home()), FILTER)
    chooser.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    chooser.setDefaultSuffix("dahungariantutor")
    chooser.selectFile("DAHungarianTutor.dahungariantutor")
    if chooser.exec():
        controller.backup_dialog = Transfer(chooser.selectedFiles()[0], False)
        controller.backup_dialog.show()


def restore_dialog(controller):
    filename, _ = QFileDialog.getOpenFileName(None, "Restore DAHungarianTutor backup",
                                              str(Path.home()), FILTER)
    if not filename:
        return
    answer = QMessageBox.question(
        None, "Replace this profile?",
        "DAHungarianTutor will close and restore all saved progress, courses, media and settings "
        "from this file. Choose a backup you made or trust. Export your current profile first "
        "if you want to keep it. "
        "Restore this file?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel)
    if answer == QMessageBox.StandardButton.Yes:
        controller.restore_file = filename
        controller.quit()


def restore_window(filename: str) -> None:
    from .. import config
    from . import size
    size.prepare(config.load().ui.size)          # the size the learner chose
    app = QApplication(sys.argv)
    from . import plain_text
    plain_text.install(app)
    dialog = Transfer(filename, True)
    dialog.finished.connect(app.quit)
    dialog.show()
    QTimer.singleShot(0, dialog.raise_)
    app.exec()
    restart()


def restart(*args: str) -> None:
    command = [sys.executable, "-I", "-m", "dateacher", *args]
    if os.name == "nt":
        # execv on Windows doesn't quote arguments with spaces. Wait for this
        # process to release its locks before opening the profile in the next one.
        subprocess.Popen([sys.executable, "-I", "-m", "dateacher.gui.restart",
                          str(os.getpid()), *args])
        os._exit(0)
    os.execv(sys.executable, command)
