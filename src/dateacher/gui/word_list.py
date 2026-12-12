# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every imported word, searchable, with a Known checkbox.

Known means "I know this for good": the word is never asked again, and it
counts as vocabulary the grammar exercises may use (M3). The panel on the
right shows the selected word's sources and why each part was chosen.
"""

from __future__ import annotations

import html
import json
import sqlite3
import sys
from datetime import datetime

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QProcess,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, corrections, db, deck, decks, lessons, textnorm
from ..grammar import review
from . import icons, theme, unsure, workers
from .accents import LetterBar
from .media import AudioPlayer, PictureFetcher

COLUMNS = ["Known", "Hungarian", "English", "Type", "Status", "Deck"]
ALL_DECKS = "All decks"


def deck_label(name: str) -> str:
    """A deck as the word list names it: ours under the app's name."""
    return APP_NAME if name == db.OUR_DECK else name
FILTERS = ["All", "Not known", "Known", "Learning", "Not started", "Phrases", "Letters"]
# The card's parts in the Edit window's words, not the database's.
FIELD_NAMES = {"hu": "the Hungarian", "en": "the English shown", "meanings": "right answers",
               "examples": "examples", "note": "the note"}
CHOICE_NAMES = {"definition": "Meaning from", "spelling": "Spelling from",
                "audio": "Recordings"}


