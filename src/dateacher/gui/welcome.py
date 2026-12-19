# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One optional first visit. The running app owns downloads, imports and key saves."""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai import keys
from ..ai.client import PROVIDERS
from ..tts import piper
from . import tray_icon
from .addons_panel import AddonsPanel
from .speech import SpeechProgress, SpeechSetup


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area


def _section(layout: QVBoxLayout, title: str, description: str,
             action: QPushButton | None = None) -> QVBoxLayout:
    panel = QFrame(objectName="welcomeSection")
    layout.addWidget(panel)
    inside = QVBoxLayout(panel)
    inside.setContentsMargins(16, 13, 16, 13)
    inside.setSpacing(9)
    row = QHBoxLayout()
    text = QVBoxLayout()
    text.setSpacing(4)
    text.addWidget(QLabel(title, objectName="heading", wordWrap=True))
    text.addWidget(QLabel(description, wordWrap=True))
    row.addLayout(text, 1)
    if action:
        row.addSpacing(10)
        row.addWidget(action)
    inside.addLayout(row)
    return inside


class Welcome(QDialog):
    save_key = Signal(str, str)
    download = Signal()
    _installed = Signal(bool)

    def __init__(self, conn, runner, speech: SpeechSetup, *, tray: bool):
        super().__init__()
        self.setWindowTitle("Welcome to DAHungarianTutor")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(710, 640)
        self.pages = QStackedWidget()
        page = QWidget()
        self.pages.addWidget(_scroll(page))
        body = QVBoxLayout(page)
        body.setContentsMargins(22, 18, 22, 12)
        body.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(14)
        logo = QLabel()
        logo.setPixmap(tray_icon.base_pixmap(56))
        header.addWidget(logo)
        title = QVBoxLayout()
        title.addWidget(QLabel("Welcome to DAHungarianTutor", objectName="welcomeTitle",
                               wordWrap=True))
        title.addWidget(QLabel("Learn Hungarian in short lessons that pop up while you work.",
                               wordWrap=True))
        header.addLayout(title, 1)
        body.addLayout(header)
        if tray:
            controls = ("Left-click the tray icon to start a lesson.\n"
                        "Right-click it for targeted practice (grammar, verb endings, "
                        "conversations) and Settings.")
        else:
            controls = ("Choose Lesson now in the main window to start a lesson.\n"
                        "Open its menu for targeted practice (grammar, verb endings, "
                        "conversations) and Settings.")
        self.overview = QLabel(
            f"{controls}\n"
            "Words, listening, grammar lessons and the café conversation work without AI.",
            wordWrap=True)
        body.addWidget(self.overview)

        ai = _section(body, "AI tutor",
                      "Get feedback on your answers, extra exercises, explanations and "
                      "conversations. Your provider charges for use. A NanoGPT API key covers "
                      "all of these features.")
        self.provider = QComboBox(accessibleName="AI provider")
        for name in ("nanogpt", "anthropic", "openrouter"):
            self.provider.addItem(PROVIDERS[name].label, name)
        self.key = QLineEdit(placeholderText="Paste your API key", accessibleName="API key")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.save = QPushButton("Save key")
        self.save.setEnabled(False)
        self.saving = False
        self.saved = set()
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.key.textChanged.connect(self._typed)
        self.save.clicked.connect(self._save)
        self.key_row = QHBoxLayout()
        self.key_row.addWidget(self.provider)
        self.key_row.addWidget(self.key, 1)
        self.key_row.addWidget(self.save)
        ai.addLayout(self.key_row)
        self.key_status = QLabel(objectName="dim", wordWrap=True)
        ai.addWidget(self.key_status)
        self._provider_changed()

        self.voice = QPushButton("Download Piper")
        self.voice.clicked.connect(self.download)
        voice = _section(body, "Voices",
                         "With a NanoGPT key, its clear voices read Hungarian. Without one, "
                         "Piper is free (90 MB) but harder to understand.", self.voice)
        self.progress = SpeechProgress(speech)
        voice.addWidget(self.progress)
        if speech.running:
            self.progress.show()
            self.progress.text.setText(speech.state)
        self.speech = speech
        self.voice.setVisible(not speech.running)
        speech.progress.connect(self._downloading)
        speech.finished.connect(self._downloaded)
        self._installed.connect(self._ready)
        self._check_voice()

        self.addons = QPushButton("Explore add-ons")
        extras = _section(body, "Add-ons",
                          "The word deck and FSI course are included. Add native recordings, "
                          "stories and dialogues from free or purchased materials.", self.addons)
        self.import_status = QLabel(objectName="dim", wordWrap=True)
        self.import_status.hide()
        extras.addWidget(self.import_status)
        self.panel = AddonsPanel(conn, runner)
        self.pages.addWidget(_scroll(self.panel))
        self.addons.clicked.connect(self._open_addons)
        runner.progress.connect(self._importing)
        runner.finished.connect(self._imported)
        body.addWidget(QLabel("Everything here is optional. You can return to AI, Audio and "
                              "Add-ons in Settings at any time.", objectName="dim", wordWrap=True))
        body.addStretch(1)

        self.back = QPushButton("Back to welcome")
        self.back.clicked.connect(self._back)
        self.back.hide()
        self.deck = QLabel("Preparing your first lesson…", wordWrap=True, objectName="dim")
        self.done_button = QPushButton("Finish")
        self.done_button.clicked.connect(lambda: self._finish(False))
        self.lesson = QPushButton("Start a lesson", objectName="primary")
        self.lesson.clicked.connect(lambda: self._finish(True))
        self.lesson.setEnabled(False)
        footer = QHBoxLayout()
        footer.setContentsMargins(22, 2, 22, 16)
        footer.addWidget(self.back)
        footer.addWidget(self.deck, 1)
        footer.addWidget(self.done_button)
        footer.addWidget(self.lesson)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.pages)
        layout.addLayout(footer)
        # A stray Enter must never start a download, an import or a key save.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.done_button.setFocus()

    def resizeEvent(self, event) -> None:
        self.key_row.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 610
                                  else QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)

    def _finish(self, start: bool) -> None:
        if self.key.text().strip() and not self.saving:
            self._back()
            self.key_status.setText("Choose Save key or clear the field to continue without it.")
            self.key.setFocus()
            self.pages.currentWidget().ensureWidgetVisible(self.key)
        elif start:
            self.accept()
        else:
            self.reject()

    def deck_ready(self) -> None:
        self.lesson.setEnabled(True)
        self.deck.setText("Your first lesson is ready.")

    def _provider_changed(self) -> None:
        self.key.clear()
        self._check_key()

    def _check_key(self, tries: int = 4) -> None:
        if self.saving or self.key.text():
            return
        name = self.provider.currentData()
        found = name in self.saved or keys.peek(name)
        self.key.setEnabled(not found)
        if found:
            self.key_status.setText("Key already available. Manage it in Settings › AI.")
        else:
            self.key_status.setText("Save the key in this computer’s keyring.")
            if found is None and tries:
                QTimer.singleShot(1000, self, lambda: self._check_key(tries - 1))

    def _typed(self) -> None:
        self.save.setEnabled(bool(self.key.text().strip()) and not self.saving)
        if not self.saving and not self.key.text():
            self.key_status.setText("Save the key in this computer’s keyring.")

    def _save(self) -> None:
        name = self.provider.currentData()
        if keys.peek(name):
            self._provider_changed()
            return
        self.saving = True
        self.key.setEnabled(False)
        self.provider.setEnabled(False)
        self.save.setEnabled(False)
        self.key_status.setText("Saving to your keyring…")
        self.save_key.emit(name, self.key.text().strip())

    def key_result(self, name: str, ok: bool) -> None:
        self.saving = False
        self.provider.setEnabled(True)
        if ok:
            self.saved.add(name)
            self.key.clear()
            self.key_status.setText(f"{PROVIDERS[name].label} key saved. Test it in Settings › AI.")
        else:
            self.key.setEnabled(True)
            self._typed()
            self.key_status.setText("Couldn’t save the key. Unlock your keyring and try again.")

    def _check_voice(self) -> None:
        def check():
            try:
                self._installed.emit(piper.ready())
            except (OSError, RuntimeError):
                pass  # The profile is unavailable or the window has closed.
        threading.Thread(target=check, daemon=True, name="welcome-voice").start()

    def _ready(self, installed: bool) -> None:
        if installed and not self.speech.running and not self.speech.state:
            self.voice.setText("Piper installed")
            self.voice.setEnabled(False)

    def _downloading(self, _text: str) -> None:
        self.voice.hide()

    def _downloaded(self, ok: bool, _text: str) -> None:
        self.voice.setVisible(not ok)

    def _open_addons(self) -> None:
        self.panel.refresh()
        self.pages.setCurrentIndex(1)
        self.back.show()
        self.deck.hide()
        self.lesson.hide()
        self.back.setFocus()

    def _back(self) -> None:
        self.pages.setCurrentIndex(0)
        self.back.hide()
        self.deck.show()
        self.lesson.show()
        self.addons.setFocus()

    def _importing(self, text: str, _done: int, _total: int) -> None:
        self.import_status.setText(text)
        self.import_status.setVisible(bool(text))

    def _imported(self, text: str, _mark: str) -> None:
        self.import_status.setText(text)
        self.import_status.show()
