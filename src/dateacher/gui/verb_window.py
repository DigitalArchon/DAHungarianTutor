# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""On-demand verb practice, separate from the learner's grammar course."""
from __future__ import annotations

import copy
import html
import sqlite3
import threading
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import ask
from ..ai import keys, roles
from ..grammar import verb_sentences
from ..grammar.verb_practice import (
    MODES,
    REASONS,
    STATE,
    STYLES,
    Options,
    Progress,
    Record,
    Session,
    add_reviews,
)
from ..grammar.verbs import (
    NONE,
    PEOPLE,
    TEACHING,
    TITLES,
    Form,
    forms,
    normalize,
    pair,
    stage_forms,
    table,
)
from . import theme
from .accents import LetterBar
from .verb_audio import VerbAudio

HOME, DRILL, SUMMARY = range(3)
ROWS = 12
INTRO = {
    "quick": "A mix of weak endings, reviews, recent patterns and different verbs.",
    "weak": "Work on missed endings with the same verbs and with different ones.",
    "test": "Write the answers without hints or retries. Only patterns you've met come up.",
    "verb": "Choose a verb or type its Hungarian name. Practise its forms across the stages.",
}


def rich_label() -> QLabel:
    label = QLabel(wordWrap=True)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    return label


def marked(f: Form) -> str:
    end = f.tails[0]
    return (f"{html.escape(f.stem)}<b style='color:{theme.colour('accent')}'>"
            f"{html.escape(end)}</b>" + (" (no ending)" if not end else ""))


def examples(rows: list[Form]) -> str:
    lines = []
    for f in rows:
        other = " / ".join(f.words[1:])
        also = f" or {other}" if other else ""
        lines.append(f"<tr><td>{f.who}</td><td>{marked(f)}{also}</td>"
                     f"<td>{html.escape(f.english)}</td>"
                     f'<td><a href="{f.word}" style="color:{theme.colour("accent")}">'
                     f"Play</a></td></tr>")
    return "<table width='100%' cellpadding='3'>" + "".join(lines) + "</table>"


def preview(stage: int) -> list[Form]:
    pool = stage_forms(stage)
    if stage == 10:
        return [f for f in pool if f.base == "lát" and f.person in (0, 1, 3)]
    if stage == 17:
        return [f for f in pool if f.base == "tanul" and f.person == 0]
    if stage == 16:
        return [f for f in pool if f.base == "tanul" and f.person < 3]
    if stage in (1, 2, 3, 4):
        return [f for f in pool if f.base in ("tanul", "beszél", "ül")
                and (stage != 4 or f.person in (0, 4))]
    if stage == 5:
        return [f for f in pool if f.person == 1]
    if stage == 11:
        return list(pool)
    return list(table(pool[0]))


def report(progress: Progress, patterns: list[Form]) -> str:
    # A one-verb view must give the same assessment as the whole table.
    sizes = Counter(f.skill for f in forms())
    rows = []
    for f in patterns:
        r = progress.records.get(f.skill, Record())
        score = f"{r.accuracy}% ({len(r.recent)} tried)" if r.recent else "—"
        issues = ", ".join(f"{html.escape(word)} ({REASONS[why]})"
                           for word, why in r.trouble.items())
        rows.append(f"<tr><td>{f.who}</td><td>{f.family} · {f.ending}</td>"
                    f"<td>{r.label(min(3, sizes[f.skill]))}</td>"
                    f"<td>{score}</td><td>{issues}</td></tr>")
    return "<table width='100%' cellpadding='3'>" + "".join(rows) + "</table>"


