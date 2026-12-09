# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Import from Anki: a running Anki (AnkiConnect) or an exported file.

The work runs in a separate process (`dateacher import-anki`), never on this
thread. Cancel kills that process: control comes back at once, and its single
transaction means a killed import saves nothing. Closing the window doesn't stop it: it
says so, and says how it went when it ends.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from queue import Empty, SimpleQueue

from PySide6.QtCore import QProcess, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import config, netpolicy
from ..anki.connect import AnkiConnect, AnkiConnectError, AnkiConnectUnavailable
from . import icons, size, stop_process

STAGES = {"read": "Reading notes", "media": "Copying audio and pictures",
          "save": "Merging and saving words", "pictures": "Downloading web pictures",
          "course-read": "Reading the course", "course-save": "Saving texts and recordings",
          "course-align": "Finding each sentence in the recordings"}


def _check_version(client: AnkiConnect, result: SimpleQueue[int | str]) -> None:
    """Only plain Python objects cross this thread's boundary. The dialog may close
    or start another check before the network answers."""
    try:
        version = client.version()
    except (AnkiConnectUnavailable, netpolicy.InsecureURL) as exc:
        result.put(str(exc))
    except AnkiConnectError:
        result.put("Something answered, but it isn't AnkiConnect.")
    except ValueError:
        result.put("Couldn't send the connection check. Check the AnkiConnect address.")
    else:
        result.put(version)


def stage_text(stage: str, done: int, total: int, stages: dict[str, str] = STAGES) -> str:
    """What a stage says. Pictures can take minutes on a slow line: their count shows
    it's moving."""
    text = stages.get(stage, stage)
    return f"{text}: {done:,} of {total:,}" if stage == "pictures" and total else text


def pictures_summary(p: dict) -> str:
    text = f"Web pictures: {p['fetched']:,} downloaded"
    if p.get("failed"):
        text += f", {p['failed']:,} failed"
    if p.get("unreachable"):
        text += f", {p['unreachable']:,} not tried as their server didn't answer"
    return text + (" (tried again next import)." if p.get("failed") or p.get("unreachable")
                   else ".")


def course_summary(s: dict, finished: bool) -> str:
    c = s["course"]
    text = (f"{c['name']}: {c['texts']} texts, {c['sentences']} sentences, "
            f"{c['questions']} questions, {c['recordings']} recordings.")
    if "course_words" in s:
        w = s["course_words"]
        text += f" Its {w['decks']} word deck(s) added {w['words_new']} new words."
    if "aligned" in s:
        a = s["aligned"]
        text += f" Sentences found in {a['recordings']} recordings"
        text += (f"; {a['whole_only']} play whole only." if a["whole_only"] else ".")
    elif not finished:
        text += " Stopped before every sentence was found in the recordings: import again " \
                "to finish."
    if s.get("warnings"):
        text += " (" + "; ".join(s["warnings"][:3]) + ")"
    return text + (" A text opens for lessons once you know most of its words." if finished
                   else "")


class WholeScroll(QScrollArea):
    """A scroll area that asks for room for all it holds (Qt's asks for a fixed size at
    most): it scrolls only when the window can't be that big."""

    def __init__(self, width: int = 0):
        super().__init__()
        self.width_wanted = width                # as wide as this when it can be
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

    def sizeHint(self) -> QSize:
        widget = self.widget()
        if widget is None:
            return super().sizeHint()
        hint = widget.sizeHint()
        width = max(hint.width(), self.width_wanted)
        hint.setWidth(width)
        # Its height at its width, wrapped lines counted.
        layout = widget.layout()
        if layout is not None and layout.hasHeightForWidth():
            hint.setHeight(max(hint.height(), layout.heightForWidth(width)))
        return hint.grownBy(self.contentsMargins())