class WordModel(QAbstractTableModel):
    known_changed = Signal(int, bool)
    busy = Signal()                       # a Known tick the database was too busy for

    def __init__(self, conn: sqlite3.Connection):
        super().__init__()
        self.conn = conn
        self.rows: list[dict] = []
        self.order: tuple[int, Qt.SortOrder] = (-1, Qt.SortOrder.AscendingOrder)
        # False: one row per word, as lessons have it (the same word in several decks is
        # one card). True: every deck's copy of it, each with the shared card's progress.
        self.copies = False

    def reload(self) -> None:
        self.beginResetModel()
        now = db.iso(db.now())
        # card: the study card a row's progress, Known tick, flags and place in the order
        # are kept on (a copy's own are left as they were when it was linked).
        source = ("vocab v LEFT JOIN card_links l ON l.member=v.id"
                  if self.copies else "study_vocab v")
        card = "coalesce(l.card, v.id)" if self.copies else "v.id"
        self.rows = [dict(r) | {"search": textnorm.strip_accents(
            f"{r['hu']} {r['en']}").casefold()} for r in self.conn.execute(
            f"""SELECT v.id, {card} AS card, v.hu, v.en, v.kind, v.pos,
                      (SELECT intro_order FROM vocab k WHERE k.id={card}) AS intro_order,
                      v.deck, (SELECT known FROM vocab k WHERE k.id={card}) AS known,
                      (SELECT min(due_at) FROM items i WHERE i.kind='vocab'
                          AND i.ref_id={card} AND i.fsrs_state IS NOT NULL) AS due,
                      EXISTS (SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id={card}
                          AND i.suspended=1) AS taken_out,
                      EXISTS (SELECT 1 FROM flags f WHERE f.vocab_id={card}
                          AND f.resolution IS NULL) AS flagged
               FROM {source} ORDER BY intro_order, {card}, v.id != {card}, v.id""")]
        contributors = {}
        linked_english = {}
        built_in = {r["card"] for r in self.rows if r["deck"] == db.OUR_DECK}
        for card_id, deck_name, en, meanings in self.conn.execute(
                "SELECT l.card, v.deck, v.en, v.meanings FROM card_links l "
                "JOIN vocab v ON v.id=l.member"):
            contributors.setdefault(card_id, set()).add(deck_name)
            # Match lessons.card_meanings without querying once per word.
            if not self.copies and (card_id not in built_in or deck_name == db.OUR_DECK):
                linked_english.setdefault(card_id, []).extend([en, *json.loads(meanings)])
        for n, r in enumerate(self.rows):
            r["contributors"] = contributors.get(r["card"], ())
            if r["card"] in linked_english:
                r["search"] += " " + textnorm.strip_accents(
                    " ".join(linked_english[r["card"]])).casefold()
            r["n"] = n                                  # the order with no column chosen
            _set_status(r, now)
        self._sorted()
        self.endResetModel()

    def cards(self) -> list[dict]:
        """One row per study card (in the every-copy view, the card's own row)."""
        return [r for r in self.rows if r["id"] == r["card"]]

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """Sorted here, in one go: sorted by the proxy, each click asked for a word's sort
        key some 200,000 times across Qt and Python (half a second and more)."""
        self.order = (column, order)
        self.layoutAboutToBeChanged.emit()
        before = self.persistentIndexList()
        ids = [self.rows[i.row()]["id"] for i in before]
        self._sorted()
        at = {r["id"]: n for n, r in enumerate(self.rows)}
        self.changePersistentIndexList(
            before, [self.index(at[v], i.column()) for v, i in zip(ids, before, strict=True)])
        self.layoutChanged.emit()

    def _sorted(self) -> None:
        column, order = self.order
        if 0 <= column < len(COLUMNS):
            self.rows.sort(key=lambda r: r["sort"][column],
                           reverse=order == Qt.SortOrder.DescendingOrder)
        else:
            self.rows.sort(key=lambda r: r["n"])

    def clear(self) -> None:
        self.beginResetModel()
        self.rows = []
        self.endResetModel()

    def rowCount(self, parent=None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None) -> int:
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and col == 0:
            return Qt.CheckState.Checked if r["known"] else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.UserRole:
            return r
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 1:
                return r["hu"]
            if col == 2:
                return r["en"]
            if col == 3:
                return r["pos"] or r["kind"] if r["kind"] == "word" else r["kind"]
            if col == 4:
                return r["status"]
            if col == 5:
                return deck_label(r["deck"])
        return None

    def flags(self, index: QModelIndex):
        f = super().flags(index)
        if index.column() == 0:
            f |= Qt.ItemFlag.ItemIsUserCheckable
        return f

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if index.column() != 0 or role != Qt.ItemDataRole.CheckStateRole:
            return False
        known = Qt.CheckState(value) == Qt.CheckState.Checked
        if not self.set_known([index.row()], known):
            self.busy.emit()                       # said, not dropped without a word
            return False
        return True

    def set_known(self, rows: list[int], known: bool) -> bool:
        try:
            with db.transaction(self.conn):
                for row in rows:
                    lessons.set_known(self.conn, self.rows[row]["id"], known)
        except sqlite3.OperationalError:
            return False   # an import holds the database; the caller says so
        now = db.iso(db.now())
        cards = {self.rows[row]["card"] for row in rows}
        for row, r in enumerate(self.rows):
            if r["card"] not in cards:
                continue                      # every copy of a word shares its Known tick
            r["known"] = int(known)
            _set_status(r, now)
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))
        for card in cards:
            self.known_changed.emit(card, known)
        return True


def _set_status(r: dict, now: str) -> None:
    """A word's status, and what each column sorts it by (worked out once, not at each
    sort). Status sorts by its kind, then by when it's due ("in 10 days" after "in 2
    days")."""
    r["status"] = _status(r, now)
    r["sort"] = (r["known"], _text_key(r["hu"]), _text_key(r["en"]), r["kind"],
                 (r["status"].split(" · ")[0], r["due"] or ""),
                 deck_label(r["deck"]).casefold())


def _text_key(text: str) -> tuple[str, str]:
    """By its letters, as a dictionary does: "ágy" among the a's, not after "zseb", and
    "(el-)képzel" among the e's, not ahead of every word. Accents decide a tie."""
    letters = text.casefold().lstrip(" .,(\"'„-–…¡¿")
    return textnorm.strip_accents(letters), letters


def _status(r: dict, now: str) -> str:
    if r["known"]:
        return "Known"
    if r["kind"] == "letter":
        return "Reference"
    if r.get("taken_out"):
        return "Taken out of lessons"
    if r.get("flagged"):
        return "Flagged · held back"
    if not r["due"]:
        return "Not started"
    if r["due"] <= now:
        return "Learning · due now"
    return f"Learning · due {_when(r['due'])}"


