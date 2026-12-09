# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stories and dialogues: read and listen to a whole text, at the speed you choose,
with its translation and the word-by-word line; click a sentence (or Enter on it) to
hear just it. They come with a course you bought; conversation practice with the AI is
another window (conversation_window.py).

The texts are a tree: course › story › chapter (a story's chapters are grouped when
their titles share a name before " – "). Each sentence is drawn as a small block, the
Hungarian in full colour with its translation dimmed under it.

As in the book's own reader (Kotobee), the parts of words the book explains are links:
a click shows its note in a small box under the word, and the "*" after a sentence
shows the sentence word by word and in English."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections import Counter

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

from ..courses.progress import COVERAGE_GATE, is_heading
from . import icons, theme
from .media import AudioPlayer
from .plain_text import ROW_COPY
from .recorder import RecordControls, Recorder

RATES = [("Slower (0.75×)", 0.75), ("Normal", 1.0)]
SPEEDS = {"slow": "Slow", "medium": "Medium", "normal": "Normal"}

TEXT_ID = Qt.ItemDataRole.UserRole          # on a text's row in the tree
GROUP = Qt.ItemDataRole.UserRole + 1        # on a course's or story's row: its name
READY = Qt.ItemDataRole.UserRole + 2        # on a text's row: it's in the lessons
SPANS = Qt.ItemDataRole.UserRole            # on a sentence: {speed: [start, end]}
BLOCK = Qt.ItemDataRole.UserRole + 1        # on a sentence: the html the delegate draws
NOTES = Qt.ItemDataRole.UserRole + 3        # on a sentence: {link: the note's html}
SENTENCE_LINK = "s"                         # the book's "*": the sentence's translation

_CHAPTER = re.compile(r"(.+?)\s+[–—-]\s+(.+)$")     # "A Sziget – 2. fejezet"


def split_title(title: str) -> tuple[str, str]:
    """(story, chapter) for a chapter's title, else ("", title)."""
    m = _CHAPTER.match(title)
    return (m.group(1), m.group(2)) if m else ("", title)


def in_lessons(coverage: float | None) -> bool:
    """Whether a text this well known is in the lessons (its row shows a tick)."""
    return coverage is not None and coverage >= COVERAGE_GATE


def known_label(coverage: float | None) -> tuple[str, str]:
    """(the short label beside a text, its longer explanation)."""
    if coverage is None:
        return "–", "Not checked yet: it is checked a few minutes after the app starts."
    words = (f"You know {coverage:.0%} of its words (little words like a, és and nem "
             f"aren't counted).")
    if in_lessons(coverage):
        return f"{coverage:.0%}", f"In your lessons. {words}"
    return f"{coverage:.0%}", f"{words} It joins your lessons at {COVERAGE_GATE:.0%}."


def _field(s: sqlite3.Row | dict, key: str, default=""):
    try:
        return s[key]
    except (IndexError, KeyError):
        return default


def _glosses(s: sqlite3.Row | dict) -> list[dict]:
    try:
        return [g for g in json.loads(_field(s, "glosses", "[]") or "[]")
                if isinstance(g, dict)]
    except ValueError:
        return []


def _note_html(g: dict) -> str:
    """One of the book's notes as it shows it: the affix underlined, the meanings in
    italics. Notes imported before the formatting was kept: the first line underlined."""
    rich = g.get("html")
    if isinstance(rich, str) and rich and "<" not in re.sub(r"</?[uib]>|<br>", "", rich):
        return rich
    lines = [html.escape(line) for line in str(g.get("note", "")).splitlines() if line]
    if lines and g.get("kind") in ("suffix", "prefix"):
        lines[0] = f"<u>{lines[0]}</u>"
    return "<br>".join(lines)


