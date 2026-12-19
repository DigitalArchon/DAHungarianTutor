# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The small always-on-top lesson window (design doc §3.5).

Everything works from the keyboard:
  asking:    Enter submit · Tab hint · Ctrl+D I don't know · Esc snooze · Ctrl+Space play
             again · Ctrl+Shift+Space another speaker
             · Alt+A/E/I/O/U the accented vowels (again for the next: ó ö ő)
  checking:  Esc snooze (the grader's verdict is then dropped)
  answered:  Enter / Esc got it · N next (what's due first) · M more · E explain
             · F this seems wrong · K mark the word Known (K again: undo)
             · ↑ ↓ Page Up/Down scroll the explanation · Ctrl+Space play again
             · Ctrl+Shift+Space another speaker
  self-mark: Y yes, mine was right · X no
  any time:  Ctrl+R record yourself (again to stop), then hear yourself

A window that pops up by itself ignores keys for its first half second: what you
were typing elsewhere mustn't answer it, mark a word Known or ask the AI.

The window only shows things and reports keys; the controller (app.py)
grades, saves and decides what comes next.
"""

from __future__ import annotations

import html
import re
import time

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPixmap, QTextDocumentFragment
from PySide6.QtWidgets import (
    QAbstractSlider,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import lessons, sounds
from ..desktop import LESSON_TITLE
from . import icons, theme, unsure
from .accents import HUNGARIAN_LETTERS, LetterBar
from .recorder import RecordControls, Recorder

MARGIN = 24
LONG_PROMPT = 60      # characters: longer prompts use smaller type
TAG_MAX = 40
PICTURE = 84
DEEP_HEIGHT = 230     # the AI's explanation scrolls beyond this
SCROLL_LEAST = 80     # on a short screen the explanation scrolls in this, at least
KEY_GUARD = 0.5       # seconds a window that popped up by itself ignores keys
RESULT_ICON = 17      # pixels: the mark before the result line (in 16 px bold type)
_SLIDER = QAbstractSlider.SliderAction
SCROLL_KEYS = {Qt.Key.Key_Up: _SLIDER.SliderSingleStepSub,
               Qt.Key.Key_Down: _SLIDER.SliderSingleStepAdd,
               Qt.Key.Key_PageUp: _SLIDER.SliderPageStepSub,
               Qt.Key.Key_PageDown: _SLIDER.SliderPageStepAdd,
               Qt.Key.Key_Home: _SLIDER.SliderToMinimum,
               Qt.Key.Key_End: _SLIDER.SliderToMaximum}
__all__ = ["HUNGARIAN_LETTERS", "LessonWindow"]


class _KeyLine(QLabel):
    """The line of keys. It wraps between keys, never inside one: with a wider font
    (Fedora's) "[K] mark Known" came out as "[K] mark" over "Known"."""

    def setText(self, text: str) -> None:
        parts = re.split(r"( {2,})", text)
        super().setText("".join(p.replace(" ", "\u00a0") if p.startswith("[") else p
                                for p in parts))

    def text(self) -> str:
        return super().text().replace("\u00a0", " ")


class LessonWindow(QWidget):
    submitted = Signal(str)       # the typed answer
    typing_started = Signal()     # the first key in the answer: the answer's time starts
    snoozed = Signal()
    finished = Signal()           # "Got it"
    known = Signal()              # "Mark Known" -> mark the word Known
    unknown = Signal()            # "Undo Known" -> not Known after all
    flag_note = Signal(str)       # what seems wrong, said after flagging
    flagged = Signal()
    replay = Signal()
    another_speaker = Signal()    # the same words from someone else
    play_example = Signal(str)    # an example's recording (its media name), from More
    speaker_chosen = Signal(str)  # that one (a media name, or "voice:" and a voice to make)
    voice_offer_answered = Signal(str)   # make one of NanoGPT's voices? yes | always | no
    self_marked = Signal(bool)    # the grader didn't answer: the learner says right/wrong
    retry_save = Signal()         # saving the answer failed (the database was busy): again
    recording_started = Signal()  # the learner records themselves: stop other sound
    dont_know = Signal()          # show the answer (counts as missed) and explain it
    explain_requested = Signal()  # the AI's fuller explanation, after answering
    ask_requested = Signal()      # a question about the card, in a short chat with the AI
    next_requested = Signal()     # another lesson now (what's owed first)
    lesson_requested = Signal()   # the grammar lesson its card names, opened now

    def __init__(self, position: str = "bottom-right"):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(LESSON_TITLE)       # KDE's helper script finds it by this
        self._position = position
        self.user_pos: QPoint | None = None     # where the learner dragged it, if they did
        self._dragging = False
        self._placing = False         # _place is sizing it: its resizes are its own
        self.lesson: lessons.Lesson | None = None
        self.answered = False
        self.waiting = ""
        self.owed = 0                 # lessons snoozed or due: Next gives them first
        self.marked_known = False
        self._instruction = ""
        self._graded = None           # what the result line shows, if it's a verdict
        # Keys are ignored until then: set when the window pops up by itself.
        self.clock = time.monotonic
        self.key_guard = KEY_GUARD
        self.keys_from = 0.0

        frame = QFrame(self)
        frame.setObjectName("lesson")
        self.frame = frame
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # Always exactly as tall as what's showing, never left at an earlier size.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        outer.addWidget(frame)

        self.play_button = QPushButton(objectName="iconButton")
        icons.set_icon(self.play_button, "speaker", size=icons.ICON_ALONE)
        self.play_button.setToolTip("Play (Ctrl+Space)")
        self.play_button.setAccessibleName("Play the recording")
        self.play_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.play_button.clicked.connect(self.replay)
        # Beside Play while the recording playing is a computer voice no person has
        # checked yet: a red mark that says so when the mouse is on it.
        self.unsure_mark = unsure.Mark()
        # Someone else saying it: a fast speaker who swallows half the words is real
        # Hungarian, and another voice can show what was said.
        self.voice_button = QPushButton(objectName="iconButton")
        icons.set_icon(self.voice_button, "speakers", size=icons.ICON_ALONE)
        self.voice_button.setToolTip("Speakers: choose who says it, a recording or a "
                                     "computer voice (Ctrl+Shift+Space: the next one)")
        self.voice_button.setAccessibleName("Choose a speaker")
        self.voice_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # Every speaker of these words, to play any of them again: filled as it opens
        # (the controller says who they are: self.speakers).
        self.voice_menu = QMenu(self)
        self.voice_menu.aboutToShow.connect(self._fill_speakers)
        self.voice_button.setMenu(self.voice_menu)
        self.speakers = lambda: []        # -> [(what it says, its key, playing now)]
        self.speaker = QLabel(objectName="lessonSpeaker")
        self.speaker.setWordWrap(True)
        self.speaker.hide()
        # Another speaker asked for, and the next is one of NanoGPT's voices, paid for
        # with the learner's key: made only if they say so (offer_voice).
        self.voice_question = QLabel(objectName="lessonSpeaker")
        self.voice_question.setWordWrap(True)
        self.voice_yes = QPushButton("Make it", objectName="primary")
        self.voice_always = QPushButton("Always")
        self.voice_always.setToolTip("Make one without asking from now on (Settings › Audio "
                                     "› Another speaker)")
        self.voice_no = QPushButton("No, free voices only")
        offer = QHBoxLayout()
        offer.setContentsMargins(0, 0, 0, 0)
        for b, answer in ((self.voice_yes, "yes"), (self.voice_always, "always"),
                          (self.voice_no, "no")):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, a=answer: self.voice_offer_answered.emit(a))
            offer.addWidget(b)
        offer.addStretch(1)
        offer_box = QVBoxLayout()
        offer_box.setContentsMargins(0, 0, 0, 0)
        offer_box.addWidget(self.voice_question)
        offer_box.addLayout(offer)
        self.voice_offer = QWidget()
        self.voice_offer.setLayout(offer_box)
        self.voice_offer.hide()
        self.prompt = QLabel(objectName="lessonPrompt")
        self.prompt.setWordWrap(True)
        self.tag = QLabel(objectName="lessonTag")
        self.tag.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        # A tag too long to go beside the instruction (most grammar titles) has a line
        # of its own, whole: cut short, the rest could only be read as a tooltip.
        self.tag_line = QLabel(objectName="lessonTag")
        self.tag_line.setWordWrap(True)
        self.tag_line.hide()
        # Always a way out with the mouse: the window may not get the keyboard at all
        # (Wayland's focus rules), and then no key would reach it.
        self.close_button = QPushButton(objectName="iconButton")
        icons.set_icon(self.close_button, "close", size=icons.ICON_ALONE)
        self.close_button.setToolTip("Close; not answered yet, it's snoozed (Esc)")
        self.close_button.setAccessibleName("Close the lesson")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.clicked.connect(self._dismiss)
        # Record yourself and hear it back, to compare with the recording (Play).
        self.recorder = Recorder(self)
        self.recording = RecordControls(self.recorder, before=self.recording_started.emit)
        # The prompt has the row to itself: beside the tag, a 55-letter prompt took
        # four lines. The tag goes on the instruction's row instead.
        top = QHBoxLayout()
        top.addWidget(self.play_button, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.unsure_mark, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.voice_button, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.recording, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.prompt, 1)
        top.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)

        self.instruction = QLabel(objectName="lessonInstruction")
        self.instruction.setWordWrap(True)
        guide = QHBoxLayout()
        guide.addWidget(self.instruction, 1)
        guide.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignTop)
        self.picture = QLabel()
        self.picture.setFixedSize(PICTURE, PICTURE)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.answer = QLineEdit()
        self.answer.setPlaceholderText("Type your answer…")
        # Hungarian letters an English keyboard doesn't have: click to type one at the
        # cursor (Shift: the capital), or Alt and the vowel. The buttons never take the
        # keyboard from the answer.
        self.letters = LetterBar(self.answer)
        self.letter_buttons = self.letters.buttons
        self.accent_keys = self.letters.keys[0]
        self.answer.installEventFilter(self)       # after: it sees keys first (the guard)
        # Keys the guard swallows never edit the answer, so they don't start its clock.
        self.answer.textEdited.connect(self._typed)
        self._typing = False
        self.dont_know_button = QPushButton("I don't know", objectName="dontKnow")
        self.dont_know_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dont_know_button.setToolTip("Show the answer and explain it (Ctrl+D). It counts "
                                         "as not known, so it comes back soon. The "
                                         "explanation is one AI call, paid for with your "
                                         "key (once a card: it is kept).")
        self.dont_know_button.clicked.connect(self._dont_know)
        ask = QHBoxLayout()
        ask.setContentsMargins(0, 0, 0, 0)
        ask.addWidget(self.letters)
        ask.addStretch(1)
        ask.addWidget(self.dont_know_button)
        self.ask_bar = QWidget()
        self.ask_bar.setLayout(ask)

        self.result = QLabel(objectName="lessonResult")
        self.result.setWordWrap(True)
        # Always read as markup (its text is escaped): left to guess, Qt took a line with
        # no tags for plain text and showed "You&#x27;re" for "You're".
        self.result.setTextFormat(Qt.TextFormat.RichText)
        self.explain = QLabel(objectName="lessonExplain")
        self.explain.setWordWrap(True)
        self.more = QLabel(objectName="lessonMore")
        self.more.setWordWrap(True)
        # Rich text: an example the deck has recorded has a play link before it.
        self.more.setTextFormat(Qt.TextFormat.RichText)
        self.more.linkActivated.connect(self._more_link)
        self.more.linkHovered.connect(lambda link: unsure.show_tip(link, self.more))
        # A long list of meanings from several decks must fit on screen.
        self.more_area = QScrollArea()
        self.more_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.more_area.setWidget(self.more)
        self.more_area.setWidgetResizable(True)
        self.more_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.more_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # A grammar point's first card: how it works, before the answer (the endings it
        # asks for). It scrolls, as More does.
        self.rule = QLabel(objectName="lessonExplain")
        self.rule.setTextFormat(Qt.TextFormat.PlainText)
        self.rule.setWordWrap(True)
        self.rule_area = QScrollArea(objectName="lessonRuleArea")
        self.rule_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.rule_area.setWidget(self.rule)
        self.rule_area.setWidgetResizable(True)
        self.rule_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rule_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rule_area.hide()
        # The AI's explanation: it can be long, so it scrolls rather than growing the
        # window off the screen.
        self.deep = QLabel(objectName="lessonDeep")
        self.deep.setWordWrap(True)
        self.deep.setTextFormat(Qt.TextFormat.RichText)
        self.deep.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.deep_area = QScrollArea(objectName="lessonDeepArea")
        self.deep_area.setWidget(self.deep)
        self.deep_area.setWidgetResizable(True)
        self.deep_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.deep_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.got_it = QPushButton("Got it", objectName="primary")
        self.got_it.clicked.connect(self.finished)
        # Only on the card that says which grammar lesson is next.
        self.lesson_button = QPushButton("Open the lesson")
        self.lesson_button.setToolTip("Open this grammar lesson now (L)")
        self.lesson_button.clicked.connect(self.lesson_requested)
        self.lesson_button.hide()
        self.next_button = QPushButton("Next")
        self.next_button.clicked.connect(self._next)
        self.more_button = QPushButton("More")
        self.more_button.clicked.connect(self._toggle_more)
        self.explain_button = QPushButton("Explain")
        self.explaining = "ask"           # ask | asking | shown | hidden (_explain_state)
        self.explain_button.clicked.connect(self._explain)
        self.flag_button = QPushButton("Seems wrong")
        self.flag_button.setToolTip("Something in this card or exercise seems wrong: it "
                                    "goes to Flagged items, to check (F)")
        self.flag_button.clicked.connect(self._flag)
        self.known_button = QPushButton("Mark Known")
        self.known_button.clicked.connect(self._toggle_known)
        # After F: what seems wrong, if you want to say (Enter keeps it, Esc leaves it).
        self.note = QLineEdit(placeholderText="What seems wrong? (optional; Enter keeps it)")
        self.note.installEventFilter(self)
        self.note.hide()
        self.mark_yes = QPushButton("Yes, mine was right", objectName="primary")
        self.mark_yes.clicked.connect(lambda: self.self_marked.emit(True))
        self.mark_no = QPushButton("No")
        self.mark_no.clicked.connect(lambda: self.self_marked.emit(False))
        marks = QHBoxLayout()
        for b in (self.mark_yes, self.mark_no):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            marks.addWidget(b)
        marks.addStretch(1)
        marks.setContentsMargins(0, 0, 0, 0)
        self.marks = QWidget()
        self.marks.setLayout(marks)
        self.marks.hide()
        buttons = QHBoxLayout()
        # Still confused after the answer and the explanation: ask the AI about the card.
        self.ask_button = QPushButton("Ask")
        self.ask_button.setToolTip("Ask a question about this card: a short chat with the "
                                   "AI, which knows the card (Q). Not kept.")
        self.ask_button.clicked.connect(self._ask)
        # Two rows: seven buttons on one were cut short ("ems wron", "lark Know"). What
        # comes next first; then asking, flagging and Known.
        second = QHBoxLayout()
        for row, group in ((buttons, (self.lesson_button, self.got_it, self.next_button,
                                      self.more_button, self.explain_button)),
                           (second, (self.ask_button, self.flag_button, self.known_button))):
            for b in group:
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                row.addWidget(b)
            row.addStretch(1)
        both = QVBoxLayout()
        both.addLayout(buttons)
        both.addLayout(second)
        both.setContentsMargins(0, 0, 0, 0)
        self.buttons = QWidget()
        self.buttons.setLayout(both)

        self.keys = _KeyLine(objectName="lessonKeys")
        self.keys.setWordWrap(True)        # a long line of keys never widens the window
        # Said once a day when more than a day's worth of reviews is waiting (set_next).
        self.catch_up = QLabel(objectName="lessonExplain")
        self.catch_up.setWordWrap(True)
        self.catch_up.hide()

        body = QVBoxLayout()
        body.addLayout(top)
        body.addWidget(self.tag_line)
        body.addLayout(guide)
        body.addWidget(self.rule_area)
        body.addWidget(self.speaker)
        body.addWidget(self.voice_offer)
        body.addWidget(self.answer)
        body.addWidget(self.result)
        body.addWidget(self.explain)
        body.addWidget(self.more_area)
        row = QHBoxLayout()
        row.addLayout(body, 1)
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        # Below the picture, the full width: five buttons don't fit beside it.
        whole = QVBoxLayout(frame)
        whole.setContentsMargins(16, 14, 16, 12)
        whole.addLayout(row)
        # The letters and "I don't know" across the whole window: beside a picture,
        # nine letters and the button don't fit.
        whole.addWidget(self.ask_bar)
        whole.addWidget(self.deep_area)
        whole.addWidget(self.marks)
        whole.addWidget(self.buttons)
        whole.addWidget(self.catch_up)
        whole.addWidget(self.note)
        whole.addWidget(self.keys)
        frame.setFixedWidth(520)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # -- showing a lesson ----------------------------------------------------------

    @property
    def position(self) -> str:
        return self._position

    @position.setter
    def position(self, value: str) -> None:
        if value != self._position:
            self.user_pos = None          # a new corner in Settings: it goes there
        self._position = value

    def show_lesson(self, lesson: lessons.Lesson, picture: QPixmap | None,
                    has_audio: bool, unbidden: bool = False) -> None:
        """`unbidden`: it popped up by itself (not Lesson now, the shortcut or Next), so
        keys are ignored for a moment: they were meant for something else."""
        self.lesson = lesson
        self.answered = False
        self.waiting = ""             # "" | "checking" | "self_mark" | "save"
        self._no_verdict()
        self.keys_from = self.clock() + self.key_guard if unbidden else 0.0
        self._set_prompt(lesson.prompt, lesson.highlight if lesson.mode == "new" else None)
        # Beside the instruction when it fits there; a longer one would squeeze the
        # instruction, so it goes on the line above it, whole.
        fits = len(lesson.tag) <= TAG_MAX
        self.tag.setText(lesson.tag if fits else "")
        self.tag.setVisible(fits)
        self.tag_line.setText("" if fits else lesson.tag)
        self.tag_line.setVisible(not fits)
        # A word, or a grammar question's point: Known, and it isn't asked again.
        self.known_button.setVisible(lesson.vocab_id is not None or bool(lesson.point))
        self.show_known(False)
        self.note.clear()
        self.note.setEnabled(True)
        self.note.hide()
        self._instruction = lesson.instruction
        self.instruction.setText(self._instruction)
        # Before answering, a recording would give the answer away in EN -> HU and in a
        # grammar exercise; it shows once the answer is in.
        self.has_audio = has_audio
        self.play_button.setVisible(has_audio and lesson.mode not in ("en_hu", "grammar"))
        self.voice_button.setVisible(self.play_button.isVisibleTo(self))
        self.voice_button.setEnabled(True)
        self.speaker.clear()
        self.speaker.hide()
        self.voice_offer.hide()
        self.recording.reset()
        # Recording yourself is for hearing yourself next to it: it comes with Play (no
        # recording, or one not yet shown, is nothing to compare with).
        self.recording.setVisible(self.play_button.isVisibleTo(self))
        self.answer.clear()
        self._typing = False
        self.answer.setReadOnly(False)
        self.answer.setPlaceholderText(
            "Type the Hungarian…" if not lesson.english_answer else "Type the English…")
        for w in (self.result, self.explain, self.more_area, self.buttons, self.marks,
                  self.deep_area, self.catch_up):
            w.hide()
        self.more_area.verticalScrollBar().setValue(0)
        self.deep.clear()
        self._show_rule(lesson.rule_rest or lesson.reminder)
        self._explain_state("ask")
        self.owed = 0
        # Not what the explanation line already shows (a new sentence's word by word).
        recorded = lesson.more_audio or [""] * len(lesson.more)
        unchecked = lesson.more_unsure or [False] * len(lesson.more)
        more = [(m, a, u) for m, a, u in zip(lesson.more, recorded, unchecked, strict=False)
                if m.strip() != lesson.explanation.strip()]
        self.show_unsure(False)
        self.more.setText(more_text(more))
        self.more_button.setEnabled(bool(more))
        self.flag_button.setEnabled(True)
        self.flag_button.setText("Seems wrong")
        self.set_picture(picture)
        self.answer.setVisible(not lesson.display_only)
        self.letters.setVisible(not lesson.display_only and not lesson.english_answer)
        # Nothing to not know when the answer is already on show.
        self.dont_know_button.setVisible(not lesson.display_only and lesson.mode != "new")
        # The card for the next grammar lesson: its button, and nothing to explain or ask.
        card = lesson.mode == lessons.LESSON_CARD
        self.lesson_button.setVisible(card)
        self.explain_button.setVisible(not card)
        self.ask_button.setVisible(not card)
        self.ask_bar.setVisible(not self.letters.isHidden()
                                or not self.dont_know_button.isHidden())
        self._set_keys(asking=True)
        if lesson.display_only:
            self._show_phrase()
        self.layout().activate()   # size now, so placing in the corner is exact
        self._place()
        self.show()
        if lesson.rule_rest or lesson.reminder:
            # Measured again at its shown width.
            self._show_rule(lesson.rule_rest or lesson.reminder)
            self._place()
        self.raise_()
        self.activateWindow()
        self.answer.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _set_prompt(self, text: str, underline: list[str] | None = None) -> None:
        if underline:
            # A sound met for the first time, underlined where it is (sounds.py).
            marked = ""
            pos = 0
            for sound, (start, end) in sounds.first_occurrences(text).items():
                if sound in underline:
                    marked += html.escape(text[pos:start])
                    marked += f"<u>{html.escape(text[start:end])}</u>"
                    pos = end
            marked += html.escape(text[pos:])
            self.prompt.setTextFormat(Qt.TextFormat.RichText)
            self.prompt.setText(marked)
        else:
            self.prompt.setTextFormat(Qt.TextFormat.PlainText)
            self.prompt.setText(text)
        self.prompt.setAccessibleName(text)          # a screen reader: the words, not markup
        # A story's sentence in the big type would take half the screen.
        self.prompt.setProperty("long", len(text) > LONG_PROMPT)
        self.prompt.style().unpolish(self.prompt)
        self.prompt.style().polish(self.prompt)

    def set_picture(self, picture: QPixmap | None) -> None:
        # Pictures show the meaning, so in HU -> EN they wait until after answering.
        if picture is None or picture.isNull() or (
                self.lesson and self.lesson.mode == "hu_en" and not self.answered):
            self.picture.hide()
            self._pending_picture = picture
            return
        self._pending_picture = None
        self.picture.setPixmap(picture.scaled(
            PICTURE, PICTURE, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        self.picture.show()

    def show_unsure(self, on: bool) -> None:
        """The red mark beside Play: the recording playing isn't checked yet."""
        self.unsure_mark.show_for(on)

    def _more_link(self, link: str) -> None:
        if link.startswith("play:"):
            self.play_example.emit(link.removeprefix("play:"))
        else:
            unsure.show_tip(link, self.more)

    def type_letter(self, ch: str) -> None:
        self.letters.type_letter(ch)

    def show_result(self, answered: lessons.Answered, mode: str,
                    gave_up: bool = False) -> None:
        self.answered = True
        self.ask_bar.hide()
        lesson = self.lesson
        self.answer.setReadOnly(True)
        self.answer.clearFocus()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.waiting = ""
        self.marks.hide()
        text, grade, said = result_line(answered.grade, mode, gave_up)
        self.result.setText(text)
        self.result.setAccessibleName(said)
        self._graded = (answered.grade, mode, gave_up)     # drawn again on a theme change
        self.result.setProperty("grade", grade)
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.explain.setText(lesson.explanation if lesson else "")
        self.explain.setVisible(bool(self.explain.text()))
        self.instruction.setText(self._instruction)        # the hint has done its job
        self.result.show()
        self.buttons.show()
        if (lesson and lesson.check_text and answered.grade.result == "wrong"
                and self.rule_area.isHidden()):
            self._show_rule(lesson.check_text)
        self.play_button.setVisible(getattr(self, "has_audio", False))
        self.voice_button.setVisible(getattr(self, "has_audio", False))
        self.recording.setVisible(getattr(self, "has_audio", False))
        heard = (lesson.hu or lesson.answer_first) if lesson else ""
        if lesson and lesson.base_form:
            self._set_prompt(lesson.filled_prompt(answered.grade))
        if lesson and lesson.mode in ("listen", "respond") and len(heard) <= LONG_PROMPT:
            # A word in the big type; a sentence stays in the lines below (the result
            # and the explanation show it): three times, the big one 22 px, was too much.
            self._set_prompt(heard)
        if getattr(self, "_pending_picture", None) is not None:
            self.set_picture(self._pending_picture)
        self._set_keys(asking=False)
        self.layout().activate()   # size now, so placing in the corner is exact
        self._place()

    def _show_phrase(self) -> None:
        """Nothing to answer: the meaning and the buttons straight away."""
        self.answered = True
        self._no_verdict()
        self.result.setText(html.escape(self.lesson.en))
        self.result.setProperty("grade", "introduced")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        self.buttons.show()
        self.flag_button.setEnabled(False)
        # A phrase's usage note or a sentence's word-by-word line.
        self.explain.setText(self.lesson.explanation)
        self.explain.setVisible(bool(self.lesson.explanation))
        self._set_keys(asking=False)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if getattr(self, "_pending_picture", None) is not None:
            self.set_picture(self._pending_picture)

    def show_checking(self) -> None:
        """The answer didn't match a stored one: the AI grader is asked."""
        self.waiting = "checking"
        self.answer.setReadOnly(True)
        self.ask_bar.hide()
        self._no_verdict()
        self.result.setText("Checking your answer…")
        self.result.setProperty("grade", "introduced")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        self.keys.setText("Asking the grader — a few seconds at most   [Esc] snooze")
        self.layout().activate()
        self._place()

    def show_other_word(self, hu: str) -> None:
        """EN -> HU: the answer is another word that means this too. Not a miss: the
        card asks again, for its own word."""
        self._no_verdict()
        self.result.setText(f"{html.escape(hu)} means that too, but this card has "
                            "another word. Try again ([Tab] for a hint).")
        self.result.setProperty("grade", "accent")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        self.answer.selectAll()
        self.answer.setFocus(Qt.FocusReason.OtherFocusReason)
        self.layout().activate()
        self._place()

    def show_slip(self) -> None:
        """The answer is one keystroke from right: asked again, once, the answer not
        shown (lessons.typing_slip)."""
        self._no_verdict()
        self.result.setText("Almost: that looks like a typing slip. Check it and try "
                            "again ([Tab] for a hint).")
        self.result.setProperty("grade", "accent")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        self.answer.setFocus(Qt.FocusReason.OtherFocusReason)
        self.layout().activate()
        self._place()

    def set_next(self, owed: int, catch_up: str = "") -> None:
        """How many lessons are due now (snoozed ones, reviews whose time has come, the
        phrase of the day): Next gives those first. `catch_up`: a line to say so, when
        there are a lot of them."""
        self.owed = owed
        self.catch_up.setText(catch_up)
        self.catch_up.setVisible(bool(catch_up))
        if catch_up:
            self.layout().activate()   # size now, so placing in the corner is exact
            self._place()
        self.next_button.setToolTip(
            "Another lesson now (N). "
            + (f"First the {owed} due (snoozed, or due for review), then new words and "
               "practice. " if owed else "You're caught up: new words and practice. ")
            + "The next one still pops up at its usual time.")
        if self.answered and not self.waiting:
            self._set_keys(asking=False)

    def show_explaining(self, model: str) -> None:
        self._explain_state("asking")
        self._set_deep(f"<i>Asking {html.escape(model)} for a fuller explanation…</i>")

    def show_explanation(self, rich_text: str) -> None:
        self._explain_state("shown")
        self._set_deep(rich_text)

    def show_explanation_failed(self, why: str) -> None:
        self._explain_state("ask")                      # it may work if tried again
        self._set_deep(f"<i>No explanation: {html.escape(why)}</i>")

    def _explain_state(self, state: str) -> None:
        """The Explain button says what it does now: ask the AI, wait for it, or hide
        and show the explanation it gave (it used to be greyed out once one was shown,
        with no word why; one comes by itself after "I don't know")."""
        self.explaining = state
        text, tip = {
            "ask": ("Explain", "A fuller explanation by the AI: how it's built, examples, "
                    "what it's confused with (E). One AI call, paid for with your key; "
                    "kept for the card."),
            "asking": ("Explaining…", "Asking the AI: a few seconds"),
            "shown": ("Hide explanation", "Hide the explanation below (E)"),
            "hidden": ("Show explanation", "Show the explanation again (E)"),
        }[state]
        self.explain_button.setText(text)
        self.explain_button.setToolTip(tip)
        self.explain_button.setEnabled(state != "asking")
        if self.answered and not self.waiting:
            self._set_keys(asking=False)

    def _show_rule(self, text: str) -> None:
        """How a new grammar point works, below its instruction; as tall as it needs, up
        to DEEP_HEIGHT, then it scrolls."""
        self.rule.setText(text)
        self.rule_area.verticalScrollBar().setValue(0)
        if not text:
            self.rule_area.hide()
            return
        # Measured at the width it has once shown (as More is).
        self.rule_area.setFixedHeight(DEEP_HEIGHT)
        self.rule_area.show()
        self.frame.layout().activate()
        height = self.rule.heightForWidth(self.rule_area.viewport().width())
        self.rule_area.setFixedHeight(min(DEEP_HEIGHT, max(24, height + 4)))

    def _set_deep(self, rich_text: str) -> None:
        if not self.answered:
            return
        self.deep.setText(rich_text)
        self.deep.adjustSize()
        height = self.deep.heightForWidth(self.deep_area.viewport().width() or 470)
        self.deep_area.setFixedHeight(min(DEEP_HEIGHT, max(40, height + 4)))
        self.deep_area.show()
        self.layout().activate()   # size now, so placing in the corner is exact
        self._place()

    def show_save_failed(self) -> None:
        """The verdict is in but couldn't be saved (an import holds the database)."""
        self.waiting = "save"
        self.answer.clearFocus()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.keys.setText("Busy saving (an import is running)   [Enter] try again   "
                          "[Esc] snooze")
        self.layout().activate()
        self._place()

    def show_self_mark(self, expected: str, why: str) -> None:
        """The grader couldn't answer. Show the answer key or the passage to check."""
        self.waiting = "self_mark"
        self.answer.setReadOnly(True)
        self.ask_bar.hide()
        self.answer.clearFocus()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._no_verdict()
        if expected:
            message = f"{why}. Expected: {expected}"
        elif self.lesson.check_text:
            self._show_rule(self.lesson.check_text)
            message = f"{why}. Check your answer against the text above."
        else:
            message = f"{why}. Check your translation."
        self.result.setText(html.escape(message))
        self.result.show()
        self.result.setProperty("grade", "accent")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.marks.show()
        # Not N for no: N is Next on the screen that follows, and a second press of it
        # would skip the result.
        self.keys.setText("Was your answer right?   [Y] yes   [X] no   [Esc] snooze")
        self.layout().activate()
        self._place()

    def _fill_speakers(self) -> None:
        menu = self.voice_menu
        menu.clear()
        nxt = menu.addAction("Next speaker\tCtrl+Shift+Space")
        nxt.triggered.connect(self._another_speaker)
        menu.addSeparator()
        for what, key, playing in self.speakers():
            action = menu.addAction(what)
            action.setCheckable(True)
            action.setChecked(playing)
            action.triggered.connect(lambda _=False, k=key: self.speaker_chosen.emit(k))

    def _another_speaker(self) -> None:
        if self.voice_button.isVisibleTo(self) and self.voice_button.isEnabled():
            self.another_speaker.emit()

    def show_speaker(self, text: str, making: bool = False) -> None:
        """Who's speaking now; `making`: a voice is being made, and the button waits."""
        self.speaker.setText(text)
        self.speaker.setVisible(bool(text))
        self.voice_button.setEnabled(not making)
        self.layout().activate()
        self._place()

    def offer_voice(self, voice: str) -> None:
        """Ask before making one of NanoGPT's voices (`voice`: its name, as the menu
        says it), which the learner's key pays for."""
        self.speaker.hide()
        self.voice_question.setText(
            f"No other free voice has this. Make one of NanoGPT's clearer voices ({voice}) "
            "with your NanoGPT key? It costs about a tenth of a cent and is kept.")
        self.voice_offer.show()
        self.layout().activate()
        self._place()

    def hide_voice_offer(self) -> None:
        if not self.voice_offer.isHidden():
            self.voice_offer.hide()
            self.layout().activate()
            self._place()

    def show_known(self, marked: bool) -> None:
        """K marked the word Known (or undid it): the window stays, and says so."""
        self.marked_known = marked
        # The same width as "Mark Known": a longer label was cut off in a full row.
        self.known_button.setText("Undo Known" if marked else "Mark Known")
        what = ("this grammar point" if self.lesson is not None and self.lesson.point
                and self.lesson.vocab_id is None else "the word")
        self.known_button.setToolTip(
            "Known: it won't be asked again (Grammar lessons can still practise it). "
            "Undo, and it will be (K)" if marked and what != "the word"
            else "Known: it won't be asked again. Undo, and it will be (K)" if marked
            else f"Mark {what} Known: it won't be asked again (K)")
        if self.answered and not self.waiting:
            self._set_keys(asking=False)

    def redraw_icons(self) -> None:
        """A theme change (icons.refresh): the verdict's mark in the new colours."""
        if self._graded is not None:
            self.result.setText(result_line(*self._graded)[0])

    def _no_verdict(self) -> None:
        """The result line shows something else (checking, a phrase's meaning): no mark
        to redraw, and a screen reader reads its words as they are."""
        self._graded = None
        self.result.setAccessibleName("")

    def show_known_failed(self) -> None:
        self.keys.setText("Busy (an import is running): the word isn't marked yet. "
                          "[K] try again   [Enter] got it")

    # -- keys and helpers ------------------------------------------------------------

    # Keys are handled here rather than with QShortcut: shortcuts need the window
    # to be the active one, which Wayland's focus rules don't always allow.

    def keys_guarded(self) -> bool:
        """Just popped up by itself: keys are still taken to be meant elsewhere."""
        return self.clock() < self.keys_from

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.note and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
                self._note_done(keep=event.key() != Qt.Key.Key_Escape)
                return True
            return super().eventFilter(obj, event)
        if obj is self.answer and event.type() == QEvent.Type.KeyPress:
            if self.keys_guarded():
                return True
            if self.rule_area.isVisible() and event.key() in (
                    Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                self.rule_area.verticalScrollBar().triggerAction(SCROLL_KEYS[event.key()])
                return True
            if (event.key() == Qt.Key.Key_R
                    and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                if self.recording.isVisibleTo(self):
                    self.recording.toggle()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                # Handled here and consumed: QLineEdit passes Enter on to its parent,
                # and that second Enter would dismiss the result as soon as it showed.
                self._enter()
                return True
            if (event.key() == Qt.Key.Key_D
                    and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self._dont_know()
                return True
            if self.waiting == "self_mark" and event.key() in (Qt.Key.Key_Y, Qt.Key.Key_X):
                self.self_marked.emit(event.key() == Qt.Key.Key_Y)
                return True
            if (event.key() == Qt.Key.Key_Tab and not self.answered and not self.waiting
                    and self.lesson and self.lesson.accepted):
                hint = self.lesson.hint()
                self.instruction.setText(f"{self._instruction} — hint: {hint}")
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        key, mods = event.key(), event.modifiers()
        if self.keys_guarded():
            return                       # just popped up: meant for something else
        if key == Qt.Key.Key_R and mods & Qt.KeyboardModifier.ControlModifier:
            if self.recording.isVisibleTo(self):
                self.recording.toggle()
        elif key == Qt.Key.Key_Space and mods & Qt.KeyboardModifier.ControlModifier:
            if self.answered or not self.lesson or self.lesson.mode not in ("en_hu", "grammar"):
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self._another_speaker()
                else:
                    self.replay.emit()
        elif self.waiting == "self_mark" and key in (Qt.Key.Key_Y, Qt.Key.Key_X):
            self.self_marked.emit(key == Qt.Key.Key_Y)
        elif (key in SCROLL_KEYS and self.rule_area.isVisible()
              and not self.deep_area.isVisible() and not self.more_area.isVisible()):
            self.rule_area.verticalScrollBar().triggerAction(SCROLL_KEYS[key])
        elif self.waiting in ("self_mark", "save", "checking") and key == Qt.Key.Key_Escape:
            self.snoozed.emit()          # while checking, the verdict is then dropped
        elif self.waiting == "save" and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.retry_save.emit()
        elif self.waiting:
            return                       # checking: other keys wait for the verdict
        elif key == Qt.Key.Key_Escape:
            (self.finished if self.answered else self.snoozed).emit()
        elif not self.answered:
            # Text clicked to select it has the keyboard: typing still answers.
            if not self.answer.hasFocus() and not self.answer.isReadOnly() and (
                    event.text().strip() or key in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                                                     Qt.Key.Key_Backspace)) and not (
                    mods & Qt.KeyboardModifier.ControlModifier):
                self.answer.setFocus(Qt.FocusReason.OtherFocusReason)
                QApplication.sendEvent(self.answer, event)
                return
            super().keyPressEvent(event)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finished.emit()
        elif key == Qt.Key.Key_N:
            self._next()
        elif key == Qt.Key.Key_L and self.lesson_button.isVisible():
            self.lesson_requested.emit()
        elif key == Qt.Key.Key_M:
            self._toggle_more()
        elif key == Qt.Key.Key_E:
            self._explain()
        elif key == Qt.Key.Key_Q:
            self._ask()
        elif key == Qt.Key.Key_F:
            self._flag()
        elif key == Qt.Key.Key_K and self.known_button.isVisible():
            self._toggle_known()
        elif key in SCROLL_KEYS and (self.deep_area.isVisible() or self.more_area.isVisible()):
            area = self.deep_area if self.deep_area.isVisible() else self.more_area
            area.verticalScrollBar().triggerAction(SCROLL_KEYS[key])
        else:
            super().keyPressEvent(event)

    def _toggle_known(self) -> None:
        if self.answered and not self.waiting and self.known_button.isVisible():
            (self.unknown if self.marked_known else self.known).emit()

    def _enter(self) -> None:
        if self.waiting == "save":
            self.retry_save.emit()
            return
        if self.waiting:
            return
        if self.answered:
            self.finished.emit()
        elif self.answer.text().strip() == "?":
            self._dont_know()                    # "?" and Enter: I don't know
        elif self.answer.text().strip():
            self.submitted.emit(self.answer.text())

    def _typed(self) -> None:
        # Timed from here, not from the window appearing: it may find you mid-sentence.
        if not self._typing and not self.answered and not self.waiting:
            self._typing = True
            self.typing_started.emit()

    def _dont_know(self) -> None:
        if not self.answered and not self.waiting and not self.dont_know_button.isHidden():
            self.dont_know.emit()

    def _next(self) -> None:
        if self.answered and not self.waiting:
            self.next_requested.emit()

    def _explain(self) -> None:
        if not (self.answered and not self.waiting and self.explain_button.isEnabled()):
            return
        if self.explaining in ("shown", "hidden"):
            shown = self.explaining == "hidden"
            self.deep_area.setVisible(shown)
            self._explain_state("shown" if shown else "hidden")
            self.layout().activate()   # size now, so placing in the corner is exact
            self._place()
        else:
            self.explain_requested.emit()

    def _ask(self) -> None:
        if self.answered and not self.waiting and self.lesson is not None:
            self.ask_requested.emit()

    def _toggle_more(self) -> None:
        if self.answered and self.lesson and self.more_button.isEnabled():
            if self.more_area.isVisible():
                self.more_area.hide()
            else:
                # Measured at the width it has once shown: another label's (the
                # explanation's) is stale while that one is hidden.
                self.more_area.setFixedHeight(DEEP_HEIGHT)
                self.more_area.show()
                self.layout().activate()
                height = self.more.heightForWidth(self.more_area.viewport().width())
                self.more_area.setFixedHeight(min(DEEP_HEIGHT, max(24, height + 4)))
            self.layout().activate()   # size now, so placing in the corner is exact
            self._place()

    def _flag(self) -> None:
        if self.answered and self.flag_button.isEnabled():
            self.flag_button.setEnabled(False)
            self.flag_button.setText("Flagged")
            self.flagged.emit()
            # What seems wrong, if you want to say: the checker reads it.
            self.note.show()
            self.note.setFocus(Qt.FocusReason.OtherFocusReason)
            self.keys.setText("[Enter] keep the note   [Esc] no note")
            self.layout().activate()
            self._place()

    def _note_done(self, keep: bool) -> None:
        text = self.note.text().strip()
        if keep and text:
            self.flag_note.emit(text)
            self.note.setEnabled(False)            # kept: it stays in view, done
        else:
            self.note.hide()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._set_keys(asking=False)
        self.layout().activate()
        self._place()

    def _dismiss(self) -> None:
        """Close: done if it's answered; otherwise later (it comes back, as with Esc). Also
        while the grader is asked: its verdict is then ignored."""
        if self.answered and not self.waiting:
            self.finished.emit()
        else:
            self.snoozed.emit()

    def _set_keys(self, asking: bool) -> None:
        if asking:
            keys = "[Enter] submit   "
            if self.lesson and self.lesson.accepted:
                keys += "[Tab] hint   "
            if not self.letters.isHidden():
                keys += "[Alt+vowel] á é…   "
            if not self.dont_know_button.isHidden():
                keys += "[Ctrl+D] don't know   "
            self.keys.setText(keys + "[Esc] snooze")
        else:
            keys = "[Enter] got it  "
            keys += f"[N] next ({self.owed} due)  " if self.owed else "[N] next  "
            if self.lesson and self.lesson.mode == lessons.LESSON_CARD:
                self.keys.setText("[L] open the lesson  " + keys.rstrip())
                return
            if self.more_button.isEnabled():
                keys += "[M] more  "
            keys += {"shown": "[E] hide explanation", "hidden": "[E] show explanation",
                     "asking": "explaining…"}.get(getattr(self, "explaining", "ask"),
                                                  "[E] explain")
            keys += "  [Q] ask"
            if self.flag_button.isEnabled():
                keys += "  [F] seems wrong"
            if self.lesson and (self.lesson.vocab_id is not None or self.lesson.point):
                keys += "  [K] undo Known" if self.marked_known else "  [K] mark Known"
            self.keys.setText(keys)

    def _screen_area(self) -> QRect | None:
        """The free part (without the taskbar or panels) of the screen it goes on."""
        if self.user_pos is not None:
            screen = QGuiApplication.screenAt(self.user_pos) or QGuiApplication.primaryScreen()
        else:
            screen = (QGuiApplication.screenAt(QCursor.pos())
                      or QGuiApplication.primaryScreen())
        return screen.availableGeometry() if screen is not None else None

    def _fit(self, area: QRect) -> QSize:
        """The size it will have, made to fit `area`: taller than the screen (a long
        explanation on a laptop), the explanation and More scroll in less room, so the
        buttons stay on the screen."""
        # The frame's own layout first: until it has taken in what was just shown, the
        # window's size hint is the earlier, smaller one, and it was placed off the
        # bottom of the screen.
        self.frame.layout().activate()
        self.layout().activate()
        size = self.sizeHint()
        over = size.height() - (area.height() - 2 * MARGIN)
        for scroll in (self.deep_area, self.more_area, self.rule_area):
            if over <= 0:
                break
            if scroll.isVisibleTo(self) and scroll.height() > SCROLL_LEAST:
                height = max(SCROLL_LEAST, scroll.height() - over)
                over -= scroll.height() - height
                scroll.setFixedHeight(height)
                self.frame.layout().activate()
                self.layout().activate()
                size = self.sizeHint()
        return size

    def _place(self) -> None:
        """In its corner of the screen you're on; where you dragged it, if you did (kept
        on the screen as it grows)."""
        self._dragging = False
        area = self._screen_area()
        if area is None:
            return
        self._placing = True
        try:
            size = self._fit(area)
        finally:
            self._placing = False
        if self.user_pos is not None:
            point = QPoint(
                max(area.left(), min(self.user_pos.x(), area.right() - size.width())),
                max(area.top(), min(self.user_pos.y(), area.bottom() - size.height())))
        elif self.position == "center":
            point = area.center() - QPoint(size.width() // 2, size.height() // 2)
        else:
            x = {"left": area.left() + MARGIN, "right": area.right() - size.width() - MARGIN}
            y = {"top": area.top() + MARGIN,
                 "bottom": area.bottom() - size.height() - MARGIN}
            vert, horiz = self.position.split("-")
            point = QPoint(x[horiz], y[vert])
        # Its top on the screen whatever happens: the prompt and the close button are there.
        point.setY(max(area.top(), point.y()))
        point.setX(max(area.left(), point.x()))
        # Wayland ignores this (only the compositor places windows); see the manual.
        self.move(point)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Grown or shrunk after it was placed (a layout that caught up later): placed
        # again, so it never hangs off the screen.
        if self.isVisible() and not self._placing and event.size() != event.oldSize():
            self._place()

    def hideEvent(self, event) -> None:
        self.recording.reset()            # a recording never outlives its lesson
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self._dragging = True         # where it ends up is where it stays
            self.windowHandle().startSystemMove()
        super().mousePressEvent(event)

    def moveEvent(self, event) -> None:
        if self._dragging and self.isVisible():
            self.user_pos = self.pos()
        super().moveEvent(event)


def more_text(lines: list[tuple[str, str, bool]]) -> str:
    """More's lines as rich text: escaped, one a line, and before an example with a
    recording, a play link (play:<its media name>), and the red mark if no person has
    checked it yet."""
    out = []
    for text, audio, unchecked in lines:
        play = (f'<a href="play:{html.escape(audio)}" style="text-decoration:none">'
                f'{icons.img("play", "accent", 14)}</a>&nbsp;' if audio else "")
        out.append(play + (unsure.link() if audio and unchecked else "") + html.escape(text))
    return "<br>".join(out)


def result_line(g: lessons.Grade, mode: str, gave_up: bool = False) -> tuple[str, str, str]:
    """(the result line's rich text, its grade, what a screen reader says) for the
    grader's verdict `g`. The mark before it is drawn (icons.img): an emoji font isn't
    drawn everywhere."""
    mark, words, grade = _verdict(g, mode, gave_up)
    said = QTextDocumentFragment.fromHtml(words).toPlainText()
    if mark in SPOKEN:
        said = f"{SPOKEN[mark]}: {said}"
    if mark:
        words = f"{icons.img(mark, size=RESULT_ICON)}&nbsp;{words}"
    return words, grade, said


# What a mark means where the words after it don't say (a screen reader can't see it).
SPOKEN = {"wrong": "Wrong", "hint": "The answer"}


def _verdict(g: lessons.Grade, mode: str, gave_up: bool) -> tuple[str, str, str]:
    """(the mark's icon, the words after it as rich text, the grade)."""
    if mode == "new" and g.result == "accent":
        return "accent", f"Accents: {_mark(g.expected, g.accent_marks)}", "accent"
    if mode == "new":
        if g.result != "wrong":
            return "correct", "Got it — it will come back soon", "introduced"
        return "", f"Almost — it's {html.escape(g.expected)}", "introduced"
    if g.result == "correct" or (g.result == "variant" and not g.expected):
        return "correct", "Correct", "correct"
    if g.result == "variant":
        return "correct", f"Accepted — also: {html.escape(g.expected)}", "correct"
    if g.result == "accent":
        return "accent", f"Accents: {_mark(g.expected, g.accent_marks)}", "accent"
    if g.result == "understood":
        if not g.expected:
            return "accent", "Understandable", "accent"
        # Yellow, as accents: a Hungarian would understand it; the explanation under it
        # says what to fix, with their own answer put right.
        return "accent", f"Understandable — better: {html.escape(g.expected)}", "accent"
    if not g.expected:
        return "wrong", "Try this one again later.", "introduced" if gave_up else "wrong"
    if gave_up:
        return "hint", html.escape(g.expected), "introduced"
    return "wrong", html.escape(g.expected), "wrong"


def _mark(expected: str, marks: list[int]) -> str:
    colour = theme.colour("warning")
    out = []
    for i, ch in enumerate(expected):
        if i in marks:
            out.append(f'<u style="color:{colour}">{html.escape(ch)}</u>')
        else:
            out.append(html.escape(ch))
    return "".join(out)