class ImportDialog(QDialog):
    imported = Signal()
    notice = Signal(str)            # for the app to say (the tray): the window may be closed

    def __init__(self, cfg: config.Config, parent=None, *, web_pictures=True):
        super().__init__(parent)
        self.setWindowTitle("DAHungarianTutor: import decks and courses")
        self.cfg = cfg
        self.proc: QProcess | None = None
        self.test_timeout_s = 3.0
        self._test_result: SimpleQueue[int | str] | None = None
        self._test_timer = QTimer(self)
        self._test_timer.setInterval(25)
        self._test_timer.timeout.connect(self._read_test_result)
        self.buffer = b""
        self.summary: dict = {}

        self.use_connect = QRadioButton("Running &Anki (AnkiConnect add-on)")
        self.use_file = QRadioButton("An e&xported Anki file (.colpkg or .apkg)")
        self.use_course = QRadioButton(
            "A c&ourse or phrasebook: a Catch Budapest zip, the verbs PDF, or MagyarOK 1's "
            "useful expressions")
        course_hint = QLabel("The courses and decks DAHungarianTutor knows are easiest as add-ons "
                             "(Settings › Add-ons): it finds them in your add-ons folder, "
                             "with its fixes for their cards. This imports one on its own.",
                             objectName="dim", wordWrap=True)
        group = QButtonGroup(self)
        group.addButton(self.use_connect)
        group.addButton(self.use_file)
        group.addButton(self.use_course)
        self.course_path = QLineEdit(placeholderText="the course's zip as downloaded")
        browse_course = QPushButton("B&rowse…")
        browse_course.clicked.connect(self._browse_course)
        self.url = QLineEdit(cfg.anki.connect_url)
        self.url.textChanged.connect(lambda: self._end_connection_check())
        self.test = QPushButton("&Test")
        self.test.clicked.connect(self._test_connection)
        self.query = QLineEdit(cfg.anki.query, placeholderText="every deck")
        self.path = QLineEdit(cfg.anki.last_file, placeholderText="~/Documents/collection.colpkg")
        browse = QPushButton("&Browse…")
        browse.clicked.connect(self._browse)
        (self.use_file if cfg.anki.last_file else self.use_connect).setChecked(True)
        # Typing where a source goes chooses that source (Import tried AnkiConnect).
        for field, radio in ((self.url, self.use_connect), (self.query, self.use_connect),
                             (self.path, self.use_file),
                             (self.course_path, self.use_course)):
            field.textEdited.connect(lambda _t, r=radio: r.setChecked(True))
        self.pictures = QCheckBox(
            "Allow web &pictures during imports and lessons")
        self.pictures.setChecked(web_pictures)

        grid = QGridLayout()
        grid.addWidget(self.use_connect, 0, 0, 1, 3)
        grid.addWidget(QLabel("Address"), 1, 0)
        grid.addWidget(self.url, 1, 1)
        grid.addWidget(self.test, 1, 2)
        grid.addWidget(QLabel("Search"), 2, 0)
        grid.addWidget(self.query, 2, 1, 1, 2)
        grid.addWidget(self.use_file, 3, 0, 1, 3)
        grid.addWidget(QLabel("File"), 4, 0)
        grid.addWidget(self.path, 4, 1)
        grid.addWidget(browse, 4, 2)
        grid.addWidget(self.use_course, 5, 0, 1, 3)
        grid.addWidget(QLabel("File"), 6, 0)
        grid.addWidget(self.course_path, 6, 1)
        grid.addWidget(browse_course, 6, 2)
        grid.addWidget(course_hint, 7, 1, 1, 2)

        note = QLabel("Every deck is imported. A word that is in several decks is kept once, "
                      "taking the best definition, every recording and every picture. "
                      "Importing again adds and updates; it never deletes, and never undoes "
                      "your Known marks or progress.", objectName="dim")
        note.setWordWrap(True)
        self.stage = QLabel("")
        self.bar = QProgressBar()
        self.bar.hide()
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.TextFormat.RichText)     # its mark is an icon
        self.said, self._mark = "", ""                         # what it shows, plain

        self.start = QPushButton("&Import", objectName="primary")
        self.start.clicked.connect(self._start)
        self.cancel = QPushButton("&Cancel")
        self.cancel.clicked.connect(self._cancel)
        self.cancel.hide()
        close = QPushButton("C&lose")
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.start)
        buttons.addWidget(self.cancel)
        buttons.addWidget(close)

        # The form scrolls and the buttons stay below it: on a small screen at a large
        # size the window is made to fit (gui/size.py), and Import is still there. (A
        # long result used to squeeze the fields and cut the buttons, as Qt sizes a
        # window without its wrapped lines: now the form scrolls instead.)
        form = QWidget()
        form_lay = QVBoxLayout(form)
        form_lay.setContentsMargins(0, 0, 0, 0)
        form_lay.addLayout(grid)
        for widget in (self.pictures, note, self.stage, self.bar, self.result):
            form_lay.addWidget(widget)
        form_lay.addStretch(1)
        self.form = WholeScroll(width=560)
        self.form.setWidget(form)
        lay = QVBoxLayout(self)
        lay.addWidget(self.form, 1)
        lay.addLayout(buttons)
        # All of it, not Qt's two thirds of the screen at most; fitted to the screen as
        # it opens, if it's too big (gui/size.py).
        self.resize(self.sizeHint())

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning

    # -- AnkiConnect test, asynchronous ---------------------------------------------

    def _test_connection(self) -> None:
        if self._test_result is not None or self.running:
            return
        try:
            client = AnkiConnect(self.url.text().strip(), timeout=self.test_timeout_s)
        except netpolicy.InsecureURL as exc:
            self._say(str(exc))
            return
        self._test_deadline = time.monotonic() + client.timeout
        self._test_result = SimpleQueue()
        self.test.setEnabled(False)
        self._say("Testing…")
        threading.Thread(target=_check_version, args=(client, self._test_result),
                         daemon=True, name="dateacher-anki-check").start()
        self._test_timer.start()

    def _read_test_result(self) -> None:
        if self._test_result is None:
            return
        if time.monotonic() >= self._test_deadline:
            self._end_connection_check("No answer from AnkiConnect in time. "
                                       "Is Anki open, with the AnkiConnect add-on installed?")
            return
        try:
            result = self._test_result.get_nowait()
        except Empty:
            return
        if isinstance(result, int):
            self._end_connection_check(f"AnkiConnect is there (API version {result}).", "correct")
        else:
            self._end_connection_check(result)

    def _end_connection_check(self, text: str = "", mark: str = "") -> None:
        if self._test_result is not None:
            self._test_timer.stop()
            self._test_result = None
            self.test.setEnabled(True)
            self._say(text, mark)

    def _browse(self) -> None:
        start = self.path.text() or str(Path.home() / "Documents")
        name, _ = QFileDialog.getOpenFileName(
            self, "Anki export", start, "Anki files (*.colpkg *.apkg);;All files (*)")
        if name:
            self.path.setText(name)
            self.use_file.setChecked(True)

    def _browse_course(self) -> None:
        start = self.course_path.text() or str(Path.home() / "Documents")
        name, _ = QFileDialog.getOpenFileName(
            self, "Course", start, "Courses (*.zip *.pdf);;All files (*)")
        if name:
            self.course_path.setText(name)
            self.use_course.setChecked(True)

    # -- the worker process ------------------------------------------------------------

    def _start(self) -> None:
        self._end_connection_check()
        args = ["-I", "-m", "dateacher", "import-anki"]
        if self.use_course.isChecked():
            path = self.course_path.text().strip()
            if not path:
                self._say("Choose the course's zip (or the verbs PDF) first.")
                return
            args = ["-I", "-m", "dateacher", "import-course", str(Path(path).expanduser())]
        elif self.use_file.isChecked():
            path = self.path.text().strip()
            if not path:
                self._say("Choose a .colpkg or .apkg file first.")
                return
            args += ["--file", str(Path(path).expanduser())]
            self.cfg.anki.last_file = path
        else:
            try:
                url = netpolicy.check_url(self.url.text().strip())
            except netpolicy.InsecureURL as exc:
                self._say(str(exc))
                return
            args += ["--connect", url]
            if self.query.text().strip():
                args += ["--query", self.query.text().strip()]
            self.cfg.anki.connect_url = url
            self.cfg.anki.query = self.query.text().strip()
        args.append("--pictures" if self.pictures.isChecked() else "--no-pictures")
        try:
            config.save(self.cfg)
        except OSError:
            pass
        # First which add-ons it is (its decks' names: quick), to ask about our fixes.
        self._args = args
        self._phase = "inspect"
        self._run(args + ["--inspect"])

    def _run(self, args: list[str]) -> None:
        self.buffer = b""
        self.summary = {}
        self.proc = QProcess(self)
        self.proc.setProgram(sys.executable)
        self.proc.setArguments(args)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start()
        self.test.setEnabled(False)
        self.start.hide()
        self.cancel.show()
        self.bar.show()
        self.bar.setRange(0, 0)
        self.stage.setText("Starting…")
        self._say("")

    def _read(self) -> None:
        self.buffer += bytes(self.proc.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if "stage" in msg:
                self.stage.setText(stage_text(msg["stage"], msg["done"], msg["total"]))
                total = max(1, msg["total"])
                self.bar.setRange(0, total)
                self.bar.setValue(min(msg["done"], total))
            elif "imported" in msg:
                self.summary["imported"] = msg["imported"]
                self.imported.emit()   # the word list is usable before pictures finish
            elif "pictures" in msg:
                self.summary["pictures"] = msg["pictures"]
            elif "recognised" in msg:
                self.summary["recognised"] = msg["recognised"]
            elif "refused" in msg:
                self.summary["refused"] = msg["refused"]
            elif "error" in msg:
                self.summary["error"] = msg["error"]
            elif "warning" in msg:
                self.summary.setdefault("warnings", []).append(msg["warning"])
            elif msg.keys() & {"course", "course_words", "aligned"}:
                self.summary.update(msg)
                if "course" in msg:
                    self.imported.emit()

    def _finished(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read()
        if (getattr(self, "_phase", "") == "inspect" and status == QProcess.ExitStatus.NormalExit
                and code == 0 and "refused" not in self.summary):
            # Asked (if it is an add-on with fixes), then the import itself.
            from . import fixes_question
            self.proc = None
            as_is = fixes_question.ask(self.summary.get("recognised", []), self)
            if as_is is None:
                self.summary = {}
                self._phase = ""
                self._finished(1, QProcess.ExitStatus.CrashExit)
                return
            self._phase = "import"
            extra = (["--as-is"] if self._args[3] == "import-course" else
                     ["--as-is", *as_is]) if as_is else []
            self._run(self._args + extra)
            return
        self._phase = ""
        self.cancel.hide()
        self.start.show()
        self.bar.hide()
        self.stage.setText("")
        s = self.summary
        if "error" in s:
            self._say(s["error"], "wrong")
        elif "refused" in s and "imported" not in s:
            self._say(s["refused"], "wrong")
        elif "course" in s:
            self._say(course_summary(s, status == QProcess.ExitStatus.NormalExit
                                     and code == 0), "correct")
        elif "imported" in s:
            i = s["imported"]
            text = (f"{i['notes']} notes: {i['words_new']} new words, "
                    f"{i['words_updated']} updated, {i['media_copied']} audio/picture files "
                    f"copied, {i['seeded']} words carry over your Anki progress.")
            if i.get("words_removed"):
                text += (f" {i['words_removed']} duplicates now merged into other words "
                         "were removed.")
            if i.get("skipped"):
                text += f" {i['skipped']} notes left out: DAHungarianTutor has them built in."
            if s.get("refused"):
                text += " " + s["refused"]
            if i.get("update_note"):
                text += " " + i["update_note"]
            if "pictures" in s:
                text += " " + pictures_summary(s["pictures"])
            elif status != QProcess.ExitStatus.NormalExit or code:
                text += " Picture download stopped; the rest is saved."
            self._say(text, "correct")
        elif status != QProcess.ExitStatus.NormalExit:
            self._say("Import cancelled. Nothing was changed.")
        else:
            self._say(f"The import stopped (exit code {code}).")
        self.proc = None
        self.test.setEnabled(True)
        if not self.isVisible():
            self.notice.emit(f"Import: {self.said}")     # closed meanwhile

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._say("Couldn't start the import.")
            self._finished(1, QProcess.ExitStatus.CrashExit)

    def _cancel(self) -> None:
        self.stop()

    def stop(self) -> None:
        """Stop the worker: SIGTERM now, SIGKILL in 2 s, and let go of it in 3 s if it
        still hasn't ended (stuck on a drive), so another import can start. Never waits."""
        if self.proc is not None:
            stop_process.stop(self.proc, self._let_go)

    def _let_go(self, proc: QProcess) -> None:
        if proc is not self.proc:
            return                                   # it ended in time
        stop_process.let_go(proc)
        self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _say(self, text: str, mark: str = "") -> None:
        """Show `text` (plain) below, after the icon `mark` ("correct", "wrong") if any."""
        self.said = text
        self._mark = mark
        self.result.setText(icons.rich(text, mark))
        self.result.setVisible(bool(text))
        if text and self.isVisible():
            QTimer.singleShot(0, self, self._make_room)   # once the form is laid out again

    def _make_room(self) -> None:
        """Room for the result where the screen has some, and in sight where it hasn't."""
        content = self.form.widget()
        layout = content.layout()
        width = self.form.viewport().width()
        needed = (layout.heightForWidth(width) if layout.hasHeightForWidth()
                  else content.sizeHint().height())
        extra = needed - self.form.viewport().height()
        if extra > 0:
            self.resize(self.width(), self.height() + extra)
            size.fit(self)
        self.form.ensureWidgetVisible(self.result)

    def redraw_icons(self) -> None:
        """A theme change (icons.refresh): the result's mark in the new colours."""
        self._say(self.said, self._mark)

    def hideEvent(self, event) -> None:
        self._end_connection_check()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        if self.running:
            # Closing the window doesn't stop an import: it carries on, and says so.
            self.hide()
            event.ignore()
            self.notice.emit("The import carries on in the background; DAHungarianTutor says when "
                             "it's done. Import decks and courses… shows it again, with "
                             "Cancel.")
            return
        super().closeEvent(event)
