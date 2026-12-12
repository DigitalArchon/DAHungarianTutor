# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The review list window: approve, edit or delete what was flagged; export a
list for a Hungarian speaker and import their marks.

File reads and writes run on a worker thread: the file may be on a network
share, and one that hasn't answered in FILE_LIMIT seconds is treated as gone.
"""

from __future__ import annotations

import html
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import paths
from ..grammar import review
from ..grammar.generator import fill_blank
from . import theme
from .accents import LetterBar

FILE_LIMIT = 10.0
REASONS = {"user": "you flagged it", "validator": "the checker disagreed",
           "morph": "the dictionary disagreed"}
THROWN = "thrown away"                   # by the checker: the detail and the line above say
# What each button does: to a word, it decides whether the word comes back to lessons
# (a flagged word is held back meanwhile); to an exercise, only to that one exercise.
ACTIONS = {
    "word": {
        "approve": "The word is right as it is: it comes back to your lessons.",
        "edit": "Correct its English and meanings (kept when you import again); it comes "
                "back to your lessons.",
        "delete": "Take the word out of your lessons (after asking). Words › Bring back "
                  "returns it.",
    },
    "exercise": {
        "approve": "The exercise is right: it can be asked.",
        "edit": "Correct this exercise; then it can be asked.",
        "delete": "Throw this exercise away. The grammar point gets new ones.",
    },
}


# What the learner sees of each kind of exercise, so each field says what it edits.
FIELDS = {
    "translation": (("prompt_en", "English (what the learner sees)"),
                    ("full_sentence_hu", "Hungarian")),
    "transformation": (("prompt_hu", "Sentence to change"), ("prompt_en", "Instruction"),
                       ("full_sentence_hu", "Changed sentence")),
    "cloze": (("prompt_hu", "Gap-fill (with ___)"), ("full_sentence_hu", "Full sentence"),
              ("prompt_en", "English")),
}
FIELDS["register_switch"] = FIELDS["tense_switch"] = FIELDS["transformation"]


class EditDialog(QDialog):
    def __init__(self, entry: review.Entry, parent=None,
                 check: Callable[[dict], list[str]] | None = None):
        super().__init__(parent)
        self.setWindowTitle("DAHungarianTutor: edit")
        self.setMinimumWidth(560)
        self.entry = entry
        self.check = check
        form = QFormLayout(self)
        self.fields: dict[str, QWidget] = {}
        if entry.exercise_id is not None:
            cloze = entry.exercise_type in ("cloze_suffix", "cloze_verb")
            values = {"prompt_hu": "" if entry.exercise_type == "translation" else entry.prompt,
                      "prompt_en": entry.english, "full_sentence_hu": entry.sentence}
            for key, label in FIELDS.get(entry.exercise_type, FIELDS["cloze"]) + (
                    ("explanation", "Explanation"),):
                self.fields[key] = QLineEdit(values.get(key, entry.explanation))
                form.addRow(label, self.fields[key])
            self.fields["full_sentence_hu"].setToolTip(
                "The whole sentence, as its audio says it."
                + (" Left as it is, it's made again from the gap-fill and the first answer."
                   if cloze else " It must be one of the accepted answers."))
        else:
            self.fields["en"] = QLineEdit(entry.english)
            form.addRow("English", self.fields["en"])
        self.answers = QPlainTextEdit("\n".join(entry.answers))
        self.answers.setToolTip("One per line")
        form.addRow("Accepted answers" if entry.exercise_id else "All meanings", self.answers)
        # An exercise's sentences and answers are Hungarian: the letters type into
        # whichever of them was last in use. A word's fields are English.
        self.letters = None
        if entry.exercise_id is not None:
            hungarian = [self.fields[k] for k in ("prompt_hu", "full_sentence_hu")
                         if k in self.fields]
            self.letters = LetterBar(*hungarian, self.answers)
            form.addRow("", self.letters)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet(f"color: {theme.colour('warning')}")
        self.problem.hide()
        form.addRow(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self) -> None:
        # Saved only if a lesson can still use it: the dialog stays open, saying why.
        try:
            problems = self.check(self.values()) if self.check else []
        except sqlite3.OperationalError:
            problems = ["the database is busy; try again in a moment"]
        if problems:
            self.problem.setText("Can't save this: " + "; ".join(problems) + ".")
            self.problem.show()
            return
        super().accept()

    def values(self) -> dict:
        answers = [a.strip() for a in self.answers.toPlainText().splitlines() if a.strip()]
        out = {k: w.text().strip() for k, w in self.fields.items()}
        if self.entry.exercise_id is not None:
            out["accepted_answers"] = answers
            for key in ("prompt_hu", "full_sentence_hu"):
                if not out.get(key):
                    out.pop(key, None)
            cloze = self.entry.exercise_type in ("cloze_suffix", "cloze_verb")
            changed = (out.get("prompt_hu") != self.entry.prompt
                       or answers[:1] != self.entry.answers[:1])
            if (cloze and changed and answers and "prompt_hu" in out
                    and out.get("full_sentence_hu") == self.entry.sentence):
                out["full_sentence_hu"] = fill_blank(out["prompt_hu"], answers[0])
        else:
            out["meanings"] = answers
        return out


class ReviewWindow(QWidget):
    changed = Signal()
    _file_done = Signal(int, object)

    def __init__(self, conn: sqlite3.Connection):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: flagged items")
        self.resize(1000, 600)
        self.conn = conn
        self.entries: list[review.Entry] = []
        self.showing_thrown = False
        self.file_serial = 0
        self._file_done.connect(self._file_finished)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Why", "Point / word", "Prompt", "Answers"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        # Whole words in every column, never cut short: the prompt takes what's left.
        head = self.table.horizontalHeader()
        for col in (0, 1, 3):
            head.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(lambda *_: self._show_detail())
        self.detail = QLabel(objectName="detailMeaning")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.approve_button = QPushButton("Approve", objectName="primary")
        self.approve_button.clicked.connect(lambda: self._act(review.approve))
        self.edit_button = QPushButton("Edit…")
        self.edit_button.clicked.connect(self._edit)
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete)
        export_md = QPushButton("Export to read…")
        export_md.clicked.connect(lambda: self._export(markdown=True))
        export_csv = QPushButton("Export to mark (CSV)…")
        export_csv.clicked.connect(lambda: self._export(markdown=False))
        import_csv = QPushButton("Import marks…")
        import_csv.clicked.connect(self._import)
        self.status = QLabel(objectName="dim")
        self.status.setWordWrap(True)
        # What the checker threw away before the learner saw it: told, and shown on request.
        self.thrown = QLabel(objectName="dim")
        self.thrown.setWordWrap(True)
        self.show_thrown = QCheckBox("Show them")
        self.show_thrown.toggled.connect(lambda _on: self.refresh())

        thrown_row = QHBoxLayout()
        thrown_row.addWidget(self.thrown, 1)
        thrown_row.addWidget(self.show_thrown)
        actions = QHBoxLayout()
        for b in (self.approve_button, self.edit_button, self.delete_button):
            actions.addWidget(b)
        actions.addStretch(1)
        for b in (export_md, export_csv, import_csv):
            actions.addWidget(b)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay = QVBoxLayout(self)
        lay.addLayout(thrown_row)
        lay.addWidget(split, 1)
        lay.addLayout(actions)
        lay.addWidget(self.status)

    def refresh(self) -> None:
        thrown = review.count_thrown_away(self.conn)
        self.thrown.setText(
            f"The checker found {thrown} exercise{'s' if thrown != 1 else ''} wrong and threw "
            f"{'them' if thrown != 1 else 'it'} away before you saw "
            f"{'them' if thrown != 1 else 'it'}; new ones are written in "
            f"{'their' if thrown != 1 else 'its'} place. Nothing here needs you."
            if thrown else "Exercises the checker finds wrong are thrown away before you "
            "see them, and new ones are written: none so far.")
        self.show_thrown.setVisible(bool(thrown))
        if not thrown and self.show_thrown.isChecked():
            self.show_thrown.setChecked(False)          # refreshes again
            return
        self.showing_thrown = self.show_thrown.isChecked()
        self.entries = (review.thrown_away(self.conn) if self.showing_thrown
                        else review.open_entries(self.conn))
        self.table.setRowCount(len(self.entries))
        for row, e in enumerate(self.entries):
            why = THROWN if self.showing_thrown else REASONS.get(e.reason, e.reason)
            for col, text in enumerate((why, e.what, e.prompt, " | ".join(e.answers))):
                self.table.setItem(row, col, QTableWidgetItem(text))
        if self.entries:
            self.table.selectRow(0)
        self._show_detail()
        stats = review.model_stats(self.conn)
        # The model's own name, not its config id ("anthropic:claude-opus-5-5").
        rates = "; ".join(f"{m.partition(':')[2] or m} {f or 0} of {n}" for m, n, f in stats)
        if self.showing_thrown:
            self.status.setText(f"{len(self.entries)} thrown away by the checker: shown "
                                "here so you know; they were never asked.")
            return
        self.status.setText(f"{len(self.entries)} to check"
                            + (f" · flagged among the exercises each model wrote: {rates}"
                               if rates else ""))

    def _current(self) -> review.Entry | None:
        row = self.table.currentRow()
        return self.entries[row] if 0 <= row < len(self.entries) else None

    def _show_detail(self) -> None:
        e = self._current()
        thrown = self.showing_thrown
        for b in (self.approve_button, self.edit_button, self.delete_button):
            b.setEnabled(e is not None and not thrown)
        if e is None:
            self.detail.setText("<p style='color:gray'>Nothing to review.</p>")
            return
        x = html.escape
        if thrown:
            parts = [f"<p><b>{x(e.what)}</b> — the checker threw it away</p>",
                     f"<p>{x(e.prompt)}</p>"]
            if e.english and e.english != e.prompt:
                parts.append(f"<p><i>{x(e.english)}</i></p>")
            parts.append(f"<p>Answers it had: {x(' | '.join(e.answers))}</p>")
            parts.append(f"<p style='color:#e0af68'>What the checker found: "
                         f"{x(e.note or 'no reason given')}</p>")
            parts.append("<p style='color:gray'>It was never asked: you weren't shown it, so "
                         "there's nothing to unlearn. A new exercise was written for this "
                         "point in its place.</p>")
            self.detail.setText("".join(parts))
            return
        does = ACTIONS["word" if e.vocab_id is not None else "exercise"]
        for b, key in ((self.approve_button, "approve"), (self.edit_button, "edit"),
                       (self.delete_button, "delete")):
            b.setToolTip(does[key])
        parts = [f"<p><b>{x(e.what)}</b> — {x(REASONS.get(e.reason, e.reason))}</p>",
                 f"<p>{x(e.prompt)}</p>"]
        if e.english and e.english != e.prompt:
            parts.append(f"<p><i>{x(e.english)}</i></p>")
        parts.append(f"<p>Answers: {x(' | '.join(e.answers))}</p>")
        if e.explanation:
            parts.append(f"<p>Explanation: {x(e.explanation)}</p>")
        if e.note:
            parts.append(f"<p style='color:#e0af68'>Note: {x(e.note)}</p>")
        if e.generator:
            parts.append(f"<p style='color:gray'>Written by {x(e.generator)}"
                         + (f", checked by {x(e.validator)}" if e.validator else "") + "</p>")
        held = ("Until you decide, the word isn't asked in your lessons.<br>"
                if e.vocab_id is not None else "")
        parts.append("<p style='color:gray'>" + held + "<br>".join(
            f"<b>{name}</b>: {x(does[key])}" for name, key in (
                ("Approve", "approve"), ("Edit", "edit"), ("Delete", "delete"))) + "</p>")
        self.detail.setText("".join(parts))

    def _act(self, action) -> None:
        e = self._current()
        if e is None:
            return
        try:
            action(self.conn, e)
        except sqlite3.OperationalError:
            self.status.setText("The database is busy; try again in a moment.")
            return
        except ValueError as exc:                    # an edit a lesson couldn't use
            self.status.setText(f"Not saved: {exc}.")
            return
        self.refresh()
        self.changed.emit()

    def _delete(self) -> None:
        e = self._current()
        if e is None:
            return
        if e.vocab_id is not None and not self._confirm_delete(e):
            return
        self._act(review.delete)

    def _confirm_delete(self, e: review.Entry) -> bool:
        """Deleting a word takes it out of every lesson: asked first, Cancel the default."""
        box, out = self._delete_question(e)
        box.exec()
        return box.clickedButton() is out

    def _delete_question(self, e: review.Entry) -> tuple[QMessageBox, QPushButton]:
        box = QMessageBox(QMessageBox.Icon.Question, "Take the word out of your lessons?",
                          f"“{e.what}” won't be asked again, in either direction. Your "
                          "progress with it is kept, and Words › Bring back returns it.",
                          QMessageBox.StandardButton.Cancel, self)
        out = box.addButton("Take it out", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box, out

    def _edit(self) -> None:
        e = self._current()
        if e is None:
            return
        dialog = EditDialog(e, self, check=lambda v: review.edit_problems(self.conn, e, v))
        if dialog.exec():
            self._act(lambda conn, entry: review.edit(conn, entry, dialog.values()))

    # -- files, off the GUI thread ----------------------------------------------------------

    def _run_file_job(self, job, describe: str) -> None:
        self.file_serial += 1
        serial = self.file_serial
        self.status.setText(f"{describe}…")

        def work() -> None:
            try:
                self._file_done.emit(serial, job())
            except OSError as exc:
                self._file_done.emit(serial, exc)

        threading.Thread(target=work, name="dateacher-file", daemon=True).start()
        QTimer.singleShot(int(FILE_LIMIT * 1000), self, lambda: self._file_done.emit(
            serial, TimeoutError(f"no answer from the disk in {FILE_LIMIT:g} s "
                                 "(a network share that has gone?)")))

    def _file_finished(self, serial: int, outcome) -> None:
        if serial != self.file_serial:
            return
        self.file_serial += 1           # anything later from this job is ignored
        if isinstance(outcome, Exception):
            self.status.setText(f"Couldn't do it: {outcome}")
        elif callable(outcome):
            outcome()
        else:
            self.status.setText(str(outcome))

    def _export(self, markdown: bool) -> None:
        suffix = "md" if markdown else "csv"
        start = str(Path.home() / "Documents" / f"dahungariantutor-review.{suffix}")
        name, _ = QFileDialog.getSaveFileName(self, "Export the flagged items", start,
                                              "Markdown (*.md)" if markdown else "CSV (*.csv)")
        if not name:
            return
        # Built here (the database belongs to this thread); only the writing goes off it.
        target = Path(name)
        scratch = paths.data_dir() / f".review-export.{suffix}"
        count = (review.export_markdown if markdown else review.export_csv)(self.conn, scratch)
        data = scratch.read_bytes()
        scratch.unlink(missing_ok=True)

        def write() -> str:
            paths.atomic_write(target, data)
            return f"Exported {count} items to {target}"

        self._run_file_job(write, "Exporting")

    def _import(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "Import marks",
                                              str(Path.home() / "Documents"), "CSV (*.csv)")
        if not name:
            return

        def read():
            text = review.decode_sheet(Path(name).read_bytes())

            def apply() -> None:
                try:
                    done = review.import_marks(self.conn, text)
                except sqlite3.OperationalError:
                    self.status.setText("The database is busy, so no marks were imported. "
                                        "Try again in a moment.")
                    return
                self.refresh()
                self.changed.emit()
                other = (f", {done['unmatched']} that don't match this list (from another "
                         "profile, or changed since) left alone" if done["unmatched"] else "")
                self.status.setText(f"Marks imported: {done['approved']} approved, "
                                    f"{done['deleted']} deleted, {done['kept']} kept for "
                                    f"another look, {done['skipped']} without a mark{other}.")
            return apply

        self._run_file_job(read, "Reading the marks")