def _when(iso: str) -> str:
    due = datetime.fromisoformat(iso).astimezone()
    days = (due.date() - datetime.now().astimezone().date()).days
    if days <= 0:
        return due.strftime("%H:%M")
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


def shown_deck_names(text: str) -> str:
    """The built-in deck under the app's name: it keeps its first name ("DATeacher")
    inside, so progress made before the rename stays matched to its cards."""
    text = text.replace(f"{deck.DECK} ({deck.NOTETYPE})", APP_NAME)
    head, sep, rest = text.partition(", preferred over ")
    names = rest.split(", ") if sep else [head]
    names = [APP_NAME if name == deck.DECK else name for name in names]
    return head + sep + ", ".join(names) if sep else names[0]


class WordFilter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.text = ""
        self.mode = "All"
        self.deck = ""                  # one deck's words only (its name), or every deck's

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """The word list sorts itself (WordModel.sort); this only filters."""
        self.sourceModel().sort(column, order)

    def set(self, text: str | None = None, mode: str | None = None,
            deck: str | None = None) -> None:
        if text is not None:
            self.text = textnorm.strip_accents(text).casefold().strip()
        if mode is not None:
            self.mode = mode
        if deck is not None:
            self.deck = deck
        self.beginFilterChange()
        self.endFilterChange()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        r = self.sourceModel().rows[row]
        if self.text and self.text not in r["search"]:
            return False
        # One word a row: a deck's words are those it has a copy of, its card or not.
        # Every copy a row: that deck's own copies.
        if self.deck and r["deck"] != self.deck and (
                self.sourceModel().copies or self.deck not in r["contributors"]):
            return False
        m = self.mode
        return (m == "All"
                or (m == "Not known" and not r["known"] and r["kind"] != "letter")
                or (m == "Known" and r["known"])
                or (m == "Learning" and r["status"].startswith("Learning"))
                or (m == "Not started" and r["status"] == "Not started")
                or (m == "Phrases" and r["kind"] == "phrase")
                or (m == "Letters" and r["kind"] == "letter"))


