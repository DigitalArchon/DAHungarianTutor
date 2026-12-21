# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Add-ons: which add-ons DAHungarianTutor knows, which the learner has, and one
folder to import them from (addons.py).

The import runs in a worker process (`dateacher import-folder`) owned by the app, not
by this panel: closing Settings never stops it, and the panel shows its progress again
when reopened. Everything shown comes from the database (what is in, the last scan),
so opening the panel never touches the folder.
"""

from __future__ import annotations

import html
import json
import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import addons, db
from . import icons, links, stop_process, theme, workers
from .import_dialog import STAGES, pictures_summary, stage_text

STAGES = {**STAGES, "scan": "Looking at the files in the folder"}

INTRO = (
    "<b>DAHungarianTutor works on its own</b>: its own 4,100-word deck, every word and "
    "example with a recording, the FSI course's words and sentences (built in), and with "
    "an AI key (Settings › AI) grammar "
    "exercises and conversation practice. "
    "These <b>add-ons</b> make it better when you have them: "
    "recordings by native speakers, more words, stories and dialogues. "
    "They come from other publishers: the Hungarian Dictionary is a free download; two "
    "are courses to buy from Catch Budapest, and MagyarOK's useful expressions come with "
    "a MagyarOK subscription.<br><br>"
    "Get the ones you want, put them all in one folder (folders inside it are fine), and "
    "import that folder below. DAHungarianTutor recognises each add-on by what's inside the "
    "file, whatever it's called, and imports each as a deck of its own, with "
    "DAHungarianTutor's fixes for its cards unless you'd rather have it as it is (it asks). "
    "Every other file is left alone. Importing again later adds what's new.")


class AddonImport(QObject):
    """The folder import's worker process. Owned by the app, so it outlives Settings."""

    progress = Signal(str, int, int)     # what it's doing, done, total (0, 0: busy)
    changed = Signal()                   # the scan or an add-on is in the database
    # The add-ons found that have fixes: whether to use them (fixes_question), answered
    # with answer(); the import waits for it.
    ask = Signal(list)
    # A summary for the learner, and the mark shown before it in the panel: "correct",
    # "wrong" or "" (an icon there; the text is also a notice, so it holds none).
    finished = Signal(str, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.proc: QProcess | None = None
        self.buffer = b""
        self.status = ""
        self.done_total = (0, 0)
        self.result: dict = {}

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning

    def start(self, folder: str, as_is: list[str] | None = None) -> None:
        """Look in the folder first (`as_is` None): if it holds add-ons with fixes, `ask`
        whether to use them, and import with the answer (answer())."""
        if self.running:
            return
        self.folder = folder
        self.phase = "scan" if as_is is None else "import"
        args = ["-I", "-m", "dateacher", "import-folder", folder]
        args += ["--scan-only"] if as_is is None else (["--as-is", *as_is] if as_is else [])
        self.buffer = b""
        self.result = {"imported": [], "warnings": []}
        self.proc = QProcess(self)
        workers.configure(self.proc, sys.executable, args)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start()
        self._say("Starting…", 0, 0)

    def answer(self, as_is: list[str] | None) -> None:
        """The learner's answer to `ask`: the add-ons to import as they are, or None (the
        import was cancelled: nothing changes)."""
        if as_is is None:
            self._say("", 0, 1)
            self.finished.emit("Import cancelled. Nothing was changed.", "")
            return
        self.start(self.folder, as_is)

    def stop(self) -> None:
        """SIGTERM now, SIGKILL in 2 s, let go of in 3 s if it still hasn't ended (stuck
        on a drive), so another import can start. Never waits."""
        if self.proc is not None:
            stop_process.stop(self.proc, self._let_go)

    def _let_go(self, proc: QProcess) -> None:
        if proc is not self.proc:
            return                                   # it ended in time
        stop_process.let_go(proc)
        self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _say(self, text: str, done: int, total: int) -> None:
        self.status, self.done_total = text, (done, total)
        self.progress.emit(text, done, total)

    def _read(self) -> None:
        if self.proc is None:
            return
        self.buffer += bytes(self.proc.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("done") is True:              # the end: {"done": true, "imported": 5}
                self.result["done"] = True
                self.changed.emit()
            elif "stage" in msg:
                label = stage_text(msg["stage"], msg["done"], msg["total"], STAGES)
                current = self.result.get("current")
                # Pictures come last, for every deck at once: no add-on's name on them.
                alone = msg["stage"] in ("scan", "pictures")
                text = f"{current}: {label}" if current and not alone else label
                self._say(text, msg["done"], msg["total"])
            elif "addon" in msg and "name" in msg:
                self.result["current"] = f"{msg['name']} ({msg['n']} of {msg['of']})"
                self._say(self.result["current"], 0, 0)
            elif "recognised" in msg:
                self.result["recognised"] = msg["recognised"]
            elif "addon_finished" in msg:
                self.result["imported"].append(msg["addon_finished"])
            elif isinstance(msg.get("pictures"), dict):
                self.result["pictures"] = msg["pictures"]
            elif msg.keys() & {"scan", "imported", "course"}:
                if isinstance(msg.get("imported"), dict) and msg["imported"].get("update_note"):
                    self.result["update_note"] = msg["imported"]["update_note"]
                self.changed.emit()
            elif "error" in msg:
                self.result["error"] = msg["error"]
            elif "warning" in msg:
                self.result["warnings"].append(msg["warning"])
            elif "note" in msg:
                self.result.setdefault("notes", []).append(msg["note"])

    def _finished(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read()
        self.proc = None
        r = self.result
        if getattr(self, "phase", "") == "scan" and r.get("done") and "error" not in r:
            self.changed.emit()                      # the scan is in the panel
            if r.get("recognised"):
                self.ask.emit(r["recognised"])
            else:
                self.start(self.folder, [])
            return
        mark = ""
        if "error" in r:
            text, mark = r["error"], "wrong"
        elif not r.get("done"):
            text = ("Import stopped. What was finished is kept; import again to do the "
                    "rest.")
        elif r["imported"]:
            text, mark = "Imported: " + ", ".join(r["imported"]) + ".", "correct"
        elif r.get("warnings"):
            text = "No add-ons were imported."
        else:
            text = "Nothing new to import: everything found is already in."
        if r.get("pictures"):
            text += " " + pictures_summary(r["pictures"])
        if r.get("update_note"):
            text += " " + r["update_note"]
        for note in r.get("notes", []):
            text += " " + note
        if r.get("warnings"):
            text += " Problems: " + "; ".join(r["warnings"])
        self._say("", 0, 1)
        self.changed.emit()
        self.finished.emit(text, mark)

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.result["error"] = "Couldn't start the import."
            self._finished(1, QProcess.ExitStatus.CrashExit)


def status_of(addon: addons.Addon, present: dict[str, str], found: dict[str, list],
              parts: dict[str, int]) -> tuple[str, str]:
    """(text, kind) for an add-on: kind is "in" (shown after a tick), "found", "partial"
    or "missing"."""
    if addon.builtin:
        return "Built in", "in"
    if present.get(addon.id) == "complete":
        if addon.parts > 1:
            # Not a progress count: how many of its files the learner has put in.
            have = min(max(1, parts.get(addon.id, 1)), addon.parts)
            if have == addon.parts:
                return f"In use: all {addon.parts} parts", "in"
            return f"In use: you have {have} of its {addon.parts} parts", "in"
        return "In use", "in"
    if present.get(addon.id) == "deck":
        return "Its Anki deck is in; add the course's zip for the lessons", "partial"
    if addon.id in found:
        return "Found in the folder: import it", "found"
    return "Not found", "missing"


class AddonsPanel(QWidget):
    def __init__(self, conn: sqlite3.Connection, runner: AddonImport,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.conn = conn
        self.runner = runner
        intro = QLabel(INTRO, wordWrap=True)
        intro.setTextFormat(Qt.TextFormat.RichText)

        self.folder = QLineEdit(placeholderText="Choose the folder that holds your add-ons")
        self.folder.setText(db.get_state(conn, "addons_folder", ""))
        browse = QPushButton("Ch&oose…")
        browse.clicked.connect(self._browse)
        self.start = QPushButton("&Import from this folder", objectName="primary")
        self.start.clicked.connect(self._start)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(runner.stop)
        row = QHBoxLayout()
        row.addWidget(QLabel("Folder"))
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.start)
        self.stage = QLabel("", objectName="dim", wordWrap=True)
        self.bar = QProgressBar()
        self.result = QLabel("", wordWrap=True)
        self.result.setTextFormat(Qt.TextFormat.RichText)     # its mark is an icon
        self.result.hide()
        self._said = ("", "")                                  # the result: text, mark

        self.rows: dict[str, QLabel] = {}
        self.statuses: dict[str, tuple[str, str]] = {}         # add-on: its text, kind
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        for n, addon in enumerate(addons.offered()):
            price = {"free": "Free", "paid": "Paid"}.get(addon.price, "")
            price_colour = theme.colour("warning" if addon.price == "paid" else "success")
            link = (f' · <a style="color:{theme.colour("accent")}" '
                    f'href="{html.escape(addon.url)}">where to get it</a>' if addon.url else "")
            gives = addon.gives[:1].upper() + addon.gives[1:]
            get = ("Nothing to get: it comes with DAHungarianTutor." if addon.builtin
                   else f"Put in the folder: {html.escape(addon.get)}.")
            text = (f"<b>{html.escape(addon.name)}</b>"
                    + (f" · <b style='color:{price_colour}'>{price}</b>" if price else "")
                    + f" · {html.escape(addon.publisher)}{link}<br>"
                    f"<span style='color:{theme.colour('text_dim')}'>{html.escape(gives)}. "
                    f"{get}</span>")
            label = QLabel(text, wordWrap=True, objectName="addon")
            label.setTextFormat(Qt.TextFormat.RichText)
            label.linkActivated.connect(links.open_link)   # the learner's browser
            status = QLabel("", objectName="addonStatus", wordWrap=True)
            status.setTextFormat(Qt.TextFormat.RichText)      # "In use" after a tick
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            status.setMinimumWidth(150)
            grid.addWidget(label, n, 0)
            grid.addWidget(status, n, 1)
            self.rows[addon.id] = status
        self.others = QLabel("", objectName="dim", wordWrap=True)
        other_decks = QLabel("Other Anki decks can still be imported as they are: "
                             "DAHungarianTutor's menu › Import decks and courses…",
                             objectName="dim", wordWrap=True)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(row)
        lay.addLayout(buttons)
        lay.addWidget(self.stage)
        lay.addWidget(self.bar)
        lay.addWidget(self.result)
        line = QFrame(frameShape=QFrame.Shape.HLine)
        lay.addWidget(line)
        lay.addLayout(grid)
        lay.addWidget(self.others)
        lay.addWidget(other_decks)
        lay.addStretch(1)

        runner.progress.connect(self._progress)
        runner.changed.connect(self.refresh)
        runner.finished.connect(self._result)
        self._progress(runner.status, *runner.done_total)
        self.refresh()

    def refresh(self) -> None:
        try:
            present = addons.present(self.conn)
            scan = addons.scan_state(self.conn)
            parts = addons.parts_in(self.conn)
        except sqlite3.OperationalError:
            return                                   # the import holds the database
        found = scan.get("found", {})
        for addon in addons.offered():
            self.statuses[addon.id] = status_of(addon, present, found, parts)
            self._status(addon.id)
            label = self.rows[addon.id]
            label.setProperty("kind", self.statuses[addon.id][1])
            label.style().unpolish(label)
            label.style().polish(label)
        notes = []
        if scan.get("skipped"):
            notes.append("Not needed (another file has the same add-on): "
                         + ", ".join(s["file"] for s in scan["skipped"]) + ".")
        for item in scan.get("retired", []):
            notes.append(f"Left alone: {item['file']}. {item['why']}")
        if scan.get("unknown"):
            notes.append("Not add-ons DAHungarianTutor knows, so left alone: "
                         + ", ".join(scan["unknown"]) + ".")
        if scan.get("at"):
            notes.insert(0, f"Last looked in {scan.get('folder', '')} on "
                            f"{scan['at'][:10]}.")
        self.others.setText(" ".join(notes))

    def _progress(self, text: str, done: int, total: int) -> None:
        running = self.runner.running
        self.start.setVisible(not running)
        self.cancel.setVisible(running)
        self.bar.setVisible(running)
        self.stage.setText(text if running else "")
        self.stage.setVisible(running)
        if running:
            self.bar.setRange(0, total)
            self.bar.setValue(min(done, total) if total else 0)

    def _status(self, addon_id: str) -> None:
        text, kind = self.statuses[addon_id]
        self.rows[addon_id].setText(icons.rich(text, "check" if kind == "in" else None, size=14))

    def _result(self, text: str, mark: str = "") -> None:
        self._said = (text, mark)
        self.result.setText(icons.rich(text, mark))
        self.result.setVisible(bool(text))

    def redraw_icons(self) -> None:
        """A theme change (icons.refresh): the ticks and the result's mark again."""
        for addon_id in self.statuses:
            self._status(addon_id)
        self._result(*self._said)

    def _browse(self) -> None:
        start = self.folder.text().strip() or str(Path.home() / "Documents")
        name = QFileDialog.getExistingDirectory(self, "The folder with your add-ons", start)
        if name:
            self.folder.setText(name)

    def _start(self) -> None:
        folder = self.folder.text().strip()
        if not folder:
            self._result("Choose the folder with your add-ons first.")
            return
        self._result("")
        self.runner.start(str(Path(folder).expanduser()))
        self._progress(self.runner.status, *self.runner.done_total)