class VerbWindow(QWidget):
    sentence_ready = Signal(object, object)

    def __init__(self, conn, settings, engine, remember, open_question):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: verb endings")
        self.resize(800, 655)
        self.conn = conn
        self.settings = settings
        self.remember = remember
        self.open_question = open_question
        self.progress = Progress.load(conn)
        self.db_path = Path(conn.execute("PRAGMA database_list").fetchone()[2])
        self.request: threading.Event | None = None
        self.sentence_ready.connect(self._written)
        self.audio = VerbAudio(engine, self)
        self.clock = QTimer(self, singleShot=True)
        self.clock.timeout.connect(self.finish)
        self.stack = QStackedWidget()
        for page in (self._home_page(), self._drill_page(), self._summary_page()):
            scroll = QScrollArea(widgetResizable=True)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        lay = QVBoxLayout(self)
        lay.addWidget(self.stack)
        self.status = QLabel(wordWrap=True, objectName="dim")
        lay.addWidget(self.status)
        self.audio.status.connect(self.status.setText)
        self.audio.failed.connect(self._no_audio)
        self.home()

    def _home_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(12)
        lay.addWidget(QLabel("Verb endings", objectName="lessonPrompt"))
        self.mode = QComboBox()
        for key, name in MODES.items():
            self.mode.addItem(name, key)
        self.stage = QComboBox()
        for n, title in enumerate(TITLES, 1):
            self.stage.addItem(f"{n}. {title}", n)
        self.verb = QComboBox(editable=True)
        self.verb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.verb.addItems(sorted({f.base for f in forms()}))
        self.verb.setCurrentText("tanul")
        self.person = QComboBox()
        self.person.addItems(["Everyone", *PEOPLE])
        self.exercise = QComboBox()
        for key, name in STYLES.items():
            self.exercise.addItem(name, key)
        self.length = QComboBox()
        for n in (10, 20, 50):
            self.length.addItem(f"{n} questions", n)
        self.length.addItem("5 minutes", -1)
        self.length.addItem("Until I stop", 0)
        self.controls = QFormLayout()
        for label, box in (("Practice", self.mode), ("Stage", self.stage), ("Verb", self.verb),
                           ("Who", self.person), ("Exercise", self.exercise),
                           ("Length", self.length)):
            self.controls.addRow(label, box)
            box.setAccessibleName(label)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        lay.addLayout(self.controls)
        row = QHBoxLayout()
        self.start_button = QPushButton("Start", objectName="primary")
        self.start_button.clicked.connect(self.start)
        row.addWidget(self.start_button)
        self.summary_line = QLabel(objectName="dim", wordWrap=True)
        row.addWidget(self.summary_line, 1)
        lay.addLayout(row)
        self.title = QLabel(objectName="heading", wordWrap=True)
        self.intro = QLabel(wordWrap=True)
        self.preview = rich_label()
        self.preview.linkActivated.connect(self.audio.say)
        self.progress_label = rich_label()
        for label in (self.title, self.intro, self.preview):
            lay.addWidget(label)
        pages = QHBoxLayout()
        self.page_info = QLabel(wordWrap=True)
        self.previous_page = QPushButton("Previous")
        self.next_page = QPushButton("Next")
        self.previous_page.clicked.connect(lambda: self._report(self.offset - ROWS))
        self.next_page.clicked.connect(lambda: self._report(self.offset + ROWS))
        pages.addWidget(self.page_info, 1)
        pages.addWidget(self.previous_page)
        pages.addWidget(self.next_page)
        lay.addLayout(pages)
        lay.addWidget(self.progress_label)
        lay.addStretch()
        for box in (self.mode, self.stage, self.person):
            box.currentIndexChanged.connect(self._describe)
        self.verb.currentTextChanged.connect(self._describe)
        return page

    def _drill_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(12)
        top = QHBoxLayout()
        self.count = QLabel(wordWrap=True, objectName="dim")
        top.addWidget(self.count, 1)
        self.stop_button = QPushButton("End round")
        self.stop_button.clicked.connect(self.finish)
        top.addWidget(self.stop_button)
        lay.addLayout(top)
        self.cue = QLabel(wordWrap=True, objectName="heading")
        self.meaning = QLabel(wordWrap=True)
        self.prompt = QLabel(wordWrap=True, objectName="lessonPrompt")
        for label in (self.cue, self.meaning, self.prompt):
            lay.addWidget(label)
        self.choices = []
        grid = QGridLayout()
        for i in range(6):
            b = QPushButton()
            b.clicked.connect(lambda checked=False, btn=b: self.check(btn.text()))
            self.choices.append(b)
            grid.addWidget(b, i // 3, i % 3)
        lay.addLayout(grid)
        entry = QHBoxLayout()
        self.answer = QLineEdit()
        self.answer.setAccessibleName("Your answer")
        self.answer.setMaxLength(64)
        entry.addWidget(self.answer, 1)
        self.none = QPushButton(NONE)
        self.none.clicked.connect(lambda: self.check(NONE))
        entry.addWidget(self.none)
        lay.addLayout(entry)
        self.letters = LetterBar(self.answer)
        lay.addWidget(self.letters)
        buttons = QHBoxLayout()
        self.next = QPushButton("Check", objectName="primary")
        self.next.clicked.connect(self.advance)
        self.play = QPushButton("Play")
        self.play.clicked.connect(lambda: self.audio.say(self.q.form.word))
        self.hint = QPushButton("Show endings")
        self.hint.clicked.connect(self._hint)
        self.fresh = QPushButton("New sentence with AI")
        self.fresh.clicked.connect(self._fresh)
        self.ask = QPushButton("Ask a question")
        self.ask.clicked.connect(self._ask)
        for b in (self.next, self.play, self.hint, self.ask, self.fresh):
            buttons.addWidget(b)
        buttons.addStretch()
        lay.addLayout(buttons)
        self.result = rich_label()
        self.note = QLabel(wordWrap=True)
        self.help_table = rich_label()
        self.help_table.linkActivated.connect(self.audio.say)
        for label in (self.result, self.note, self.help_table):
            lay.addWidget(label)
        lay.addStretch()
        return page

    def _summary_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(12)
        self.score = QLabel(wordWrap=True, objectName="lessonPrompt")
        self.details = QLabel(wordWrap=True)
        self.recommendation = QLabel(wordWrap=True, objectName="heading")
        self.review = QPushButton("Add missed forms to usual lessons")
        self.review.clicked.connect(self._add_reviews)
        self.review_note = QLabel(wordWrap=True, objectName="dim")
        self.back = QPushButton("Back to verb endings", objectName="primary")
        self.back.clicked.connect(self.home)
        for w in (self.score, self.details, self.recommendation, self.review,
                  self.review_note, self.back):
            lay.addWidget(w)
        lay.addStretch()
        return page

    def home(self):
        self.release()
        self.stack.setCurrentIndex(HOME)
        self.stage.setCurrentIndex(self.progress.next_stage - 1)
        self._describe()
        self._top()

    def _top(self):
        self.stack.currentWidget().verticalScrollBar().setValue(0)

    def _options(self) -> Options:
        mode = self.mode.currentData()
        stage = self.progress.next_stage if mode == "learn" else self.stage.currentData()
        style = "mix" if self.exercise.isHidden() else self.exercise.currentData()
        return Options(mode, stage, style, max(0, self.length.currentData()),
                       self.person.currentIndex() - 1 if mode in ("stage", "verb") else -1,
                       normalize(self.verb.currentText()))

    def _describe(self):
        mode = self.mode.currentData()
        self.controls.setRowVisible(self.stage, mode == "stage")
        self.controls.setRowVisible(self.verb, mode == "verb")
        self.controls.setRowVisible(self.person, mode in ("stage", "verb"))
        self.controls.setRowVisible(self.exercise, mode not in ("learn", "test") and
                                     not (mode == "stage" and self.stage.currentData() == 10))
        o = self._options()
        guided = mode in ("learn", "stage")
        self.title.setText(f"{o.stage}. {TITLES[o.stage - 1]}" if guided else MODES[mode])
        self.intro.setText(TEACHING[o.stage - 1] if guided else INTRO[mode])
        pool = stage_forms(o.stage) if guided else self.progress.met()
        rows = preview(o.stage) if guided else []
        if mode == "verb":
            pool = [f for f in forms() if f.base == o.verb]
            if pool:
                self.title.setText(f"{o.verb} · {pool[0].gloss}")
                rows = list(table(pool[0]))
        if mode == "weak":
            pool = self.progress.weak()
        pool = [f for f in pool if o.person in (-1, f.person)]
        self.start_button.setEnabled(bool(pool))
        self.summary_line.setText(
            "No weak endings yet. Try a quick drill." if mode == "weak" and not pool else
            "Choose a listed verb and a person it covers." if not pool else
            f"{len(self.progress.done)} of 17 stages completed  ·  "
            f"{sum(r.weak for r in self.progress.records.values())} patterns need work")
        self.preview.setText(examples(rows) if rows else "")
        self.preview.setVisible(bool(rows))
        if mode == "learn" and o.stage not in self.progress.done:
            self.intro.setText(self.intro.text() + " Advance with 80% right without help.")
        self.patterns = list({f.skill: f for f in pool}.values()) if mode != "test" else []
        self._report(0)

    def _report(self, offset):
        self.offset = offset
        n = len(self.patterns)
        for button in (self.previous_page, self.next_page):
            button.setVisible(n > ROWS)
        self.previous_page.setEnabled(offset > 0)
        self.next_page.setEnabled(offset + ROWS < n)
        self.progress_label.setVisible(bool(n))
        self.page_info.setVisible(bool(n))
        if n:
            page = f" · {offset + 1}–{min(offset + ROWS, n)} of {n}" if n > ROWS else ""
            self.page_info.setText("Progress · Last ten first attempts per ending" + page)
            self.progress_label.setText(report(self.progress, self.patterns[offset:offset + ROWS]))

    def start(self):
        self.release()
        self.session = Session(self.progress, self._options())
        if self.length.currentData() == -1:
            self.clock.start(300000)
        self.stack.setCurrentIndex(DRILL)
        self._show_question()

    def _show_question(self):
        self.audio.cancel()
        s = self.session
        self.q = q = s.current
        if not q:
            self.finish()
            return
        f = q.form
        self.answered = self.helped = False
        self.count.setText(f"{MODES[s.options.mode]}  ·  " + (
            "Try again" if q.retry else f"Question {s.asked + 1}" +
            (f" of {s.options.size}" if s.options.size else "")))
        # In a contrast pair the learner must choose the set, even in the hint.
        contrast = s.options.mode in ("learn", "stage") and s.options.stage == 10
        self.cue.setText(f"{f.time}   ·   {f.base} ({f.gloss})"
                         + ("" if q.reverse else f"   ·   {f.who}"))
        self.meaning.setText(f.english if not q.reverse else "")
        self.prompt.setText(q.prompt)
        self.answer.clear()
        self.answer.setReadOnly(False)
        self.answer.setPlaceholderText("Type the ending or the word" if f.stem
                                       else "Type the whole word")
        self.letters.setVisible(q.typed)
        self.answer.setVisible(q.typed)
        self.none.setVisible(q.typed and bool(f.stem) and f.stage <= 9)
        for i, b in enumerate(self.choices):
            b.setVisible(i < len(q.choices))
            if i < len(q.choices):
                b.setText(q.choices[i])
                b.setEnabled(True)
        self.next.setText("Check")
        self.next.setVisible(q.typed)
        self.hint.setVisible(s.options.mode != "test")
        self.hint.setText("Show endings")
        self.result.clear()
        self.note.setText("Type just the missing letters, or the whole word."
                          if q.typed and f.stem else "")
        self.help_table.hide()
        self.ask.hide()
        self.sentence = None
        self.fresh.setVisible(q.typed and not q.retry and s.options.mode != "test"
                              and not contrast and roles.available(
                                  self.settings().ai, "generator", keys.peek) is not False)
        self.play.setVisible(q.style == "listen")
        if q.reminder:
            self._hint()
        if q.style == "listen":
            self.audio.say(f.word)
        (self.answer if q.typed else self.choices[0]).setFocus()
        self._top()

    def _no_audio(self):
        if self.stack.currentIndex() == DRILL and self.q.style == "listen" and not self.answered:
            self.prompt.setText(f"{self.q.form.word} — who is it?")

    def _hint(self):
        if not self.help_table.isHidden():
            self.help_table.hide()
            self.hint.setText("Show endings")
            return
        self.helped = True
        f = self.q.form
        rows = list(table(f))
        if pair(f) and (self.session.options.stage == 10 or f.stage == 9):
            rows += list(table(pair(f)))
        self.help_table.setText(examples(rows))
        self.help_table.show()
        self.hint.setText("Hide endings")

    def keyPressEvent(self, event):
        if (self.stack.currentIndex() == DRILL and (self.answered or self.q.typed) and
                event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            self.advance()
        else:
            super().keyPressEvent(event)

    def advance(self):
        if self.answered:
            self._show_question()
        elif self.q.typed:
            self.check(self.answer.text())

    def check(self, text: str):
        if self.answered or not text.strip():
            return
        self.audio.cancel()
        self._cancel_request()
        self.fresh.hide()
        self.answered = True
        self.given = text
        f = self.q.form
        correct, note = self.session.answer(text, self.helped)
        self.remember(STATE, self.progress.encoded())
        self.answer.setReadOnly(True)
        for b in self.choices:
            b.setEnabled(False)
        self.none.hide()
        self.letters.hide()
        self.play.show()
        self.ask.show()
        self.next.show()
        self.next.setText("Next")
        self.next.setFocus()
        verdict = "Correct with help" if self.helped else "Correct"
        if not correct:
            verdict = "Incorrect · You chose " + html.escape(text)
        alternatives = " / ".join(f.words[1:])
        also = f" or {alternatives}" if alternatives else ""
        self.full = self.sentence.full if self.sentence else f.sentence
        self.result.setText(f"<b>{verdict}</b> · {f.who} → {marked(f)}{also}<br>"
                            f"{html.escape(self.full)}   ·   "
                            f"{html.escape(self.meaning.text() or f.english)}")
        self.note.setText(note)

    def _cancel_request(self):
        if self.request:
            self.request.set()
            self.request = None
            self.fresh.setText("New sentence with AI")
            self.status.clear()

    def _fresh(self):
        if self.request:
            self._cancel_request()
            return
        stop = self.request = threading.Event()
        self.fresh.setText("Cancel AI sentence")
        self.status.setText("Writing a new sentence. You can still answer the original.")
        cfg = copy.deepcopy(self.settings())
        f = self.q.form
        record = self.progress.records.get(f.skill, Record())
        trouble = [f"{base} ({REASONS[why]})" for base, why in record.trouble.items()]

        def work():
            try:
                result = verb_sentences.write(self.db_path, cfg, f, trouble, stop)
            except Exception:
                result = "Couldn’t write a sentence. Check Settings › AI or try again later."
            try:
                self.sentence_ready.emit(stop, result)
            except RuntimeError:
                pass  # closed

        threading.Thread(target=work, daemon=True, name="verb-sentence").start()
        QTimer.singleShot(90000, self, lambda: self._written(stop, "No new sentence in time."))

    def _written(self, stop, result):
        if stop is not self.request:
            return
        self._cancel_request()
        if isinstance(result, str):
            self.status.setText(result)
            return
        self.sentence = result
        self.prompt.setText(result.gap.replace("___", self.q.form.stem + "___"))
        self.meaning.setText(result.english)
        self.status.setText("AI sentence" if result.checked else
                            "AI sentence · no second model checked it")
        self.answer.setFocus()

    def _ask(self):
        f = self.q.form
        self.open_question(f"{f.base} → {f.word}", ask.Chat(
            f"{f.who}, {f.family}. {self.full} ({self.meaning.text() or f.english})\n"
            f"Task: {self.prompt.text()}. Accepted forms: {', '.join(f.words)}.\n"
            f"Learner answered: {self.given[:100]}. {self.note.text()}\n"
            f"Right without help on this pattern in the last ten attempts: "
            f"{self.progress.records[f.skill].accuracy}%."))

    def finish(self):
        self.release()
        s = self.session
        if not s.asked:
            self.home()
            return
        self.stack.setCurrentIndex(SUMMARY)
        self.score.setText(f"{s.unaided} of {s.asked} right without help")
        lines = [f"{s.right} correct in total  ·  {s.helped} with help  ·  {s.repeated} retries"]
        if s.reasons:
            lines.append("To practise next — " + ", ".join(
                f"{REASONS[k]} ({n})" for k, n in s.reasons.most_common()))
            lines.extend(f"{f.who} · {f.base} → {f.word}   {f.english}" for f in s.misses)
        self.details.setText("\n\n".join(lines))
        stage = self.progress.next_stage
        self.recommendation.setText(f"Continue learning   ·   {stage}. {TITLES[stage-1]}")
        self.review.setVisible(bool(s.misses))
        self.review.setEnabled(True)
        self.review_note.setText("Only from completed grammar lessons. Known points and "
                                 "forms already scheduled are skipped." if s.misses else "")
        self._top()

    def _add_reviews(self):
        try:
            n = add_reviews(self.conn, self.session.misses)
        except sqlite3.OperationalError:
            self.review_note.setText("Couldn’t save. Try again after the import.")
            return
        self.review.setEnabled(False)
        self.review_note.setText(f"Added {n} forms to your usual lessons." if n else
                                 "No new forms eligible for your usual lessons.")

    def release(self):
        self._cancel_request()
        self.clock.stop()
        self.audio.cancel()

    def closeEvent(self, event):
        if self.stack.currentIndex() == DRILL:
            self.finish()
        else:
            self.release()
        super().closeEvent(event)
