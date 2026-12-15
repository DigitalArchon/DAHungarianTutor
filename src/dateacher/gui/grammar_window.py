# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grammar lessons (tray menu): the grammar course, done when the learner chooses.

A lesson is a few pages that teach a handful of points (what an ending is, the vowels
it matches, in / into / out of...), with questions on each point straight after its pages
(course.practice_plan) and the rest at the end. Questions use each point's own examples
first, then exercises the AI wrote. Finishing brings its points into the
pop-up lessons, which then review them; once the course is started, new grammar comes only from
lessons done (grammar/course.py). Any lesson can be read without its questions at any
time (Read it, a page from its list, or Skip the questions at a stop), on through the
lessons after it; reading counts for nothing.

Keys: Enter checks the answer, then goes on; Tab gives a hint; in the pages, Alt+Left
and Alt+Right (or the buttons) go back and on.
"""

from __future__ import annotations

import html
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config, db, lessons, selector
from ..grammar import course
from .accents import LetterBar
from .lesson_window import result_line

OVERVIEW, PAGE, PRACTICE, SUMMARY = range(4)
STATE_WORDS = {"new": "not met yet", "learning": "learning", "learned": "learned",
               "known": "Known"}
HOW_IT_WORKS = (
    "Read about a point, then try a couple of questions on it while it's fresh. "
    "Afterwards the grammar comes up in your usual lessons, among your words. New "
    "grammar starts only here. To finish a point, answer its questions right without help "
    "or mark it Known. Only Known stops reviews. Studied a lesson "
    "and want its questions in your usual lessons? Choose Mark lesson complete. A card tells "
    "you when it's time for the next one. To read a lesson without questions, choose Read it, "
    "or a page from its list.")


# A question missed, or answered with help, comes back at the end of the same round: at
# most this often (missed: once with the reminder, then once without).
RETURNS = 2


@dataclass
class Score:
    right: int = 0              # of `asked`, at the first asking
    asked: int = 0              # questions, each counted once
    hints: int = 0
    reminders: int = 0
    returned: int = 0           # questions that came back at the end


def page_html(page: course.Page) -> str:
    """A page as rich text: its paragraphs (lines starting "- " as a list), then its
    examples, the Hungarian first. Everything from the file is escaped."""
    parts = []
    for bullets, lines in course.blocks(page.text):
        if bullets:
            items = "".join(f"<li>{html.escape(ln)}</li>" for ln in lines)
            parts.append(f"<ul>{items}</ul>")
        else:
            parts.append(f"<p>{html.escape(lines[0])}</p>")
    if page.examples:
        rows = "".join(
            f"<tr><td style='padding:3px 14px 3px 0'><b>{html.escape(e.hu)}</b></td>"
            f"<td style='padding:3px 14px 3px 0'>{html.escape(e.en)}</td>"
            f"<td style='padding:3px 0'><i>{html.escape(e.note)}</i></td></tr>"
            for e in page.examples)
        parts.append(f"<table width='100%'>{rows}</table>")     # notes wrap, not run off
    return "".join(parts)


class GrammarWindow(QWidget):
    changed = Signal()                # a lesson done or a point marked: counts change

    def __init__(self, conn: sqlite3.Connection, settings: Callable[[], config.Config],
                 scheduler: Callable[[], object]):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: grammar lessons")
        self.resize(900, 640)
        self.conn = conn
        self.settings = settings
        self.scheduler = scheduler
        self.lessons = course.load()
        self.lesson: course.Lesson | None = None
        self.page_index = 0
        self.questions: list[tuple[int, int]] = []
        self.question = 0
        self.questions_only = False
        # Reading stops for questions: {page index: questions behind the learner past it}.
        self.stops: dict[int, int] = {}
        self.current: lessons.Lesson | None = None
        # The answer checked and not yet recorded: (text, result, who marked it).
        self.pending: tuple[str, str, str | None] | None = None
        self.score = Score()
        self.missed_only = False        # the lesson shown has been taken, and isn't done
        # A page opened from the overview's list, to read: no questions, nothing counted.
        self.reading_only = False

        self.list = QListWidget()
        self.list.setAccessibleName("Grammar lessons")
        # Titles wrap, never cut short: a title is only read in full.
        self.list.setWordWrap(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumWidth(240)
        self.list.currentRowChanged.connect(self._choose)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._overview_page())
        self.stack.addWidget(self._reading_page())
        self.stack.addWidget(self._practice_page())
        self.stack.addWidget(self._summary_page())
        self.stack.currentChanged.connect(self._page_changed)
        lay = QHBoxLayout(self)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.stack, 3)

    # -- the list -----------------------------------------------------------------------

    def _passed(self) -> set[str]:
        """The lessons done, with any that an answer since has finished."""
        try:
            course.update_done(self.conn, self.lessons)
        except sqlite3.OperationalError:
            pass                                # busy (an import): next time
        return course.passed(self.conn, self.lessons)

    def reopened(self) -> None:
        """Opened again from the menu: if it was left on a lesson that is done, the next
        one to take is shown. It stayed on the finished lesson ("Take it again"), the
        next one a click away in the list."""
        if (self.lesson is not None and self.stack.currentIndex() in (OVERVIEW, SUMMARY)
                and self.lesson.key in self._passed()):
            self.show_next()

    def show_next(self) -> None:
        """The next lesson to take, chosen in the list (the lesson card's button)."""
        if self.pending is not None or self.current is not None:
            return                              # in the middle of a question: stay
        nxt = course.next_lesson(self.conn, self.lessons)
        if nxt is not None:
            self.list.setCurrentRow(self.lessons.index(nxt))

    def refresh(self) -> None:
        if self.lesson is None:
            self._passed()
            nxt = course.next_lesson(self.conn, self.lessons)
            self.list.blockSignals(True)
            for lesson in self.lessons:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, lesson.key)
                self.list.addItem(item)
            self.list.setCurrentRow(self.lessons.index(nxt) if nxt else 0)
            self.list.blockSignals(False)
        self._choose(self.list.currentRow())

    def _update_labels(self, done: set[str]) -> course.Lesson | None:
        """Update the sidebar in place so the current page and selection stay put."""
        nxt = next((lesson for lesson in self.lessons if lesson.key not in done), None)
        for row, lesson in enumerate(self.lessons):
            state = "  (done)" if lesson.key in done else "  (next)" if lesson == nxt else ""
            self.list.item(row).setText(f"{lesson.number}. {lesson.title}{state}")
        return nxt

    def _choose(self, row: int) -> None:
        if not 0 <= row < len(self.lessons):
            return
        if self.pending is not None and not self._save():
            self.list.blockSignals(True)
            self.list.setCurrentRow(self.lessons.index(self.lesson))
            self.list.blockSignals(False)
            return
        # Another lesson: the question that was open is gone, answered or not.
        self.current, self.pending = None, None
        lessons.question_open(self, None)
        self.lesson = self.lessons[row]
        self._show_overview()

    # -- overview -----------------------------------------------------------------------

    def _overview_page(self) -> QWidget:
        page = QWidget()
        self.title = QLabel(objectName="courseTitle")
        self.title.setWordWrap(True)
        self.how = QLabel(HOW_IT_WORKS, objectName="dim")
        self.how.setWordWrap(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.points = QListWidget()
        self.points.setAccessibleName("The grammar points in this lesson")
        self.points.setWordWrap(True)
        self.points.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.points.currentRowChanged.connect(self._point_chosen)
        # The point chosen in the list above it; the lesson's own marks are by the status.
        self.known_button = QPushButton("Mark point Known")
        self.known_button.setToolTip("The point chosen above is Known: its questions don't "
                                     "come up in your lessons; you can still practise it here")
        self.known_button.clicked.connect(self._toggle_known)
        self.all_known_button = QPushButton("Mark lesson Known")
        self.all_known_button.setToolTip("You know this lesson's grammar already: every "
                                         "point is marked Known, and the lesson counts as "
                                         "done")
        self.all_known_button.clicked.connect(self._toggle_all_known)
        self.complete_button = QPushButton("Mark lesson complete")
        self.complete_button.clicked.connect(self._toggle_complete)
        self.start_button = QPushButton("Start the lesson")
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self._start)
        self.read_button = QPushButton("Read it")
        self.read_button.setToolTip("Read its pages one after another, with no questions, "
                                    "and on into the next lesson. Nothing is counted.")
        self.read_button.clicked.connect(lambda: self._read(0))
        self.practise_button = QPushButton("Just the questions")
        self.practise_button.setToolTip(
            "Skip the reading. A question you miss comes back at the end with a "
            "reminder, and then once more without: answered alone, it counts.")
        self.practise_button.clicked.connect(self._practise)
        buttons = QHBoxLayout()
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.read_button)
        buttons.addWidget(self.practise_button)
        buttons.addStretch(1)
        # The whole lesson's marks, under the line that says where it stands; the point's
        # under the list it marks. (All three in one row read as one choice.)
        marks = QHBoxLayout()
        marks.addWidget(self.complete_button)
        marks.addWidget(self.all_known_button)
        marks.addStretch(1)
        point = QHBoxLayout()
        point.addStretch(1)
        point.addWidget(self.known_button)
        lay = QVBoxLayout(page)
        lay.addWidget(self.title)
        lay.addWidget(self.how)
        lay.addWidget(self.status)
        lay.addLayout(marks)
        # Any page of any lesson, to read whenever it's wanted: a lesson's pages could
        # only be reached through its questions, even one marked Known.
        self.pages = QListWidget()
        self.pages.setAccessibleName("The pages of this lesson: open one to read it")
        self.pages.setWordWrap(True)
        self.pages.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.pages.itemClicked.connect(lambda item: self._read(self.pages.row(item)))
        self.pages.itemActivated.connect(lambda item: self._read(self.pages.row(item)))
        reading = QLabel("Its pages: choose one to read it, without questions",
                         objectName="heading")
        reading.setWordWrap(True)
        lay.addWidget(QLabel("What it teaches", objectName="heading"))
        lay.addWidget(self.points, 1)
        lay.addLayout(point)
        lay.addWidget(reading)
        lay.addWidget(self.pages, 1)
        lay.addLayout(buttons)
        return page

    def _how(self) -> tuple[str, float]:
        lr = self.settings().learning
        return lr.grammar_known, float(lr.known_vocab_stability_days)

    def _show_overview(self) -> None:
        lesson = self.lesson
        if lesson is None:
            return
        passed = self._passed()
        done = lesson.key in passed
        self.title.setText(f"Lesson {lesson.number}: {lesson.title}")
        self.how.setVisible(not course.started(self.conn))
        nxt = self._update_labels(passed)
        asked, covered = course.progress(self.conn, lesson)
        left = len(asked) - len(covered)
        by_hand = lesson.key in course.marked(self.conn)
        known = {key for key in lesson.points if course.is_known(self.conn, key)}
        every = len(known) == len(lesson.points)
        if by_hand and every:
            status = "Marked complete. All points are Known, so reviews have stopped."
        elif by_hand:
            points = "only points without a Known mark" if known else "its points"
            status = (f"Marked complete: {points} come up for review in your usual "
                      "lessons. Read it again, or practise its questions, whenever you like.")
        elif done:
            status = "Done. Read it again, or practise its questions, whenever you like."
        elif nxt is not None and nxt.key == lesson.key:
            status = "This is your next lesson."
        else:
            status = (f"Lesson {nxt.number} comes first, but you can start here."
                      if nxt is not None else "")
        self.missed_only = (not done and left > 0 and
                            (bool(covered) or course.first_attempt(self.conn, lesson) is not None))
        if self.missed_only:
            status += " " + lessons.questions_left(left, len(asked))
        self.status.setText(status.strip())
        self.practise_button.setText("Remaining questions" if self.missed_only
                                     else "Just the questions")
        how, days = self._how()
        titles = dict(self.conn.execute("SELECT key, title FROM grammar_points"))
        self.points.clear()
        # Recalled without help: one query for the lesson's points, not one for each.
        recalled = selector.recalled_points(self.conn) if how == "both" else set()
        for key in lesson.points:
            state = course.point_state(self.conn, key, how, days, recalled=recalled)
            item = QListWidgetItem(f"{titles.get(key, key)}  ({STATE_WORDS[state]})")
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.points.addItem(item)
        self.points.setCurrentRow(0)
        self.pages.clear()
        self.pages.addItems([f"{n}. {page.title}" for n, page in enumerate(lesson.pages, 1)])
        self.all_known_button.setText("Undo lesson Known" if every else "Mark lesson Known")
        # Done by its answers or Known marks: nothing to mark or undo.
        self.complete_button.setVisible(by_hand or not done)
        self.complete_button.setText("Undo lesson complete" if by_hand
                                     else "Mark lesson complete")
        if by_hand:
            self.complete_button.setToolTip(
                "Remove the completion mark. Reviews started by this mark stop if you "
                "haven't answered a question on that point yet.")
        else:
            self.complete_button.setToolTip(
                "Count this lesson as done and start reviews for points you haven't "
                "marked Known.")
        self.start_button.setText("Take it again" if done else "Start the lesson")
        self.practise_button.setEnabled(bool(asked))
        self.stack.setCurrentIndex(OVERVIEW)

    def _point_chosen(self, row: int) -> None:
        item = self.points.item(row)
        if item is None:
            self.known_button.setEnabled(False)
            return
        known = course.is_known(self.conn, item.data(Qt.ItemDataRole.UserRole))
        self.known_button.setEnabled(True)
        self.known_button.setText("Undo point Known" if known else "Mark point Known")

    def _toggle_known(self) -> None:
        item = self.points.currentItem()
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        known = course.is_known(self.conn, key)
        try:
            course.set_known(self.conn, key, not known)
        except sqlite3.OperationalError:
            self.status.setText("Not saved: the word list is busy (an import?). Try again "
                                "in a moment.")
            return
        row = self.points.currentRow()
        self._show_overview()
        self.points.setCurrentRow(row)
        self.changed.emit()

    def _toggle_all_known(self) -> None:
        """Every point of the lesson Known (the lesson then counts as done), or none."""
        lesson = self.lesson
        if lesson is None:
            return
        known = not all(course.is_known(self.conn, key) for key in lesson.points)
        try:
            with db.transaction(self.conn):
                for key in lesson.points:
                    course.set_known(self.conn, key, known)
        except sqlite3.OperationalError:
            self.status.setText("Not saved: the word list is busy (an import?). Try again "
                                "in a moment.")
            return
        self.refresh()
        self.changed.emit()

    def _toggle_complete(self) -> None:
        """Mark complete (the lesson done, its points' reviews started), or undo it."""
        lesson = self.lesson
        if lesson is None:
            return
        try:
            with db.transaction(self.conn):
                if lesson.key in course.marked(self.conn):
                    course.unmark_complete(self.conn, lesson)
                else:
                    course.mark_complete(self.conn, lesson, db.now())
        except sqlite3.OperationalError:
            self.status.setText("Not saved: the word list is busy (an import?). Try again "
                                "in a moment.")
            return
        self.refresh()
        self.changed.emit()

    # -- reading ------------------------------------------------------------------------

    def _reading_page(self) -> QWidget:
        page = QWidget()
        self.where = QLabel(objectName="dim")
        self.page_title = QLabel(objectName="heading")
        self.page_title.setWordWrap(True)
        self.text = QLabel()
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reading = QScrollArea()
        self.reading.setWidgetResizable(True)
        self.reading.setWidget(self.text)
        self.back_button = QPushButton("Back")
        self.back_button.setShortcut("Alt+Left")
        self.back_button.clicked.connect(lambda: self._turn(-1))
        self.on_button = QPushButton("Next page")
        self.on_button.setShortcut("Alt+Right")
        self.on_button.setDefault(True)
        self.on_button.clicked.connect(lambda: self._turn(1))
        # At a question stop: on to the next page without them, reading only from there.
        self.read_on_button = QPushButton("Skip the questions")
        self.read_on_button.setToolTip("Skip the questions and keep reading. Answer them "
                                       "later from the lesson's first page.")
        self.read_on_button.clicked.connect(self._read_on)
        leave = QPushButton("Lessons")
        leave.clicked.connect(self._show_overview)
        buttons = QHBoxLayout()
        buttons.addWidget(leave)
        buttons.addStretch(1)
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.read_on_button)
        buttons.addWidget(self.on_button)
        lay = QVBoxLayout(page)
        lay.addWidget(self.where)
        lay.addWidget(self.page_title)
        lay.addWidget(self.reading, 1)
        lay.addLayout(buttons)
        return page

    def _start(self) -> None:
        if self.lesson is None:
            return
        self.page_index = 0
        self._prepare_questions(questions_only=False)
        # A point's first questions come while it's fresh, straight after its pages.
        self.questions, self.stops = course.practice_plan(self.conn, self.lesson)
        self._show_page()

    def _read(self, row: int) -> None:
        """A page chosen in the overview's list, to read: any page of any lesson (done,
        marked Known or not begun), with no questions on the way and nothing counted."""
        if self.lesson is None or not 0 <= row < len(self.lesson.pages):
            return
        self._prepare_questions(questions_only=False)
        self.questions = []
        self.reading_only = True
        self.page_index = row
        self._show_page()

    def _read_on(self) -> None:
        """Past a question stop without its questions: the rest of the lesson is read
        only. What was answered already stays counted."""
        self.questions, self.stops = [], {}
        self.reading_only = True
        self._turn(1)

    def _next_in_course(self) -> course.Lesson | None:
        row = self.lessons.index(self.lesson) + 1
        return self.lessons[row] if row < len(self.lessons) else None

    def _read_next_lesson(self) -> None:
        """Reading on from a lesson's last page into the next lesson's first."""
        nxt = self._next_in_course()
        if nxt is None:
            self._show_overview()
            return
        self.list.blockSignals(True)            # choosing it would open its first page
        self.list.setCurrentRow(self.lessons.index(nxt))
        self.list.blockSignals(False)
        self.lesson = nxt
        self._read(0)

    def _show_page(self) -> None:
        lesson = self.lesson
        page = lesson.pages[self.page_index]
        last = self.page_index == len(lesson.pages) - 1
        self.where.setText(f"Lesson {lesson.number} · page {self.page_index + 1} of "
                           f"{len(lesson.pages)}"
                           + (" · reading only, no questions" if self.reading_only else ""))
        self.page_title.setText(page.title)
        self.text.setText(page_html(page))
        self.reading.verticalScrollBar().setValue(0)
        self.back_button.setEnabled(self.page_index > 0)
        final_questions = last and self.question < len(self.questions)
        self.read_on_button.setVisible(not self.reading_only and
                                       (self._stopping() or final_questions))
        if self.reading_only:
            if not last:
                self.on_button.setText("Next page")
            else:
                self.on_button.setText("Next lesson" if self._next_in_course()
                                       else "Back to the lesson")
        elif self._stopping():
            self.on_button.setText("Try a few questions")
        elif last:
            self.on_button.setText("Finish with questions" if final_questions else "Done")
        else:
            self.on_button.setText("Next page")
        self.stack.setCurrentIndex(PAGE)
        self.on_button.setFocus()

    def _turn(self, step: int) -> None:
        lesson = self.lesson
        index = self.page_index + step
        if index < 0:
            return
        if step > 0 and self._stopping():
            self._ask()
            return
        if index >= len(lesson.pages):
            if self.reading_only:
                self._read_next_lesson()
            elif self.question < len(self.questions):
                self._ask()
            else:
                self._summary()
            return
        self.page_index = index
        self._show_page()

    # -- practice -----------------------------------------------------------------------

    def _practice_page(self) -> QWidget:
        page = QWidget()
        self.progress = QLabel(objectName="dim")
        self.prompt = QLabel(objectName="lessonPrompt")
        self.prompt.setWordWrap(True)
        self.instruction = QLabel(objectName="lessonInstruction")
        self.instruction.setWordWrap(True)
        self.rule = QLabel()
        self.rule.setTextFormat(Qt.TextFormat.PlainText)
        self.rule.setWordWrap(True)
        self.rule.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.rule_area = QScrollArea()
        self.rule_area.setWidgetResizable(True)
        self.rule_area.setWidget(self.rule)
        self.rule_area.setMinimumHeight(90)
        self.answer = QLineEdit()
        self.answer.setPlaceholderText("Type your answer…")
        # Hungarian letters an English keyboard doesn't have, as in the pop-up lessons:
        # click one, or Alt and the vowel.
        self.letters = LetterBar(self.answer)
        self.answer.textEdited.connect(self._typing_started)
        self.answer.returnPressed.connect(self._enter)
        self.answer.installEventFilter(self)
        self.result = QLabel(objectName="lessonResult")
        self.result.setTextFormat(Qt.TextFormat.RichText)
        self.result.setWordWrap(True)
        self.explain = QLabel()
        self.explain.setWordWrap(True)
        self.hint_button = QPushButton("Hint (Tab)")
        self.hint_button.clicked.connect(self._hint)
        self.check_button = QPushButton("Check")
        self.check_button.clicked.connect(self._enter)
        self.right_button = QPushButton("I was right")
        self.right_button.setToolTip("Your wording wasn't one the app knows: count it right")
        self.right_button.clicked.connect(self._was_right)
        leave = QPushButton("Lessons")
        leave.clicked.connect(self._leave_practice)
        buttons = QHBoxLayout()
        buttons.addWidget(leave)
        buttons.addStretch(1)
        buttons.addWidget(self.hint_button)
        buttons.addWidget(self.right_button)
        buttons.addWidget(self.check_button)
        lay = QVBoxLayout(page)
        lay.addWidget(self.progress)
        lay.addWidget(self.prompt)
        lay.addWidget(self.instruction)
        lay.addWidget(self.rule_area, 4)
        lay.addWidget(self.answer)
        lay.addWidget(self.letters)
        lay.addWidget(self.result)
        lay.addWidget(self.explain)
        lay.addStretch(1)
        lay.addLayout(buttons)
        return page

    def eventFilter(self, obj, event) -> bool:
        if (obj is self.answer and event.type() == QEvent.Type.KeyPress
                and event.key() == Qt.Key.Key_Tab):
            self._hint()
            return True
        return super().eventFilter(obj, event)

    def _prepare_questions(self, *, questions_only: bool) -> None:
        self.questions_only = questions_only
        self.reading_only = False
        self.question = 0
        self.score = Score()
        # This round: its questions before any came back (set when the first is asked),
        # the questions asked so far, and how often each has come back.
        self.round = 0
        self.asked: set[tuple[int, int]] = set()
        self.returns: dict[tuple[int, int], int] = {}
        self.current, self.pending = None, None
        lessons.question_open(self, None)
        self.stops = {}

    def _stopping(self) -> bool:
        """This page's questions aren't answered yet (going back to it doesn't repeat them)."""
        return self.question < self.stops.get(self.page_index, 0)

    def _practise(self) -> None:
        if self.lesson is None:
            return
        self._prepare_questions(questions_only=True)
        self.questions = (course.missed(self.conn, self.lesson) if self.missed_only
                          else course.practice(self.conn, self.lesson))
        if not self.questions:
            self._show_overview()
            return
        self._ask()

    def _ask(self) -> None:
        item, exercise = self.questions[self.question]
        try:
            lesson = lessons.build(self.conn, item, exercise_id=exercise)
        except (LookupError, TypeError, sqlite3.OperationalError):
            self._next_question()               # gone meanwhile: the next one
            return
        if not self.questions_only and lesson.new_point and "\n" in lesson.instruction:
            # Only the guided route has already shown the point's pages.
            lesson.instruction = lesson.instruction.split("\n", 1)[1]
        # No page beside a question here. On the guided route the pages have been read.
        # Just the questions is the lesson as a test: whoever knows its grammar answers
        # without them, and it counts; whoever doesn't starts the lesson. A page beside
        # the question would be an open book, and an answer with help doesn't count.
        # Only the endings after a miss are shown (that is help, and is counted as such).
        lesson.rule_rest = ""
        rule = lesson.reminder
        self.rule.setText(rule)
        self.rule_area.verticalScrollBar().setValue(0)
        self.rule_area.setVisible(bool(rule))
        lesson.shown_at = db.now()
        self.current, self.pending = lesson, None
        lessons.question_open(self, lesson)     # the dictionary stays while it's open
        if not self.round:
            self.round = len(self.questions)        # before any has come back
        if self.question < self.round:
            where = f"question {self.question + 1} of {self.round}"
        else:
            # One that came back: counted apart, so the lesson's own count stays put
            # ("question 3 of 16" in a lesson of 15 read as a miscount).
            where = (f"trying again: question {self.question - self.round + 1} of "
                     f"{len(self.questions) - self.round}")
        self.progress.setText(f"Lesson {self.lesson.number} · {where}")
        self.prompt.setText(lesson.prompt)
        self.instruction.setText(lesson.instruction)
        self.answer.clear()
        self.answer.setReadOnly(False)
        self.letters.setVisible(not lesson.english_answer)
        self.result.clear()
        self.explain.clear()
        self.result.hide()
        self.explain.hide()
        self.right_button.hide()
        self.hint_button.setEnabled(True)
        self.check_button.setText("Check")
        self.stack.setCurrentIndex(PRACTICE)
        self.answer.setFocus()

    def _page_changed(self, index: int) -> None:
        """Whatever leads away from the questions: no question is on the screen now."""
        if index != PRACTICE:
            lessons.question_open(self, None)

    def hideEvent(self, event) -> None:
        lessons.question_open(self, None)       # nothing is asked while it's closed
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if (self.stack.currentIndex() == PRACTICE and self.current is not None
                and self.pending is None):
            lessons.question_open(self, self.current)       # back at an open question

    def _typing_started(self) -> None:
        # Reading the rule before typing shouldn't lower the review rating.
        if self.current is not None and self.current.started_at is None:
            self.current.started_at = db.now()

    def _hint(self) -> None:
        lesson = self.current
        if lesson is None or self.pending is not None:
            return
        self.instruction.setText(f"{lesson.instruction} — hint: {lesson.hint()}")

    def _enter(self) -> None:
        if self.current is None:
            return
        if self.pending is not None:
            self._next_question()
            return
        text = self.answer.text().strip()
        if not text:
            return
        self.current.submitted_at = db.now()
        g = lessons.grade_answer(self.current, text)
        if self.current.base_form:
            self.prompt.setText(self.current.filled_prompt(g))
        self.instruction.setText(self.current.instruction)
        self.pending = (text, g.result, None)
        words, grade, said = result_line(g, self.current.mode)
        self.result.setText(words)
        self.result.setAccessibleName(said)
        self.result.setProperty("grade", grade)
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        explanation = self.current.explanation
        if g.result == "wrong":
            # The right answer is on the result line: what the ending typed says, here.
            note = lessons.ending_note(self.current, text, self.conn)
            explanation = "\n".join(x for x in (note, explanation) if x)
        self.explain.setText(explanation)
        self.explain.setVisible(bool(explanation))
        lessons.question_open(self, None)       # answered and explained
        # A translation in other words than the app's: the learner may say it was right.
        self.right_button.setVisible(g.result == "wrong" and self.current.translation)
        self.answer.setReadOnly(True)
        self.hint_button.setEnabled(False)
        self.check_button.setText("Next")
        self.check_button.setFocus()

    def _was_right(self) -> None:
        if self.pending is not None:
            self.pending = (self.pending[0], "correct", "self")
            self.result.setText("Counted as right.")
            self.result.setProperty("grade", "correct")
            self.result.style().unpolish(self.result)
            self.result.style().polish(self.result)
            self.right_button.hide()

    def _save(self) -> bool:
        """The answer into the reviews: the points come up in the usual lessons."""
        if self.current is None or self.pending is None:
            return True
        text, result, model = self.pending
        try:
            lessons.record(self.conn, self.current, text, self.scheduler(),
                           result=result if model else None, grader_model=model)
        except sqlite3.OperationalError:
            self.explain.setText("Not saved: the word list is busy (an import?). Press "
                                 "Next again in a moment.")
            self.explain.show()
            return False
        question = self.questions[self.question]
        if question not in self.asked:
            self.asked.add(question)
            self.score.asked += 1
            self.score.right += result in course.RIGHT
        self.score.hints += bool(self.current.hints)
        self.score.reminders += bool(self.current.reminder)
        # Not answered right alone: it comes back at the end of this round. A miss
        # returns with its reminder (which is help), and then once more without, so
        # the lesson can be finished at one sitting. It used to end "You answered 3
        # of 3 right. You have 3 of 15 questions left", for another round to be asked.
        if ((result not in course.RIGHT or self.current.assisted)
                and self.returns.get(question, 0) < RETURNS):
            if question not in self.returns:
                self.score.returned += 1
            self.returns[question] = self.returns.get(question, 0) + 1
            self.questions.append(question)
        return True

    def _next_question(self) -> None:
        if not self._save():
            return
        self.current, self.pending = None, None
        lessons.question_open(self, None)
        self.question += 1
        if (self.stops.get(self.page_index) == self.question
                and self.page_index + 1 < len(self.lesson.pages)):
            self.page_index += 1                 # back to reading
            self._show_page()
        elif self.question >= len(self.questions):
            self._summary()
        else:
            self._ask()

    def _leave_practice(self) -> None:
        """Back to the lessons; an answer already checked is kept."""
        if not self._save():
            return
        self.current, self.pending = None, None
        lessons.question_open(self, None)
        self.refresh()

    # -- summary ------------------------------------------------------------------------

    def _summary_page(self) -> QWidget:
        page = QWidget()
        self.summary_title = QLabel(objectName="courseTitle")
        self.summary_text = QLabel()
        self.summary_text.setWordWrap(True)
        self.next_button = QPushButton()
        self.next_button.clicked.connect(self._go_next)
        self.retry_button = QPushButton("Save completion again")
        self.retry_button.clicked.connect(self._summary)
        self.missed_button = QPushButton("Remaining questions")
        self.missed_button.clicked.connect(self._retry_missed)
        back = QPushButton("Lessons")
        back.clicked.connect(self.refresh)
        buttons = QHBoxLayout()
        buttons.addWidget(back)
        buttons.addStretch(1)
        buttons.addWidget(self.missed_button)
        buttons.addWidget(self.next_button)
        buttons.addWidget(self.retry_button)
        lay = QVBoxLayout(page)
        lay.addWidget(self.summary_title)
        lay.addWidget(self.summary_text)
        lay.addStretch(1)
        lay.addLayout(buttons)
        return page

    def _summary(self) -> None:
        lesson = self.lesson
        if self.questions_only and not self.score.asked:
            self._show_overview()
            return
        try:
            course.update_done(self.conn, self.lessons)
            questions, covered = course.progress(self.conn, lesson)
            left = len(questions) - len(covered)
        except sqlite3.OperationalError:
            self.summary_title.setText(f"Lesson {lesson.number} completion not saved")
            self.summary_text.setText("The word list is busy. Try saving again in a moment.")
            self.next_button.hide()
            self.missed_button.hide()
            self.retry_button.show()
            self.stack.setCurrentIndex(SUMMARY)
            return
        self.retry_button.hide()
        passed = course.passed(self.conn, self.lessons)
        done = lesson.key in passed
        nxt = self._update_labels(passed)
        score = self.score
        lines = []
        if score.asked and score.returned:
            how = "missed or had help with" if score.right < score.asked else "had help with"
            which = f"The one you {how}" if score.returned == 1 else (
                f"The {score.returned} you {how}")
            lines.append(f"You answered {score.right} of {score.asked} right the first "
                         f"time. {which} came back at the end.")
        elif score.asked:
            lines.append(f"You answered {score.right} of {score.asked} right.")
        if score.hints:
            unit = "question" if score.hints == 1 else "questions"
            lines.append(f"You asked for a hint on {score.hints} {unit}.")
        if score.reminders:
            unit = "question" if score.reminders == 1 else "questions"
            lines.append(f"A reminder appeared automatically on {score.reminders} {unit}.")
        self.missed_button.setVisible(not done and bool(left))
        if not done:
            if left:
                lines.append(lessons.questions_left(left, len(questions))
                             + " Answers with a hint or reminder count as practice. Choose "
                             "Remaining questions to try again now. Answers you give on your "
                             "own in your usual lessons count too.")
            if self.questions_only:
                lines.append("If any of this is new to you, start the lesson. Its pages "
                             "explain each point before the questions. If you already "
                             "know a point, you can mark it Known on the lesson's first "
                             "page. If you've studied the lesson, Mark lesson complete there "
                             "starts its reviews in your usual lessons.")
            else:
                # The pages have just been read: no "start the lesson" here.
                lines.append("To read a page again, go back to Lessons and start the "
                             "lesson: only the questions left are counted.")
            self.summary_title.setText(f"Lesson {lesson.number}: not done yet")
            self.summary_text.setText("\n\n".join(lines))
            self.next_button.hide()
            self.stack.setCurrentIndex(SUMMARY)
            self.changed.emit()
            return
        lines.append("Your usual lessons review the points you haven't marked Known. "
                     "Press K on a point you know well to stop reviewing it.")
        if nxt is not None:
            lines.append(f"Next is lesson {nxt.number}, {nxt.title}. You can take it now "
                         "or wait for the reminder in your usual lessons.")
        self.summary_title.setText(f"Lesson {lesson.number} done")
        self.summary_text.setText("\n\n".join(lines))
        self.next_button.setVisible(nxt is not None)
        if nxt is not None:
            self.next_button.setText(f"Lesson {nxt.number}: {nxt.title}")
        self.stack.setCurrentIndex(SUMMARY)
        self.changed.emit()

    def _retry_missed(self) -> None:
        """The lesson's questions not yet answered right, asked again."""
        if self.lesson is None:
            return
        self._prepare_questions(questions_only=True)
        self.questions = course.missed(self.conn, self.lesson)
        if not self.questions:
            self._summary()
            return
        self._ask()

    def _go_next(self) -> None:
        nxt = course.next_lesson(self.conn, self.lessons)
        if nxt is None:
            return
        self.refresh()
        self.list.setCurrentRow(self.lessons.index(nxt))
