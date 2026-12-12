# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask a question (a lesson's Ask button, or Q): a short chat with the AI about the card,
for when the answer and the explanation don't help. The AI is told everything about the
card (ask.py). Nothing is kept: closing the window ends it.

Every call runs on a worker thread with a time limit; an answer that comes after the
limit, or after the window has moved on, is dropped.
"""

from __future__ import annotations

import html
import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import ask
from ..ai.client import AIError
from . import theme
from .accents import LetterBar

log = logging.getLogger(__name__)


class AskWindow(QWidget):
    answered = Signal(int, object)          # serial, (reply, model) or the AIError

    def __init__(self, about: str, chat: ask.Chat, model: Callable[[], str],
                 no_model: str = ""):
        """`about`: the card in a line, for the title; `model`: the model to ask (called
        on the worker thread); `no_model`: why it can't be asked, if it can't."""
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: ask about this card")
        self.resize(560, 520)
        self.chat = chat
        self.model = model
        self.serial = 0
        self.busy = False
        self.asked = ""                 # the question on its way, back in the box if it fails
        self.about = QLabel(f"About: {about}", objectName="dim")
        self.about.setWordWrap(True)
        self.talk = QTextBrowser()
        self.talk.setOpenLinks(False)
        self.talk.setAccessibleName("The conversation")
        self.status = QLabel(objectName="dim")
        self.status.setWordWrap(True)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask anything about this card…")
        self.input.returnPressed.connect(self.send)
        self.letters = LetterBar(self.input)     # a question may quote Hungarian
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        row.addWidget(self.send_button)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.about)
        lay.addWidget(self.talk, 1)
        lay.addWidget(self.status)
        lay.addLayout(row)
        lay.addWidget(self.letters)
        self.answered.connect(self._answered)
        self._say("teacher", "What's confusing about this card? Ask in English (or "
                  "Hungarian). This chat isn't kept: it ends when you close the window.")
        if no_model:
            self.status.setText(no_model)
            self.input.setEnabled(False)
            self.letters.setEnabled(False)
            self.send_button.setEnabled(False)

    def _say(self, who: str, text: str) -> None:
        colour = theme.colour("accent" if who == "learner" else "text")
        name = "You" if who == "learner" else "Teacher"
        body = html.escape(text).replace("\n", "<br>")
        self.talk.append(f"<p><b style='color:{colour}'>{name}:</b> {body}</p>")

    def send(self) -> None:
        text = self.input.text().strip()
        if not text or self.busy:
            return
        if self.chat.full():
            self.status.setText("That's as long as a chat about one card goes: close it, "
                                "and ask again if you need to.")
            return
        self.input.clear()
        self.asked = text
        self.chat.messages.append(("learner", text))
        self._say("learner", text)
        self.busy = True
        self.send_button.setEnabled(False)
        self.status.setText("Asking the AI… (a few seconds)")
        self.serial += 1
        serial = self.serial
        chat = ask.Chat(self.chat.context, list(self.chat.messages))

        def work() -> None:
            try:
                result = ask.ask(self.model(), chat)
            except AIError as exc:
                result = exc
            except Exception as exc:            # said, not a crash
                log.warning("ask: %s", exc, exc_info=True)
                result = AIError(f"the question failed: {exc}")
            try:
                self.answered.emit(serial, result)
            except RuntimeError:
                pass                            # the window has gone

        threading.Thread(target=work, name="dateacher-ask", daemon=True).start()
        QTimer.singleShot(int((ask.TIMEOUT + 2) * 1000), self,
                          lambda: self._answered(serial, AIError("no answer in time")))

    def _answered(self, serial: int, result) -> None:
        if serial != self.serial or not self.busy:
            return                              # late, or already decided
        self.busy = False
        self.send_button.setEnabled(True)
        if isinstance(result, Exception):
            # Not part of the chat: it goes back in the box, to send again.
            self.chat.messages.pop()
            self.status.setText(f"No answer: {result}. Your question is back in the box: "
                                "Send tries again.")
            if not self.input.text():
                self.input.setText(self.asked)
            return
        reply, _model = result
        self.chat.messages.append(("teacher", reply))
        self._say("teacher", reply)
        self.status.clear()
        self.input.setFocus()

    def closeEvent(self, event) -> None:
        self.serial += 1                        # whatever is on its way is dropped
        self.busy = False
        super().closeEvent(event)