def _parts(s: sqlite3.Row | dict) -> list[tuple[int, int, str]]:
    """The parts of the Hungarian the book explains, in order: (start, end, link). A
    part can carry several notes (its affixes); they share one link."""
    hu = s["hu"]
    seen: dict[tuple[int, int], None] = {}
    for g in _glosses(s):
        try:
            start, end = int(g["start"]), int(g["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= start < end <= len(hu):
            seen.setdefault((start, end), None)
    out, last = [], 0
    for start, end in sorted(seen):
        if start >= last:                     # never one part inside another
            out.append((start, end, f"g{start}-{end}"))
            last = end
    return out


def sentence_notes(s: sqlite3.Row | dict) -> dict[str, str]:
    """{link: the html its box shows} for a sentence's parts and its "*"."""
    c = theme.colour
    notes: dict[str, list[str]] = {}
    links = {link for _start, _end, link in _parts(s)}
    for g in _glosses(s):
        link = f"g{g.get('start')}-{g.get('end')}"
        note = _note_html(g)
        if note and link in links:
            notes.setdefault(link, []).append(note)
    out = {link: "".join(f'<p style="margin:0 0 8px 0">{n}</p>' for n in parts)
           for link, parts in notes.items()}
    literal, en = _field(s, "literal"), _field(s, "en")
    if literal or en:
        lines = [f'<p style="margin:0 0 8px 0; color:{c("text_bright")}">'
                 f'{html.escape(s["hu"])}</p>']
        if literal and literal != en:
            lines.append(f'<p style="margin:0 0 8px 0"><i>{html.escape(literal)}</i></p>')
        if en:
            lines.append(f'<p style="margin:0">{html.escape(en)}</p>')
        out[SENTENCE_LINK] = "".join(lines)
    return out


def link_style(colour: str) -> str:
    return f"color:{colour}; text-decoration:none"


def _linked_hu(s: sqlite3.Row | dict, notes: dict[str, str]) -> str:
    """The Hungarian, escaped, with the parts that have a note as links."""
    hu, out, at = s["hu"], [], 0
    style = link_style(theme.colour("accent"))
    for start, end, link in _parts(s):
        if link not in notes:
            continue
        out.append(html.escape(hu[at:start]))
        out.append(f'<a href="{link}" style="{style}">{html.escape(hu[start:end])}</a>')
        at = end
    out.append(html.escape(hu[at:]))
    if SENTENCE_LINK in notes:
        out.append(f'&nbsp;<a href="{SENTENCE_LINK}" style="{style}; font-weight:600">*</a>')
    return "".join(out)


def sentence_html(s: sqlite3.Row | dict, kind: str, english: bool, literal: bool) -> str:
    """A sentence as the block the list draws: speaker and Hungarian, then the
    word-by-word line and the translation, dimmed. A heading is bold; a dialogue's
    introduction (no speaker) is in italics. The parts the book explains are links,
    and so is the "*" after it (sentence_notes)."""
    c = theme.colour
    hu = _linked_hu(s, sentence_notes(s))
    if s["speaker"]:
        hu = f'<span style="color:{c("accent")}; font-weight:600">' \
             f'{html.escape(s["speaker"])}</span>&nbsp;&nbsp;{hu}'
    if is_heading(s["hu"]) and not s["speaker"]:
        style = f"color:{c('text_heading')}; font-weight:600"
    elif kind == "conversation" and not s["speaker"]:
        style = f"color:{c('text')}; font-style:italic"
    else:
        style = f"color:{c('text_bright')}"
    parts = [f'<p style="margin:0; {style}">{hu}</p>']
    if literal and s["literal"] and s["literal"] != s["en"]:
        parts.append(f'<p style="margin:0; margin-top:3px; color:{c("text_dim")}; '
                     f'font-style:italic">{html.escape(s["literal"])}</p>')
    if english and s["en"]:
        parts.append(f'<p style="margin:0; margin-top:3px; color:{c("text_dim")}">'
                     f'{html.escape(s["en"])}</p>')
    return "".join(parts)


class SentenceDelegate(QStyledItemDelegate):
    """Draws a sentence's html with room around it and a line under it; the item's
    height follows the text, wrapped to the list's width. The link under the mouse
    is shaded, so where one part of a word ends and the next begins shows."""
    PAD_X, PAD_Y = 12, 9

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hover: tuple[int, str] | None = None        # (row, link)

    def _html(self, index) -> str:
        block = index.data(BLOCK) or ""
        if self.hover and self.hover[0] == index.row():
            link = self.hover[1]
            block = block.replace(
                f'<a href="{link}" style="',
                f'<a href="{link}" style="background-color:{theme.colour("text_selection")}; ')
        return block

    def _document(self, option: QStyleOptionViewItem, index, width: int) -> QTextDocument:
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        font = QFont(option.font)          # a little larger than the window's text
        if font.pixelSize() > 0:
            font.setPixelSize(round(font.pixelSize() * 1.1))
        else:
            font.setPointSizeF(font.pointSizeF() * 1.1)
        doc.setDefaultFont(font)
        doc.setHtml(self._html(index))
        doc.setTextWidth(max(width, 80))
        return doc

    def _option(self, view: QListWidget) -> QStyleOptionViewItem:
        option = QStyleOptionViewItem()
        option.font = view.font()
        option.widget = view
        return option

    def link_at(self, view: QListWidget, pos: QPoint) -> tuple[int, str, int]:
        """(row, link, the bottom of its line) at a point of the list's viewport;
        (-1, "", 0) where there's no link."""
        index = view.indexAt(pos)
        if not index.isValid():
            return -1, "", 0
        option = self._option(view)
        doc = self._document(option, index, self._width(option))
        rect = view.visualRect(index)
        local = QPointF(pos.x() - rect.left() - self.PAD_X, pos.y() - rect.top() - self.PAD_Y)
        layout = doc.documentLayout()
        link = layout.anchorAt(local)
        if not link:
            return -1, "", 0
        where = layout.hitTest(local, Qt.HitTestAccuracy.FuzzyHit)
        block = doc.findBlock(max(where, 0))
        bottom = local.y() + 8
        if block.isValid() and block.layout() is not None:
            line = block.layout().lineForTextPosition(max(where, 0) - block.position())
            if line.isValid():
                bottom = layout.blockBoundingRect(block).top() + line.y() + line.height()
        return index.row(), link, int(rect.top() + self.PAD_Y + bottom)

    def _width(self, option: QStyleOptionViewItem) -> int:
        """The text's width: always leaving room for the scroll bar, so a line's height
        doesn't change when the bar comes or goes (that left lines overlapping)."""
        view = option.widget
        if view is None:
            return option.rect.width() - 2 * self.PAD_X
        total = view.viewport().width()
        bar = view.verticalScrollBar()
        if not bar.isVisible():
            total -= bar.sizeHint().width()
        return total - 2 * self.PAD_X

    def sizeHint(self, option, index) -> QSize:
        width = self._width(option)
        doc = self._document(option, index, width)
        return QSize(width + 2 * self.PAD_X, int(doc.size().height()) + 2 * self.PAD_Y)

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        rect = option.rect
        doc = self._document(option, index, self._width(option))
        painter.save()
        painter.translate(rect.left() + self.PAD_X, rect.top() + self.PAD_Y)
        doc.drawContents(painter)
        painter.restore()
        painter.save()
        painter.setPen(QColor(theme.colour("border")))
        painter.drawLine(rect.left() + self.PAD_X, rect.bottom(),
                         rect.right() - self.PAD_X, rect.bottom())
        painter.restore()


class NoteBox(QFrame):
    """A note from the book, in a small box under the word it explains, as the
    book's own reader shows it. Inside the list, so it scrolls with its word; Esc, the
    × or a click on the text elsewhere closes it. Its text can be selected and copied."""
    MAX_WIDTH = 420

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("noteBox")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAutoFillBackground(True)
        self.link: tuple[int, str] | None = None
        self.body = QLabel()
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.body.setAccessibleName("The book's note")
        self.close_button = QToolButton()
        self.close_button.setText("×")
        self.close_button.setAccessibleName("Close the note")
        self.close_button.setAutoRaise(True)
        self.close_button.clicked.connect(self.dismiss)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 6, 10)
        lay.setSpacing(6)
        lay.addWidget(self.body, 1)
        lay.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()

    def dismiss(self) -> None:
        self.link = None
        self.hide()

    def show_note(self, note: str, link: tuple[int, str], x: int, below: int,
                  above: int) -> None:
        """Under the line ending at `below` (viewport pixels), or over the one starting
        at `above` when there's no room under it."""
        c = theme.colour
        self.setStyleSheet(
            f"#noteBox {{ background:{c('panel')}; border:1px solid {c('control_border')}; "
            f"border-radius:8px; }} "
            f"#noteBox QLabel {{ color:{c('text')}; background:transparent; }}")
        area = self.parentWidget()
        width = min(self.MAX_WIDTH, max(area.width() - 16, 120))
        self.link = link
        self.body.setText(note)
        self.setFixedWidth(width)
        self.body.setFixedWidth(width - 12 - 6 - 6 - self.close_button.sizeHint().width())
        self.adjustSize()
        height = self.sizeHint().height()
        self.setFixedHeight(height)
        left = min(max(x - 24, 8), max(area.width() - width - 8, 8))
        top = below + 4
        if top + height > area.height() and above - height - 4 >= 0:
            top = above - height - 4
        self.move(left, top)
        self.show()
        self.raise_()


class CourseWindow(QWidget):
    def __init__(self, conn: sqlite3.Connection):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: stories and dialogues")
        self.resize(1000, 660)
        self.conn = conn
        self.audio = AudioPlayer(self)
        self.text: sqlite3.Row | None = None
        self.has_notes = (False, False)    # the open text's: word notes, sentence "*"s
        self.opened: set[str] = set()      # story groups the learner opened
        self.closed: set[str] = set()      # courses the learner closed

        self.texts = QTreeWidget(objectName="courseTexts")
        self.texts.setColumnCount(2)
        self.texts.setHeaderLabels(["Text", "Known"])
        self.texts.setUniformRowHeights(True)
        self.texts.setIndentation(16)
        self.texts.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        head = self.texts.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.texts.headerItem().setToolTip(
            1, f"How many of a text's words you know, leaving out little words like a, "
               f"és and nem. A text joins your lessons at {COVERAGE_GATE:.0%}.")
        self.texts.currentItemChanged.connect(lambda item, _old: self._open(item))
        self.texts.itemClicked.connect(self._toggle)
        self.texts.itemExpanded.connect(lambda i: self._remember(i, True))
        self.texts.itemCollapsed.connect(lambda i: self._remember(i, False))

        self.title = QLabel("Choose a story or dialogue.", objectName="courseTitle")
        self.title.setWordWrap(True)
        self.status = QLabel("", objectName="dim")
        self.status.setWordWrap(True)
        self.play = QPushButton("&Play all")
        icons.set_icon(self.play, "play")
        self.play.setToolTip("Play the whole text (Alt+P)")
        self.play.clicked.connect(self._play_all)
        self.stop = QPushButton("&Stop")
        icons.set_icon(self.stop, "stop")
        self.stop.setToolTip("Stop playing (Alt+S or Esc)")
        self.stop.clicked.connect(self.audio.stop)
        self.speed = QComboBox()
        self.speed.setToolTip("How fast the recording is spoken")
        self.speed.currentIndexChanged.connect(lambda _i: self._rate())
        self.english = QCheckBox("&Translation")
        self.english.setChecked(True)
        self.literal = QCheckBox("&Word by word")
        for box in (self.english, self.literal):
            box.toggled.connect(lambda _on: self._fill())
        self.hint = QLabel(objectName="dim")
        self.hint.setTextFormat(Qt.TextFormat.RichText)      # for the microphone's icon
        self.hint.setWordWrap(True)
        self._hint()
        self.recorder = Recorder(self)
        self.recording = RecordControls(self.recorder, before=self.audio.stop)
        self.sentences = QListWidget(objectName="courseSentences")
        self.sentences.setItemDelegate(SentenceDelegate(self.sentences))
        self.sentences.setResizeMode(QListView.ResizeMode.Adjust)
        self.sentences.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.sentences.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sentences.itemClicked.connect(self._play_sentence)
        # From the keyboard too: Enter or Space on the current sentence.
        self.sentences.installEventFilter(self)
        # The book's notes: its links are found under the mouse (a list draws its rows,
        # so they aren't widgets that could take the click themselves).
        self.sentences.viewport().setMouseTracking(True)
        self.sentences.viewport().installEventFilter(self)
        self.note = NoteBox(self.sentences.viewport())
        self._pressed: tuple[int, str] | None = None
        self.empty = QLabel(
            "No stories yet. They come with a course you bought from Catch Budapest: put "
            "its zip, as downloaded, in your add-ons folder and import it in Settings › "
            "Add-ons (DAHungarianTutor's menu › Add-ons…).", objectName="dim")
        self.empty.setWordWrap(True)

        self.audio_controls = QWidget()
        audio = QHBoxLayout(self.audio_controls)
        audio.setContentsMargins(0, 0, 0, 0)
        for w in (self.play, self.stop, self.speed, self.recording):
            audio.addWidget(w)
        controls = QHBoxLayout()
        controls.addWidget(self.audio_controls)
        controls.addStretch(1)
        controls.addWidget(self.english)
        controls.addWidget(self.literal)
        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(10, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(self.title)
        lay.addWidget(self.status)
        lay.addLayout(controls)
        lay.addWidget(self.sentences, 1)
        lay.addWidget(self.hint)
        split = QSplitter()
        split.addWidget(self.texts)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        self.texts.setMinimumWidth(250)
        split.setSizes([330, 670])
        outer = QVBoxLayout(self)
        outer.addWidget(self.empty)
        outer.addWidget(split, 1)
        self._show_controls(False)

    # -- the tree of texts ---------------------------------------------------------

    def refresh(self) -> None:
        current = self.text["id"] if self.text is not None else None
        self.texts.blockSignals(True)
        self.texts.clear()
        rows = self.conn.execute("SELECT * FROM texts ORDER BY course, ord").fetchall()
        self.empty.setVisible(not rows)
        bold = QFont(self.texts.font())
        bold.setWeight(QFont.Weight.DemiBold)
        select = None
        courses: dict[str, list[sqlite3.Row]] = {}
        for t in rows:
            courses.setdefault(t["course"], []).append(t)
        for course, texts in courses.items():
            top = self._group(self.texts, course, f"course:{course}")
            top.setFont(0, bold)
            ready = sum(1 for t in texts if in_lessons(t["coverage"]))
            top.setToolTip(0, f"{ready} of its {len(texts)} texts are in your lessons.")
            stories = Counter(split_title(t["title"])[0] for t in texts)
            groups: dict[str, QTreeWidgetItem] = {}
            for t in texts:
                story, chapter = split_title(t["title"])
                parent, label = top, t["title"]
                if story and stories[story] > 1:
                    key = f"story:{course}:{story}"
                    if story not in groups:
                        groups[story] = self._group(top, story, key)
                    parent, label = groups[story], chapter
                short, long = known_label(t["coverage"])
                item = QTreeWidgetItem(parent, [label, short])
                item.setData(0, TEXT_ID, t["id"])
                item.setToolTip(0, t["title"])
                item.setToolTip(1, long)
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight
                                      | Qt.AlignmentFlag.AlignVCenter)
                item.setData(1, READY, in_lessons(t["coverage"]))
                self._mark_ready(item)
                if t["id"] == current:
                    select = item
            top.setFirstColumnSpanned(True)        # a name, never cut short by the % column
            top.setExpanded(f"course:{course}" not in self.closed)
            for group in groups.values():
                group.setFirstColumnSpanned(True)
                group.setExpanded(group.data(0, GROUP) in self.opened)
        self.texts.blockSignals(False)
        if select is not None:
            self.texts.setCurrentItem(select)
            self._status(self.conn.execute("SELECT * FROM texts WHERE id=?",
                                           (current,)).fetchone())

    @staticmethod
    def _mark_ready(item: QTreeWidgetItem) -> None:
        """A text in the lessons: its share in the success colour, after a tick."""
        ready = bool(item.data(1, READY))
        item.setIcon(1, icons.icon("check") if ready else QIcon())
        item.setForeground(1, QColor(theme.colour("success" if ready else "text_dim")))

    def _hint(self) -> None:
        audio = bool(self.text is not None and json.loads(self.text["audio"]))
        notes, stars = self.has_notes      # worked out when the text opened (_open)
        parts = []
        if notes:
            parts.append("Click a coloured part of a word for the book's note on it, "
                         "or the * after a sentence for it word by word and in English.")
        elif stars:
            parts.append("Click the * after a sentence for it word by word and in English.")
        if audio:
            parts.append(
                "Click a sentence, or press Enter or Space on it, to hear it. "
                f"{icons.img('mic', 'text_dim', 14)} (Ctrl+R) records you saying it, to "
                "compare (it stays on this computer).")
        self.hint.setText(" ".join(parts))
        self.hint.setVisible(bool(parts))

    def redraw_icons(self) -> None:
        """A theme change (icons.refresh): the ticks and the hint's icon again."""
        self._hint()
        found = QTreeWidgetItemIterator(self.texts)
        while found.value():
            if found.value().data(0, TEXT_ID) is not None:
                self._mark_ready(found.value())
            found += 1

    def _group(self, parent, name: str, key: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [name, ""])
        item.setData(0, GROUP, key)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)          # opens and closes; not a text
        return item

    def _toggle(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.data(0, TEXT_ID) is None:
            item.setExpanded(not item.isExpanded())

    def _remember(self, item: QTreeWidgetItem, opened: bool) -> None:
        """Keep what the learner opened and closed across a refresh: courses start
        open, stories closed."""
        key = item.data(0, GROUP) or ""
        if key.startswith("story:"):
            (self.opened.add if opened else self.opened.discard)(key)
        elif key.startswith("course:"):
            (self.closed.discard if opened else self.closed.add)(key)

    # -- the open text -------------------------------------------------------------

    def _show_controls(self, audio: bool) -> None:
        self.audio_controls.setVisible(audio)
        self._hint()
        for w in (self.english, self.literal):
            w.setVisible(self.text is not None)

    def _status(self, t: sqlite3.Row) -> None:
        recording = "" if json.loads(t["audio"]) else " No recording comes with this one."
        self.status.setText(known_label(t["coverage"])[1] + recording)

    def _open(self, item: QTreeWidgetItem | None) -> None:
        text_id = item.data(0, TEXT_ID) if item else None
        if text_id is None:
            return
        self.audio.stop()
        self.recording.reset()
        self.text = self.conn.execute("SELECT * FROM texts WHERE id=?", (text_id,)).fetchone()
        self.has_notes = tuple(bool(x) for x in self.conn.execute(
            "SELECT coalesce(max(glosses != '[]'), 0), coalesce(max(literal != '' OR "
            "en != ''), 0) FROM sentences WHERE text_id=?", (text_id,)).fetchone())
        audio = json.loads(self.text["audio"])
        self.speed.blockSignals(True)
        self.speed.clear()
        if len(audio) > 1:
            for key in ("slow", "medium", "normal"):
                if key in audio:
                    self.speed.addItem(SPEEDS[key], key)
        else:
            for label, rate in RATES:
                self.speed.addItem(label, rate)
            self.speed.setCurrentIndex(1)
        self.speed.blockSignals(False)
        self.play.setEnabled(bool(audio))
        self._show_controls(bool(audio))
        self.title.setText(self.text["title"])
        self._status(self.text)
        self._fill()

    def _fill(self) -> None:
        if self.text is None:
            return
        self.note.dismiss()
        self.sentences.itemDelegate().hover = None
        self.sentences.clear()
        kind = self.text["kind"]
        english, literal = self.english.isChecked(), self.literal.isChecked()
        for s in self.conn.execute("SELECT * FROM sentences WHERE text_id=? ORDER BY idx",
                                   (self.text["id"],)):
            lines = [(f"{s['speaker']}: " if s["speaker"] else "") + s["hu"]]
            if literal and s["literal"]:
                lines.append(s["literal"])
            if english and s["en"]:
                lines.append(s["en"])
            item = QListWidgetItem("\n".join(lines))       # for screen readers and copying
            item.setData(ROW_COPY, item.text())             # copied without the "*"
            item.setData(SPANS, json.loads(s["spans"]))
            item.setData(BLOCK, sentence_html(s, kind, english, literal))
            item.setData(NOTES, sentence_notes(s))
            self.sentences.addItem(item)
        self.sentences.scrollToTop()

    # -- playing -------------------------------------------------------------------

    def _choice(self) -> tuple[str, float]:
        """(the recording to play, its playback rate)."""
        audio = json.loads(self.text["audio"]) if self.text else {}
        data = self.speed.currentData()
        if isinstance(data, str):
            return data, 1.0
        return next(iter(audio), ""), float(data or 1.0)

    def _rate(self) -> None:
        self.audio.set_rate(self._choice()[1])

    def _play_all(self) -> None:
        speed, rate = self._choice()
        audio = json.loads(self.text["audio"]) if self.text else {}
        if speed in audio:
            self.audio.load([audio[speed]])
            self.audio.set_rate(rate)
            self.audio.play_next()

    def _play_sentence(self, item: QListWidgetItem) -> None:
        speed, rate = self._choice()
        audio = json.loads(self.text["audio"]) if self.text else {}
        span = (item.data(SPANS) or {}).get(speed)
        if speed in audio and span:
            self.audio.load([f"{audio[speed]}#{span[0]}-{span[1]}"])
            self.audio.set_rate(rate)
            self.audio.play_next()

    # -- the book's notes ----------------------------------------------------------

    def _hover(self, link: tuple[int, str] | None) -> None:
        delegate = self.sentences.itemDelegate()
        if delegate.hover == link:
            return
        rows = {r for r in (delegate.hover, link) if r}
        delegate.hover = link
        viewport = self.sentences.viewport()
        viewport.setCursor(Qt.CursorShape.PointingHandCursor if link
                           else Qt.CursorShape.ArrowCursor)
        for row, _link in rows:
            item = self.sentences.item(row)
            if item is not None:
                viewport.update(self.sentences.visualItemRect(item))

    def show_note(self, row: int, link: str, x: int, below: int) -> bool:
        """The note of a link in a row, in its box; False if it has none."""
        item = self.sentences.item(row)
        note = (item.data(NOTES) or {}).get(link) if item is not None else None
        if not note:
            return False
        above = self.sentences.visualItemRect(item).top() + SentenceDelegate.PAD_Y
        self.note.show_note(note, (row, link), x, below, above)
        return True

    def _viewport_event(self, event) -> bool:
        kind = event.type()
        delegate = self.sentences.itemDelegate()
        if kind == QEvent.Type.MouseMove:
            row, link, _bottom = delegate.link_at(self.sentences, event.position().toPoint())
            self._hover((row, link) if link else None)
        elif kind == QEvent.Type.Leave:
            self._hover(None)
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            row, link, _bottom = delegate.link_at(self.sentences, event.position().toPoint())
            if not link:
                self.note.dismiss()            # a click on the text: it's heard, as before
                return False
            self._pressed = (row, link)
            self.sentences.setCurrentRow(row)
            return True                        # a link's click isn't the sentence's
        elif kind == QEvent.Type.MouseButtonRelease and self._pressed is not None:
            pressed, self._pressed = self._pressed, None
            pos = event.position().toPoint()
            row, link, bottom = delegate.link_at(self.sentences, pos)
            if (row, link) == pressed:
                if self.note.isVisible() and self.note.link == pressed:
                    self.note.dismiss()        # clicked again: closed, as a toggle
                else:
                    self.show_note(row, link, pos.x(), bottom)
            return True
        return False

    def eventFilter(self, obj, event) -> bool:
        if obj is self.sentences.viewport():
            return self._viewport_event(event)
        if (obj is self.sentences and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and self.sentences.currentItem()):
            self._play_sentence(self.sentences.currentItem())
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        if (event.key() == Qt.Key.Key_R
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.recording.toggle()
        elif event.key() == Qt.Key.Key_Escape:
            if self.note.isVisible():
                self.note.dismiss()                # the note first, then the sound
            else:
                self.audio.stop()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.audio.stop()
        self.recording.reset()
        super().closeEvent(event)
