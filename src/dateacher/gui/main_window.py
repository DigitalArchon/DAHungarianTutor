# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A small main window for a desktop with no system tray (stock GNOME, or a tray
extension that's off): the tray's menu, what the tray icon would say, and Lesson now.
Starting DAHungarianTutor again brings it forward; closing it quits DAHungarianTutor."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QLabel, QMainWindow, QMenu, QPushButton, QVBoxLayout, QWidget


class MainWindow(QMainWindow):
    def __init__(self, menu: QMenu, lesson_now: Callable[[], None],
                 on_close: Callable[[], None]):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor")
        self.on_close = on_close
        menu.setTitle("&DAHungarianTutor")
        self.menuBar().addMenu(menu)
        self.status = QLabel("", wordWrap=True)
        self.notice = QLabel("", objectName="dim", wordWrap=True)
        self.notice.hide()
        start = QPushButton("&Lesson now", objectName="primary")
        start.clicked.connect(lambda: lesson_now())
        hint = QLabel("This desktop has no system tray, so DAHungarianTutor lives in this window: "
                      "lessons pop up while it's open (minimised is fine), and its menu "
                      "is above. Closing the window quits DAHungarianTutor.",
                      objectName="dim", wordWrap=True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(self.status)
        lay.addWidget(start)
        lay.addWidget(self.notice)
        lay.addStretch(1)
        lay.addWidget(hint)
        self.setCentralWidget(body)
        self.resize(460, 260)

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def show_notice(self, text: str, keep: bool = False) -> None:
        """What the tray would have said in a bubble. `keep`: under what is shown, not
        instead of it (a bubble of its own, from the tray)."""
        if keep and self.notice.isVisibleTo(self) and self.notice.text():
            text = f"{self.notice.text()}\n\n{text}"
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        self.on_close()
