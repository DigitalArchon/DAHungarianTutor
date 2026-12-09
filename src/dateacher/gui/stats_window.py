# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stats: progress, accuracy, streak, the week ahead, each grammar point, new words."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config, stats
from . import theme

ANKI_LIMIT = 30.0


class Forecast(QWidget):
    """Bars: items due each of the next seven days."""

    def __init__(self):
        super().__init__()
        self.days: list[tuple[str, int]] = []
        self.setMinimumHeight(120)

    def set_days(self, days: list[tuple[str, int]]) -> None:
        self.days = days
        self.update()

    def paintEvent(self, _event) -> None:
        if not self.days:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        top = max(n for _, n in self.days) or 1
        slot = w / len(self.days)
        label_h, value_h = 18, 16
        for i, (day, n) in enumerate(self.days):
            bar_h = (h - label_h - value_h) * n / top
            x = i * slot + slot * 0.2
            rect = QRectF(x, h - label_h - bar_h, slot * 0.6, bar_h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.colour("accent" if i == 0 else "primary")))
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QColor(theme.colour("text_dim")))
            p.drawText(QRectF(i * slot, h - label_h, slot, label_h),
                       Qt.AlignmentFlag.AlignCenter, "today" if i == 0 else day)
            p.setPen(QColor(theme.colour("text")))
            p.drawText(QRectF(i * slot, h - label_h - bar_h - value_h, slot, value_h),
                       Qt.AlignmentFlag.AlignCenter, str(n))
        p.end()


class StatsWindow(QWidget):
    changed = Signal()
    _anki_done = Signal(int, str)

    def __init__(self, conn: sqlite3.Connection, cfg: config.Config):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: stats")
        self.resize(900, 640)
        self.conn = conn
        self.cfg = cfg
        self.anki_serial = 0
        self._anki_done.connect(self._anki_finished)

        self.numbers = QGridLayout()
        self.labels: dict[str, QLabel] = {}
        for i, (key, title) in enumerate((
                ("streak", "Day streak"), ("today", "Reviews today"),
                ("accuracy", "Right, last 7 days"), ("words", "Words learning / known"),
                ("grammar", "Grammar points started"))):
            value = QLabel(objectName="heading")
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            caption = QLabel(title, objectName="dim")
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.numbers.addWidget(value, 0, i)
            self.numbers.addWidget(caption, 1, i)
            self.labels[key] = value
        # Under the week's percentage: how each skill went, as counts.
        self.skills = QLabel(objectName="dim")
        self.skills.setWordWrap(True)
        self.forecast = Forecast()

        self.points = QTableWidget(0, 3)
        self.points.setHorizontalHeaderLabels(["Grammar point", "Reviews", "Right"])
        self.points.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.points.verticalHeader().hide()
        self.points.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

        self.new_words = QListWidget()
        self.new_words.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # They say which words they act on: with none selected, it's all of them.
        self.add_button = add = QPushButton()
        add.clicked.connect(self._add_words)
        self.anki_button = anki = QPushButton()
        anki.clicked.connect(self._send_to_anki)
        self.new_words.itemSelectionChanged.connect(self._name_buttons)
        self._name_buttons()
        self.word_status = QLabel(objectName="dim")
        self.word_status.setWordWrap(True)
        word_buttons = QHBoxLayout()
        word_buttons.addWidget(add)
        word_buttons.addWidget(anki)
        word_buttons.addStretch(1)

        right = QVBoxLayout()
        right.addWidget(QLabel("New words met in exercises", objectName="heading"))
        right.addWidget(self.new_words, 1)
        right.addLayout(word_buttons)
        right.addWidget(self.word_status)
        lower = QHBoxLayout()
        lower.addWidget(self.points, 3)
        lower.addLayout(right, 2)
        lay = QVBoxLayout(self)
        lay.addLayout(self.numbers)
        lay.addWidget(self.skills)
        lay.addWidget(QLabel("Due in the next 7 days", objectName="heading"))
        lay.addWidget(self.forecast)
        lay.addLayout(lower, 1)

    def refresh(self) -> None:
        s = stats.summary(self.conn, datetime.now().astimezone())
        self.labels["streak"].setText(str(s.streak))
        self.labels["today"].setText(str(s.reviews_today))
        self.labels["accuracy"].setText("–" if s.accuracy_week is None
                                        else f"{s.accuracy_week:.0%}")
        self.labels["words"].setText(f"{s.learning} / {s.known}")
        self.labels["grammar"].setText(f"{s.grammar_started} of {s.grammar_total}")
        self.skills.setText("   ·   ".join(f"{what}: {right} of {total}"
                                           for what, right, total in s.skills)
                            or "Answers this week, skill by skill, will show here.")
        self.forecast.set_days(s.forecast)
        self.points.setRowCount(len(s.points))
        for row, ps in enumerate(s.points):
            for col, text in enumerate((ps.title, str(ps.reviews),
                                        "–" if ps.accuracy is None else f"{ps.accuracy:.0%}")):
                self.points.setItem(row, col, QTableWidgetItem(text))
        self.new_words.clear()
        for hu, en in stats.new_words(self.conn):
            item = QListWidgetItem(f"{hu} — {en}")
            item.setData(Qt.ItemDataRole.UserRole, (hu, en))
            self.new_words.addItem(item)
        self._name_buttons()

    def _name_buttons(self) -> None:
        picked = len(self.new_words.selectedItems())
        which = f"the {picked} selected" if picked else "all"
        self.add_button.setText(f"&Add {which} to my words")
        self.anki_button.setText(f"Send {which} to A&nki")
        some = self.new_words.count() > 0
        self.add_button.setEnabled(some)
        self.anki_button.setEnabled(some)
        self.anki_button.setToolTip(f"Into the Anki deck {self.cfg.anki.new_words_deck} "
                                    "(Settings › Learning), through AnkiConnect")

    def _selected_words(self) -> list[tuple[str, str]]:
        items = self.new_words.selectedItems() or [
            self.new_words.item(i) for i in range(self.new_words.count())]
        return [i.data(Qt.ItemDataRole.UserRole) for i in items]

    def _add_words(self) -> None:
        words = self._selected_words()
        try:
            n = stats.add_words(self.conn, words)
        except sqlite3.OperationalError:
            self.word_status.setText("The database is busy; try again in a moment.")
            return
        self.word_status.setText(f"Added {n} words to your list.")
        self.refresh()
        self.changed.emit()

    def _send_to_anki(self) -> None:
        words = self._selected_words()
        if not words:
            return
        self.anki_serial += 1
        serial = self.anki_serial
        url, deck = self.cfg.anki.connect_url, self.cfg.anki.new_words_deck
        self.word_status.setText("Sending to Anki…")

        def work() -> None:
            from ..anki.connect import AnkiConnect, AnkiConnectError
            try:
                n = AnkiConnect(url).add_notes(deck, words)
                self._anki_done.emit(serial, f"Added {n} notes to {deck} in Anki.")
            except (AnkiConnectError, ValueError) as exc:
                self._anki_done.emit(serial, str(exc))

        threading.Thread(target=work, name="dateacher-anki", daemon=True).start()
        QTimer.singleShot(int(ANKI_LIMIT * 1000), self, lambda: self._anki_done.emit(
            serial, "Anki didn't answer."))

    def _anki_finished(self, serial: int, text: str) -> None:
        if serial == self.anki_serial:
            self.anki_serial += 1
            self.word_status.setText(text)
