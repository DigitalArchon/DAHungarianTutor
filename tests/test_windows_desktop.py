# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows desktop behaviour, with no change to the tester's session."""
import os

import pytest

from dateacher.desktop import probe, windows
from dateacher.gui.desktop import Desktop


@pytest.mark.parametrize("state,idle,covered,choice", [
    (1, 0, False, "wait"), (2, 0, False, "notify"), (3, 0, False, "notify"),
    (4, 0, True, "queue"), (5, 0, False, "show"), (6, 0, False, "queue"),
    (5, 0, True, "notify"), (5, 900_000, True, "wait"),
])
def test_notification_state(state, idle, covered, choice):
    assert probe.decide(windows.activity(state, idle, covered), 5) == choice


def test_shortcuts():
    assert windows.shortcut("Ctrl+Alt+H") == (3, ord("H"))
    assert windows.shortcut("Win + F9") == (8, 0x78)
    for wrong in ("F12", "H", "Ctrl+Ctrl+H", "Ctrl+", "unknown+X"):
        with pytest.raises(ValueError):
            windows.shortcut(wrong)


def test_tray_click_only_answers_a_pending_lesson(qapp):
    from PySide6.QtCore import QObject, Signal

    class Tray(QObject):
        messageClicked = Signal()

        def supportsMessages(self):
            return True

        def showMessage(self, title, body):
            self.shown = title, body

    desk = Desktop(start_service=False)
    desk.kind = "windows"
    tray = Tray()
    desk.attach_tray(tray)
    actions, sent = [], []
    desk.action.connect(lambda *args: actions.append(args))
    desk.sent.connect(lambda *args: sent.append(args))
    first = desk.notify("Lesson", "kutya", [])
    assert tray.shown == ("Lesson", "kutya") and sent == [(first, first)]
    desk.close_notification(first)
    tray.messageClicked.emit()
    assert not actions
    second = desk.notify("Lesson", "macska", [])
    tray.messageClicked.emit()
    tray.messageClicked.emit()
    assert actions == [(second, "default")]
    desk.quit()


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop")
def test_windows_probe_and_hotkey_filter(qapp):
    assert isinstance(windows.probe(), probe.Activity)
    listener = windows.hotkey_filter(lambda: None)
    try:
        assert listener.bind("") == "off"
    finally:
        listener.close()
