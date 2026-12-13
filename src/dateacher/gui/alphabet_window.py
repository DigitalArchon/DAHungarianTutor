# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hungarian alphabet flashcards (tray menu), with bundled offline audio.

Browse: choose any letter and its name is said (unless muted); reveal its sound, hear
its name again and an example word.
Test yourself: the letters shuffled, one at a time; say it, reveal it (its name is
heard), then I knew it or Not yet. A letter not known yet comes back a few cards later,
and the round ends with which ones to go over again. Nothing is saved: the letters stay
out of the timed lessons and their schedule (only whether the names are muted is kept,
by whoever opens the window).
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .media import AudioPlayer

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
COMES_BACK_AFTER = 3                 # a letter not known yet: this many cards later
CARD, SUMMARY = range(2)


@dataclass(frozen=True)
class Letter:
    spelling: str
    name: str
    word: str
    meaning: str
    guide: str
    recording: str

    @property
    def name_audio(self) -> Path:
        return RESOURCES / "alphabet_audio" / f"{self.spelling}.wav"

    @property
    def word_audio(self) -> Path:
        folder = "deck_audio" if self.recording.endswith(".mp3") else "alphabet_audio"
        return RESOURCES / folder / self.recording


def letters() -> list[Letter]:
    return [Letter(*line.split("\t")) for line in
            (RESOURCES / "alphabet.tsv").read_text("utf-8").splitlines()
            if line and not line.startswith("#")]