class EditWordDialog(QDialog):
    def __init__(self, v: sqlite3.Row, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"DAHungarianTutor: edit {v['hu']}")
        self.setMinimumWidth(520)
        form = QFormLayout(self)
        self.hu = QLineEdit(v["hu"])
        self.en = QLineEdit(v["en"])
        self.meanings = QPlainTextEdit("\n".join(json.loads(v["meanings"])))
        self.meanings.setToolTip("Every English answer that should count as right, one a line")
        self.note = QLineEdit(v["note"], placeholderText="e.g. formal; said in reply to thanks")
        self.letters = LetterBar(self.hu)
        form.addRow("&Hungarian", self.hu)
        form.addRow("", self.letters)
        form.addRow("&English shown", self.en)
        form.addRow("&Right answers", self.meanings)
        form.addRow("N&ote", self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.original = v

    def values(self) -> dict:
        out = {}
        for name, widget in (("hu", self.hu), ("en", self.en), ("note", self.note)):
            text = widget.text().strip()
            if text != (self.original[name] or "") and (text or name == "note"):
                out[name] = text
        meanings = [m.strip() for m in self.meanings.toPlainText().splitlines() if m.strip()]
        if meanings != json.loads(self.original["meanings"]):
            out["meanings"] = meanings
        return out


class WordDetail(QFrame):
    def _link(self, href: str) -> None:
        if href.startswith("play:"):
            self.audio.play_aside(href.removeprefix("play:"))
        else:
            unsure.show_tip(href, self.body)

    changed = Signal(int)

    def __init__(self, conn: sqlite3.Connection, pictures: PictureFetcher):
        super().__init__(objectName="wordDetail")
        self.conn = conn
        self.pictures = pictures
        self.audio = AudioPlayer(self)
        self.vocab_id: int | None = None
        self.word = QLabel(objectName="detailWord")
        self.word.setWordWrap(True)
        self.word.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.play = QPushButton(objectName="iconButton")
        icons.set_icon(self.play, "speaker", size=icons.ICON_ALONE)
        self.play.setToolTip("Play; press again for the next recording")
        self.play.setAccessibleName("Play the recording")
        self.play.clicked.connect(self.audio.play_next)
        self.unsure_mark = unsure.Mark()
        self.unchecked: set[str] = set()           # this word's recordings not checked yet
        self.audio.started.connect(lambda name: self.unsure_mark.show_for(
            name in self.unchecked))
        self.picture = QLabel()
        self.picture.setFixedHeight(120)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.body = QLabel(objectName="detailMeaning")
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        # Selectable, and an example's play link works (LinksAccessibleByMouse).
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.body.linkActivated.connect(self._link)
        self.body.linkHovered.connect(lambda link: unsure.show_tip(link, self.body))
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)
        head = QHBoxLayout()
        head.addWidget(self.word, 1)
        head.addWidget(self.play, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.unsure_mark, 0, Qt.AlignmentFlag.AlignTop)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addLayout(head)
        lay.addWidget(self.picture)
        lay.addWidget(self.body, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        self.edit_button = QPushButton("&Edit…")
        self.edit_button.setToolTip("Correct this card. Kept even when you import again.")
        self.edit_button.clicked.connect(self._edit)
        self.undo_button = QPushButton("Undo &correction")
        self.undo_button.clicked.connect(self._undo)
        self.back_button = QPushButton("Bring back")
        self.back_button.setToolTip("Ask this word in lessons again, where its schedule "
                                    "left off")
        self.back_button.clicked.connect(self._bring_back)
        actions = QHBoxLayout()
        actions.addWidget(self.edit_button)
        actions.addWidget(self.undo_button)
        actions.addWidget(self.back_button)
        actions.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.addWidget(scroll)
        outer.addLayout(actions)
        self.show_word(None)

    def show_word(self, vocab_id: int | None) -> None:
        self.vocab_id = vocab_id
        self.audio.stop()
        self.edit_button.setEnabled(vocab_id is not None)
        self.undo_button.hide()
        self.back_button.hide()
        if vocab_id is None:
            self.word.setText("")
            self.body.setText(f"<p style='color:{theme.colour('text_dim')}'>Select a word to "
                              "see where it came from.</p>")
            self.play.hide()
            self.picture.hide()
            self.unsure_mark.show_for(False)
            return
        v = self.conn.execute("SELECT * FROM study_vocab WHERE id=?", (vocab_id,)).fetchone()
        if v is None:
            self.show_word(None)
            return
        e = html.escape
        dim, warn = theme.colour("text_dim"), theme.colour("warning")
        self.word.setText(v["hu"])
        self.audio.load(json.loads(v["audio"]))
        self.unchecked = set(lessons.unsure(self.conn, self.audio.files))
        self.unsure_mark.show_for(False)
        self.play.setVisible(self.audio.has_audio())
        self.picture.hide()
        pix = self.pictures.picture(json.loads(v["images"]),
                                    lambda p, vid=vocab_id: self._late_picture(vid, p))
        if pix:
            self._set_picture(pix)

        parts = [f"<p><b>{e(v['en'])}</b>"
                 + (f" <span style='color:{dim}'>· {e(v['pos'])}</span>" if v["pos"] else "")
                 + "</p>"]
        if v["note"]:
            parts.append(f"<p><i>{e(v['note'])}</i></p>")
        meanings, _ = lessons.card_meanings(self.conn, v)
        meanings = [m for m in meanings if m.casefold() != v["en"].casefold()]
        if meanings:
            parts.append(f"<p>Also accepted: {e('; '.join(meanings))}</p>")
        variants = json.loads(v["hu_variants"])
        if variants:
            parts.append(f"<p>Other forms: {e(', '.join(variants))}</p>")
        if v["forms"]:
            parts.append(f"<p>Endings: {e(v['forms'])}</p>")
        examples = json.loads(v["examples"])
        if examples:
            parts.append("<p><b>Examples</b><br>" + "<br>".join(
                (f'<a href="play:{e(x["audio"])}" style="text-decoration:none">'
                 f'{icons.img("play", "accent", 14)}</a>&nbsp;'
                 + (unsure.link() if x.get("audio_unsure") else "") if x.get("audio") else "")
                + f"{e(x['hu'])}" + (f" <i style='color:{dim}'>— {e(x['en'])}</i>"
                                     if x.get("en") else "") for x in examples[:6]) + "</p>")
        sources = self.conn.execute(
            "SELECT deck, hu, en, swapped, anki_note_id FROM vocab_sources WHERE vocab_id=? "
            "OR vocab_id IN (SELECT member FROM card_links WHERE card=?) ORDER BY deck",
            (vocab_id, vocab_id)).fetchall()
        source_lines = []
        for source in sources:
            name = source["deck"]
            if name == deck.DECK and source["anki_note_id"] < 0:
                name = APP_NAME
            line = f"{e(name)}: {e(source['hu'])} = {e(source['en'])}"
            if source["swapped"]:
                line += f" <span style='color:{dim}'>(English on the front there)</span>"
            source_lines.append(line)
        parts.append("<p><b>From</b><br>" + "<br>".join(source_lines) + "</p>")
        for name, hu, en, note in self.conn.execute(
                "SELECT v.deck, v.hu, v.en, v.note FROM card_links l JOIN vocab v ON v.id=l.member "
                "JOIN vocab_overrides o ON v.deck=o.deck AND v.key=o.key "
                "WHERE l.card=? AND o.source='user'", (vocab_id,)):
            parts.append(f"<p>Your edit in {e(name)}<br>{e(hu)} — {e(en)}<br>{e(note)}</p>")
        fixed = corrections.get(self.conn, v["deck"], v["key"])
        if corrections.corrected(fixed):
            who = {"user": "you", "by-hand": "DAHungarianTutor's fixes for this deck"}.get(
                fixed["source"], "the AI review you approved")
            what = [FIELD_NAMES.get(k, k) for k in corrections.corrected(fixed)]
            parts.append(f"<p style='color:{warn}'>Corrected by {who}: "
                         f"{e(', '.join(what))}</p>")
            self.undo_button.show()
        extra = [a for k in corrections.EXTRAS for a in (fixed or {}).get("fields", {}).get(k, [])]
        if extra:
            parts.append(f"<p style='color:{dim}'>Accepted by the AI grader: "
                         f"{e(', '.join(extra))}</p>")
        if self.conn.execute("SELECT 1 FROM items WHERE kind='vocab' AND ref_id=? AND "
                             "suspended=1", (vocab_id,)).fetchone():
            parts.append(f"<p style='color:{warn}'>Taken out of your lessons in Flagged "
                         "items. Bring back asks it again.</p>")
            self.back_button.show()
        elif self.conn.execute("SELECT 1 FROM flags WHERE vocab_id=? AND resolution IS NULL",
                               (vocab_id,)).fetchone():
            parts.append(f"<p style='color:{warn}'>Flagged: held back from your lessons "
                         "until you decide in Flagged items.</p>")
        choice = {k: shown_deck_names(val) for k, val in json.loads(v["choice"]).items()}
        if choice:
            parts.append(f"<p style='color:{dim}'>" + "<br>".join(
                f"{e(CHOICE_NAMES.get(k, k))}: {e(val)}"
                for k, val in choice.items())
                + "</p>")
        self.body.setText("".join(parts))

    def _edit(self) -> None:
        if self.vocab_id is None:
            return
        v = self.conn.execute("SELECT * FROM vocab WHERE id=?", (self.vocab_id,)).fetchone()
        dialog = EditWordDialog(v, self)
        if dialog.exec():
            try:
                with db.transaction(self.conn):
                    corrections.set_fields(self.conn, self.vocab_id, dialog.values(), "user")
            except sqlite3.OperationalError:
                return
            self.changed.emit(self.vocab_id)

    def _undo(self) -> None:
        if self.vocab_id is None:
            return
        try:
            with db.transaction(self.conn):
                corrections.undo(self.conn, self.vocab_id)
        except sqlite3.OperationalError:
            return
        self.changed.emit(self.vocab_id)

    def _bring_back(self) -> None:
        if self.vocab_id is None:
            return
        try:
            review.bring_back(self.conn, self.vocab_id)
        except sqlite3.OperationalError:
            return
        self.changed.emit(self.vocab_id)

    def _late_picture(self, vocab_id: int, pix: QPixmap) -> None:
        if vocab_id == self.vocab_id:
            self._set_picture(pix)

    def _set_picture(self, pix: QPixmap) -> None:
        self.picture.setPixmap(pix.scaledToHeight(120, Qt.TransformationMode.SmoothTransformation))
        self.picture.show()


class WordTable(QTableView):
    def sizeHintForRow(self, row: int) -> int:
        height = super().sizeHintForRow(row)
        # With Windows fonts the delegate can allow less than the line height of
        # wrapped text. Keep room for the cell margins and each line of the text.
        metrics = self.fontMetrics()
        wrap = int(Qt.TextFlag.TextWordWrap)
        for col in range(1, len(COLUMNS)):
            text = self.model().index(row, col).data()
            width = self.columnWidth(col) - 8
            if text and width > 0 and metrics.horizontalAdvance(text) > width:
                rect = metrics.boundingRect(0, 0, width, 10_000, wrap, text)
                height = max(height, rect.height() + 4)
        return height


class WordListWindow(QWidget):
    changed = Signal()

    def __init__(self, conn: sqlite3.Connection, pictures: PictureFetcher):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: words")
        self.resize(1100, 680)
        self.conn = conn
        self.model = WordModel(conn)
        # Ticking Known (one box, or hundreds of rows at once) recounts once, straight after.
        self._recount = QTimer(self, singleShot=True, interval=0)
        self._recount.timeout.connect(lambda: (self._count(), self.changed.emit()))
        self.model.known_changed.connect(lambda *_: self._recount.start())
        self.model.busy.connect(self._busy)
        self.proxy = WordFilter()
        self.proxy.setSourceModel(self.model)

        self.search = QLineEdit(placeholderText="Search both languages (accents optional)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda t: self.proxy.set(text=t) or self._count())
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.filter.currentTextChanged.connect(lambda m: self.proxy.set(mode=m) or self._count())
        # Each deck apart: one deck's words, and a deck you imported can be removed again.
        self.decks = QComboBox()
        self.decks.currentIndexChanged.connect(self._deck_chosen)
        self.remove = QPushButton("&Remove this deck…")
        self.remove.setToolTip("Take this deck you imported out of your word list (a copy "
                               "of the word list is kept first)")
        self.remove.clicked.connect(self._remove_deck)
        self.remove.setEnabled(False)
        self.remover: QProcess | None = None
        self.mark = QPushButton("Mark selected &Known")
        self.mark.setToolTip("Known: never asked again, and free for the exercises to use")
        self.mark.clicked.connect(lambda: self._mark(True))
        # Not "Not known": the filter beside it has an entry of that name.
        self.unmark = QPushButton("&Unmark selected")
        self.unmark.setToolTip("Take Known off the selected words: they're asked again")
        self.unmark.clicked.connect(lambda: self._mark(False))
        # A word in several decks is one card in lessons, and one row here; ticked, a row
        # for each deck's copy of it, to compare what each deck says.
        self.copies = QCheckBox("Show &all copies")
        self.copies.setToolTip("A word that is in several decks is one card. Tick this to "
                               "see each deck's copy of it as a row of its own.")
        self.copies.toggled.connect(self._show_copies)
        self.counter = QLabel(objectName="dim")
        self.counter.setWordWrap(True)

        self.table = WordTable()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().hide()
        # A long meaning or status wraps onto another line, never cut off with "…". Only
        # the rows on screen are fitted to their text, as they come into view: fitting
        # every row (ResizeToContents) measures thousands of words after each sort,
        # filter, tick or resize, and the window stops answering for seconds.
        self.table.setWordWrap(True)
        self._fit = QTimer(self, singleShot=True, interval=0)
        self._fit.timeout.connect(self._fit_rows)
        for signal in (self.table.verticalScrollBar().valueChanged,
                       self.table.verticalScrollBar().rangeChanged,
                       self.proxy.layoutChanged, self.proxy.modelReset,
                       self.proxy.rowsInserted, self.proxy.rowsRemoved,
                       self.proxy.dataChanged):
            signal.connect(lambda *_: self._fit.start())
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        # Status and Deck wrap (several words each); English takes the rest of the room.
        for col, width in ((0, 84), (1, 150), (3, 90), (4, 150)):   # room for a sort arrow
            self.table.setColumnWidth(col, width)
        header.sectionResized.connect(lambda *_: self._fit.start())
        self.table.selectionModel().currentRowChanged.connect(self._selected)

        self.detail = WordDetail(conn, pictures)
        self.detail.changed.connect(lambda _vid: (self.refresh(), self.changed.emit()))
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        query = QHBoxLayout()
        query.addWidget(self.search, 1)
        query.addWidget(self.filter)
        self.deck_bar = QHBoxLayout()
        self.deck_bar.addWidget(self.decks, 1)
        self.deck_bar.addWidget(self.copies)
        self.deck_bar.addWidget(self.remove)
        self.bar = QHBoxLayout()
        self.bar.addLayout(query, 1)
        self.bar.addLayout(self.deck_bar)
        # Keep the selection commands beside the count. The search hint needs
        # the remaining width of the top row on a laptop display.
        selection = QHBoxLayout()
        selection.addWidget(self.counter, 1)
        selection.addWidget(self.mark)
        selection.addWidget(self.unmark)
        lay = QVBoxLayout(self)
        lay.addLayout(self.bar)
        lay.addWidget(split, 1)
        lay.addLayout(selection)

    def _fit_rows(self) -> None:
        """The rows on screen as tall as their text. Fitting can change how many fit on
        screen, so it goes again until that stops changing (at most a few times)."""
        table, last = self.table, self.proxy.rowCount() - 1
        if last < 0:
            return
        bottom = None
        for _ in range(4):
            top = max(table.rowAt(0), 0)
            end = table.rowAt(table.viewport().height() - 1)
            end = last if end < 0 else end
            if end == bottom:
                return
            bottom = end
            for row in range(top, end + 1):
                table.resizeRowToContents(row)

    def _arrange_bar(self) -> None:
        hint = self.search.fontMetrics().horizontalAdvance(self.search.placeholderText())
        needed = hint + self.filter.sizeHint().width() + self.deck_bar.sizeHint().width()
        # Allow for spacing, the search field's inset and the outside margins.
        direction = QBoxLayout.Direction
        self.bar.setDirection(direction.TopToBottom if self.width() < needed + 72
                              else direction.LeftToRight)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange_bar()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._arrange_bar()
        self._fit.start()

    def closeEvent(self, event) -> None:
        """Closed: the words go (tens of MB with every add-on imported, in an app left in
        the tray all day). Opening it again reads them afresh (refresh), and the search,
        deck and sort chosen are kept."""
        super().closeEvent(event)
        self.detail.show_word(None)
        self.model.clear()

    def refresh(self) -> None:
        current = self.detail.vocab_id
        self.model.reload()
        self._fill_decks()
        self._count()
        self.detail.show_word(current)

    def _fill_decks(self) -> None:
        chosen = self.decks.currentData() or ""
        self.decks.blockSignals(True)
        self.decks.clear()
        self.decks.addItem(ALL_DECKS, "")
        for name, count in decks.listed(self.conn):
            self.decks.addItem(f"{deck_label(name)} ({count:,})", name)
        at = self.decks.findData(chosen)
        self.decks.setCurrentIndex(at if at >= 0 else 0)
        self.decks.blockSignals(False)
        # As wide as the longest word of any deck's name: a name wraps, a word is never
        # cut off ("DAHu…"). Measured in the stylesheet's font, which a table only has once
        # it is polished (before it is first shown it has the plain default).
        self.table.ensurePolished()
        metrics = self.table.fontMetrics()
        words = [w for name, _ in decks.listed(self.conn) for w in deck_label(name).split()]
        width = max([metrics.horizontalAdvance(w) for w in words] or [0]) + 24
        self.table.setColumnWidth(5, min(max(width, 80), 260))
        self._deck_chosen()

    def _show_copies(self, on: bool) -> None:
        self.model.copies = on
        self.refresh()

    def _deck_chosen(self, *_) -> None:
        name = self.decks.currentData() or ""
        self.proxy.set(deck=name)
        self.remove.setEnabled(bool(name) and name != db.OUR_DECK and self.remover is None)
        self._count()

    def _remove_deck(self) -> None:
        name = self.decks.currentData() or ""
        if not name or name == db.OUR_DECK or self.remover is not None:
            return
        # A card only this deck has: its other copies, if any, are this deck's own (a verb
        # kept apart from its noun), and go with it.
        only = [r for r in self.model.cards()
                if r["deck"] == name and not set(r["contributors"]) - {name}]
        studied = sum(1 for r in only if r["known"] or r["due"])
        mine = ((" You have studied it." if len(only) == 1 else
                 f" You have studied {studied:,} of those words.") if studied else "")
        lose = "1 word" if len(only) == 1 else f"{len(only):,} words"
        answer = QMessageBox.question(
            self, "DAHungarianTutor: remove a deck",
            f"Remove “{deck_label(name)}”? You will lose {lose} found only in "
            f"this deck and their progress.{mine} Shared words keep their progress. "
            "This deck's recordings and pictures go with it, and your edits of the words "
            "found only in it."
            "\n\nA copy of your word list is put in the backups folder first, and you can "
            "import the deck again later.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        # In a worker process, as an import is: the window never waits on the disk.
        self.remover = QProcess(self)
        workers.configure(self.remover, sys.executable,
                          ["-I", "-m", "dateacher", "remove-deck", name])
        self.remover.finished.connect(lambda code, _status: self._removed(name, code))
        self.remover.errorOccurred.connect(
            lambda error: self._removed(name, 1)
            if error == QProcess.ProcessError.FailedToStart else None)
        self.remove.setEnabled(False)
        self.counter.setText(f"Removing {deck_label(name)}…")
        self.remover.start()

    def _removed(self, name: str, code: int) -> None:
        if self.remover is None:
            return
        self.remover = None
        self.refresh()
        self.changed.emit()
        self.counter.setText(
            f"{deck_label(name)} was removed. A copy of your word list from before is in the "
            "backups folder." if code == 0 else
            f"{deck_label(name)} couldn't be removed (is an import running?). Nothing changed.")

    def _count(self) -> None:
        rows = self.model.rows
        cards = self.model.cards()
        known = sum(1 for r in cards if r["known"])
        learning = sum(1 for r in cards if r["status"].startswith("Learning"))
        shown = (f"Showing {self.proxy.rowCount():,} of {len(rows):,} copies "
                 f"({len(cards):,} words)" if self.model.copies
                 else f"Showing {self.proxy.rowCount():,} of {len(rows):,}")
        self.counter.setText(f"{shown} · {known:,} known · {learning:,} learning · "
                             "tick Known for words you'll never forget")

    def _selected(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if current.isValid():
            r = self.proxy.data(current, Qt.ItemDataRole.UserRole)
            self.detail.show_word(r["card"])      # a copy: the card it is part of

    def _mark(self, known: bool) -> None:
        rows = sorted({self.proxy.mapToSource(i).row()
                       for i in self.table.selectionModel().selectedRows()})
        if rows and not self.model.set_known(rows, known):
            self._busy()

    def _busy(self) -> None:
        self.counter.setText("The word list is busy (an import is running); try again shortly.")