class AlphabetWindow(QWidget):
    def __init__(self, muted: bool = False, on_mute: Callable[[bool], None] | None = None):
        """`muted`: letter names aren't said by themselves (as it was left last time);
        `on_mute` is told when that changes, to keep it."""
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: alphabet practice")
        self.resize(660, 460)
        self.cards = letters()
        self.audio = AudioPlayer(self)
        self.on_mute = on_mute
        self.rng = random.Random()
        # The test: rows still to answer (the next first), rows answered Not yet at
        # least once, and how many were known the first time.
        self.testing = False
        self.deck: list[int] = []
        self.missed: list[int] = []
        self.known_first_time = 0
        self.round_size = 0

        self.list = QListWidget()
        self.list.setAccessibleName("Choose a Hungarian letter")
        self.list.addItems([c.spelling.capitalize() for c in self.cards])
        self.progress = QLabel(objectName="dim")
        self.progress.setWordWrap(True)
        self.title = QLabel(objectName="lessonPrompt")
        self.guide = QLabel(wordWrap=True)
        self.example = QLabel(wordWrap=True)
        self.name_button = QPushButton("Hear letter name")
        self.name_button.clicked.connect(lambda: self.audio.play_file(self.card.name_audio))
        # A letter's name is said as it's chosen, and in a test as its sound is shown:
        # this stops that (Hear letter name still plays it).
        self.mute_button = QPushButton()
        self.mute_button.setCheckable(True)
        self.mute_button.setChecked(muted)
        self.mute_button.toggled.connect(self._muted)
        self._mute_words(muted)
        self.example_button = QPushButton("Hear example")
        self.example_button.clicked.connect(lambda: self.audio.play_file(self.card.word_audio))
        self.reveal = QPushButton("&Show sound")
        self.reveal.setCheckable(True)
        self.reveal.toggled.connect(self._reveal)
        self.knew = QPushButton("I &knew it")
        self.knew.clicked.connect(lambda: self._answer(True))
        self.not_yet = QPushButton("&Not yet")
        self.not_yet.clicked.connect(lambda: self._answer(False))
        self.previous = QPushButton("Previous letter")
        self.previous.setShortcut("Alt+Left")
        self.previous.clicked.connect(lambda: self.list.setCurrentRow(self.list.currentRow() - 1))
        self.next = QPushButton("Next letter")
        self.next.setShortcut("Alt+Right")
        self.next.clicked.connect(lambda: self.list.setCurrentRow(self.list.currentRow() + 1))
        self.test_button = QPushButton("&Test yourself")
        self.test_button.clicked.connect(lambda: self.start_test())
        self.stop_button = QPushButton("Stop the &test")
        self.stop_button.clicked.connect(self.end_test)

        card = QWidget()
        detail = QVBoxLayout(card)
        detail.setContentsMargins(0, 0, 0, 0)
        # The letter and its name stay put at the top. Show sound opens one box under
        # itself, with everything about the sound in it: the name's button used to sit
        # in the middle of what it opened, part above it and part below.
        names = QHBoxLayout()
        names.addWidget(self.name_button, 1)
        names.addWidget(self.mute_button)
        self.sound = QFrame(objectName="soundBox")
        self.sound.setFrameShape(QFrame.Shape.StyledPanel)
        inside = QVBoxLayout(self.sound)
        for widget in (self.guide, self.example, self.example_button):
            inside.addWidget(widget)
        detail.addWidget(self.progress)
        detail.addWidget(self.title)
        detail.addLayout(names)
        detail.addWidget(self.reveal)
        detail.addWidget(self.sound)
        answers = QHBoxLayout()
        answers.addWidget(self.not_yet)
        answers.addWidget(self.knew)
        detail.addLayout(answers)
        detail.addStretch()
        navigation = QHBoxLayout()
        navigation.addWidget(self.previous)
        navigation.addWidget(self.next)
        detail.addLayout(navigation)

        summary = QWidget()
        self.summary_text = QLabel(wordWrap=True, objectName="lessonInstruction")
        self.again_button = QPushButton("Go over &these letters again")
        self.again_button.clicked.connect(lambda: self.start_test(list(self.missed)))
        self.all_button = QPushButton("Test &all the letters again")
        self.all_button.clicked.connect(lambda: self.start_test())
        done = QPushButton("&Back to the letters")
        done.clicked.connect(self.end_test)
        lay = QVBoxLayout(summary)
        lay.setContentsMargins(0, 0, 0, 0)
        for widget in (self.summary_text, self.again_button, self.all_button, done):
            lay.addWidget(widget)
        lay.addStretch()

        self.stack = QStackedWidget()
        self.stack.addWidget(card)
        self.stack.addWidget(summary)
        right = QVBoxLayout()
        right.addWidget(self.stack, 1)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(self.test_button)
        bottom.addWidget(self.stop_button)
        right.addLayout(bottom)
        layout = QHBoxLayout(self)
        layout.addWidget(self.list, 1)
        layout.addLayout(right, 4)
        self.list.currentRowChanged.connect(self._chosen)
        self.list.setCurrentRow(0)
        self._browse_controls()

    @property
    def card(self) -> Letter:
        return self.cards[self.list.currentRow()]

    # -- browsing ----------------------------------------------------------------------

    def _browse_controls(self) -> None:
        for widget in (self.list, self.previous, self.next, self.test_button):
            widget.setVisible(not self.testing)
        self.stop_button.setVisible(self.testing)

    def _chosen(self, row: int) -> None:
        """A letter chosen (clicked, or reached with the arrows or the buttons): shown,
        and its name said. Not in a test, where the name is the answer, nor before the
        window is on show."""
        self._select(row)
        if row >= 0 and not self.testing and self.isVisible() and not self.muted:
            self.audio.play_file(self.card.name_audio)

    @property
    def muted(self) -> bool:
        return self.mute_button.isChecked()

    def _mute_words(self, muted: bool) -> None:
        self.mute_button.setText("Unmute letter names" if muted else "Mute letter names")
        self.mute_button.setToolTip(
            "Letter names are muted: a letter's name is only said when you press Hear "
            "letter name. Press to hear it again whenever you choose a letter."
            if muted else
            "A letter's name is said when you choose the letter, and in a test when you "
            "show its sound. Press to stop that; Hear letter name still plays it.")

    def _muted(self, muted: bool) -> None:
        self._mute_words(muted)
        if muted:
            self.audio.stop()
        if self.on_mute is not None:
            self.on_mute(muted)

    def _select(self, row: int) -> None:
        if row < 0:
            return
        self.audio.stop()
        self.title.setText(f"{self.card.spelling.capitalize()}   {self.card.spelling}")
        self.guide.setText(self.card.guide)
        self.example.setText(f"{self.card.word} — {self.card.meaning}")
        self.reveal.blockSignals(True)
        self.reveal.setChecked(False)
        self.reveal.blockSignals(False)
        self._details(False)
        self.previous.setEnabled(row > 0)
        self.next.setEnabled(row + 1 < len(self.cards))
        self._say_progress()

    def _say_progress(self) -> None:
        if not self.testing:
            self.progress.setText(f"Letter {self.list.currentRow() + 1} of {len(self.cards)}")
            return
        done = self.round_size - len(set(self.deck))
        again = f" · {len(self.missed)} to go over again" if self.missed else ""
        self.progress.setText(f"Say it, then show its sound · {done} of {self.round_size} "
                              f"done{again}")

    def _reveal(self, shown: bool) -> None:
        self._details(shown)
        if shown and self.testing:
            if not self.muted:
                self.audio.play_file(self.card.name_audio)     # was it what you said?
            self.knew.setFocus()

    def _details(self, shown: bool) -> None:
        self.reveal.setText("Hide sound" if shown else "&Show sound")
        self.name_button.setText(f"Hear letter name ({self.card.name})" if shown
                                 else "Hear letter name")
        self.sound.setVisible(shown)
        for widget in (self.knew, self.not_yet):
            widget.setVisible(self.testing and shown)
        # In a test the name would give the answer away before it's shown: the button
        # keeps its place (nothing jumps as the sound is shown) but waits.
        self.name_button.setEnabled(shown or not self.testing)
        self.name_button.setToolTip("" if self.name_button.isEnabled() else
                                    "The name is the answer: show the sound first")

    # -- the test ----------------------------------------------------------------------

    def start_test(self, rows: list[int] | None = None) -> None:
        """A round over these letters (all of them by default), shuffled."""
        rows = list(rows) if rows else list(range(len(self.cards)))
        self.rng.shuffle(rows)
        self.deck, self.missed = rows, []
        self.round_size, self.known_first_time = len(rows), 0
        self.testing = True
        self._browse_controls()
        self.stack.setCurrentIndex(CARD)
        self._show_next()

    def _show_next(self) -> None:
        if not self.deck:
            self._finish()
            return
        self.list.setCurrentRow(self.deck[0])
        self._select(self.deck[0])            # the same row twice in a row still resets
        self.reveal.setFocus()

    def _answer(self, knew: bool) -> None:
        if not self.testing or not self.deck:
            return
        row = self.deck.pop(0)
        if knew:
            self.known_first_time += row not in self.missed
        else:
            if row not in self.missed:
                self.missed.append(row)
            self.deck.insert(min(COMES_BACK_AFTER, len(self.deck)), row)
        self._show_next()

    def _finish(self) -> None:
        self.audio.stop()
        names = ", ".join(self.cards[r].spelling.capitalize() for r in self.missed)
        text = (f"All {self.round_size} letters done: {self.known_first_time} known the first "
                "time.")
        if self.missed:
            text += f"\n\nWorth going over again: {names}."
        self.summary_text.setText(text)
        self.again_button.setVisible(bool(self.missed))
        self.stack.setCurrentIndex(SUMMARY)
        (self.again_button if self.missed else self.all_button).setFocus()

    def end_test(self) -> None:
        self.testing = False
        self.deck = []
        self._browse_controls()
        self.stack.setCurrentIndex(CARD)
        self._select(self.list.currentRow())

    def closeEvent(self, event) -> None:
        self.audio.release()
        if self.testing:
            self.end_test()
        super().closeEvent(event)
