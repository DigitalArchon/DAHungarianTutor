# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conversation practice: pick a situation, then talk it through in Hungarian with a
character the AI plays, while a teacher helps in English (see conversation.py).

You speak (Speak Hungarian: the transcriber turns it into text) or type; the
character answers aloud. Help asks the teacher what you could say; Repeat and Slower
replay the character. At the end, a summary: the corrections, and the new words,
which can go into your lessons. (Not the recorded stories and dialogues of a course
you bought: those are course_window.py.) A scripted scene (scripted.py) plays in the
same window with no AI: its lines come from the script, at once.

Keys: Enter sends · Ctrl+R speak · Ctrl+T ask the teacher · F1 help · Ctrl+Space
repeat · Ctrl+Shift+Space slower · Ctrl+M hear yourself · Ctrl+1/2/3 a suggested reply
· Alt+A/E/I/O/U the accented vowels · Esc cancel. No Alt+vowel mnemonics here: those
type the accents.

Every AI call, transcription and rendering runs on a worker with a time limit; Cancel
gives control back at once, and a late result is dropped. The character's speech is
kept in a private temporary folder, removed when the conversation ends.
"""

from __future__ import annotations

import html
import logging
import re
import shutil
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config, conversation, paths, scripted, stats, textnorm
from ..ai import keys as ai_keys
from ..ai import roles
from ..ai.client import AIError, NoKey
from ..ai.transcribe import TIMEOUT as TRANSCRIBE_TIMEOUT
from ..ai.transcribe import transcribe
from ..tts.cache import Engine
from ..tts.piper import TTSError
from . import icons, theme
from .accents import LetterBar
from .course_window import BLOCK, SentenceDelegate
from .media import follow_default, stop_playback, to_default
from .recorder import Recorder

log = logging.getLogger(__name__)
RECORD_LIMIT = 30.0          # seconds of speech per turn


class _Worker(QObject):
    """Results from worker threads, delivered on the GUI thread."""
    replied = Signal(int, object)       # serial, (kind, text, data) or the error
    heard = Signal(int, object)         # serial, (kind, text) or the error
    spoken = Signal(int, object)        # serial, (line, path) or the error


def speaker(scenario: conversation.Scenario) -> str:
    """The character's name on their lines: "the waiter" -> "Waiter"."""
    if scenario.key == "custom":
        return "Them"
    name = re.sub(r"^(the|a|an)\s+", "", scenario.character)
    return name[:1].upper() + name[1:]


def phone_mark(scenario: conversation.Scenario, size: int) -> str:
    """A telephone after the title of a call (rich text), else nothing."""
    return f"&nbsp;&nbsp;{icons.img('phone', 'text_bright', size)}" if scenario.phone else ""


def scenario_html(s: conversation.Scenario) -> str:
    """A situation as the list draws it: its title, and where it happens, dimmed. A
    scripted one says it needs no AI."""
    c = theme.colour
    offline = (f"&nbsp;&nbsp;<span style='color:{c('success')}; font-weight:400'>"
               "scripted, no AI needed</span>" if s.key.startswith("script:") else "")
    return (f"<p style='margin:0; color:{c('text_bright')}; font-weight:600'>"
            f"{html.escape(s.title)}{phone_mark(s, 15)}{offline}</p>"
            f"<p style='margin:3px 0 0 0; color:{c('text_dim')}'>{html.escape(s.setting)}</p>")


def situations() -> list[conversation.Scenario]:
    """The scripted scenes first (they work for everyone), then the AI's."""
    return [s.scenario() for s in SCRIPTS] + list(conversation.SCENARIOS)


SCRIPTS = scripted.load()
NEEDS_KEY = ("Conversation practice needs an AI model and an API key for it: add one in "
             "Settings › AI. Each reply is one call, paid for with your key. The scripted "
             "scenes need neither.")
STUCK = ("Stuck? Say Nem értem (I don't understand), Még egyszer, kérem (once more) or "
         "Lassabban, kérem (more slowly), or press Help (F1).")
NO_VOICE = ("No voice to speak the lines, so read them: a Piper voice (Settings › Audio) "
            "speaks them, offline.")


class ConversationWindow(QWidget):
    def __init__(self, conn: sqlite3.Connection, settings: Callable[[], config.Config],
                 engine: Callable[[], Engine | None]):
        super().__init__()
        self.setWindowTitle("DAHungarianTutor: conversation practice")
        self.resize(780, 680)
        self.conn = conn
        self.settings = settings
        self.engine = engine
        self.conv: conversation.Conversation | None = None
        self.run: scripted.Run | None = None     # a scripted scene; None: the AI plays
        self.level: conversation.Level | None = None
        self.serial = 0                  # the one result still wanted; others are dropped
        self.busy = ""                   # "" | thinking | hearing
        self._type_after = False         # the box gets the cursor back after a turn
        self.voice = ""
        self.speech_dir: Path | None = None
        self.worker = _Worker()
        self.worker.replied.connect(self._replied)
        self.worker.heard.connect(self._heard)
        self.worker.spoken.connect(self._spoken)
        self.recorder = Recorder(self, max_seconds=RECORD_LIMIT)
        self.recorder.stopped.connect(self._recorded)
        self.recorder.failed.connect(self._status)     # "No microphone found", …
        self.recorder.level.connect(self._level)
        self.recording_as = ""           # spoke | asked
        # The character's voice: made when a line is first played, not before, so the
        # window opens and a scene can be typed through even when the sound server is
        # slow or gone.
        self._player: QMediaPlayer | None = None

        self.pages = QStackedWidget()
        self.pages.addWidget(self._choose_page())
        self.pages.addWidget(self._talk_page())
        self.pages.addWidget(self._summary_page())
        lay = QVBoxLayout(self)
        lay.addWidget(self.pages)

    @property
    def player(self) -> QMediaPlayer:
        if self._player is None:
            self.output = QAudioOutput(self)
            follow_default(self, self.output)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self.output)
            # Played slower (a voice that can't speak slower) at the same pitch.
            if self._player.pitchCompensationAvailability() == \
                    QMediaPlayer.PitchCompensationAvailability.Available:
                self._player.setPitchCompensation(True)
        return self._player

    def _stop_voice(self, forget: bool = False) -> None:
        """Stop the character's voice, if it was ever made (and let go of its file)."""
        if self._player is not None:
            stop_playback(self._player)
            if forget:
                self._player.setSource(QUrl())

    # -- choosing a situation ------------------------------------------------------

    def _choose_page(self) -> QWidget:
        page = QWidget()
        title = QLabel("Practise a conversation", objectName="courseTitle")
        intro = QLabel("Choose a situation. A character plays it with you in Hungarian, at "
                       "your level; a teacher helps in English, as in a classroom role-play. "
                       "You speak (Speak Hungarian) or type. A scripted scene is a short "
                       "exchange that needs no AI.", objectName="dim")
        intro.setWordWrap(True)
        self.scenarios = QListWidget(objectName="courseSentences")
        self.scenarios.setItemDelegate(SentenceDelegate(self.scenarios))
        self.scenarios.setResizeMode(QListView.ResizeMode.Adjust)
        self.scenarios.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for s in situations():
            item = QListWidgetItem(s.title)
            item.setData(BLOCK, scenario_html(s))
            item.setData(Qt.ItemDataRole.UserRole, s.key)
            self.scenarios.addItem(item)
        self.scenarios.setCurrentRow(0)
        self.scenarios.itemDoubleClicked.connect(lambda _i: self.start())
        self.scenarios.currentItemChanged.connect(lambda *_a: self._can_talk())
        self.scenarios.installEventFilter(self)                 # Enter starts it
        self.custom = QLineEdit(placeholderText="Or describe your own: returning a broken "
                                                "kettle to a shop… (Enter starts)")
        self.custom.returnPressed.connect(self.start)
        self.custom.textChanged.connect(lambda _t: self._can_talk())
        self.corrections_mode = QComboBox()
        self.corrections_mode.addItem("Correct me as we go", True)
        self.corrections_mode.addItem("Corrections only at the end", False)
        self.start_button = QPushButton("&Start", objectName="primary")
        self.start_button.setToolTip("Each reply is one AI call, paid for with your key")
        self.start_button.clicked.connect(self.start)
        # Said up front, not after an empty page: without a key there is nobody to talk to.
        self.needs_key = QLabel(NEEDS_KEY, objectName="dim")
        self.needs_key.setWordWrap(True)
        self.needs_key.hide()
        row = QHBoxLayout()
        row.addWidget(self.corrections_mode)
        row.addStretch(1)
        row.addWidget(self.start_button)
        lay = QVBoxLayout(page)
        lay.addWidget(title)
        lay.addWidget(intro)
        lay.addWidget(self.scenarios, 1)
        lay.addWidget(self.custom)
        lay.addWidget(self.needs_key)
        lay.addLayout(row)
        return page

    def _chosen_script(self) -> scripted.Script | None:
        """The scripted scene chosen (and nothing described instead), or None."""
        item = self.scenarios.currentItem()
        key = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if self.custom.text().strip() or not key.startswith("script:"):
            return None
        return next((s for s in SCRIPTS if f"script:{s.key}" == key), None)

    def _can_talk(self) -> bool:
        """Whether a conversation can be had: a scripted scene, or a model and a key for
        it (or the keyring hasn't said yet). Says so on the first page when not."""
        can = (self._chosen_script() is not None
               or roles.available(self.settings().ai, "conversation", ai_keys.peek)
               is not False)
        self.needs_key.setVisible(not can)
        self.start_button.setEnabled(can)
        self.start_button.setToolTip("Scripted: no AI, works offline"
                                     if self._chosen_script() is not None
                                     else "Each reply is one AI call, paid for with your key")
        return can

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self._can_talk()
        super().showEvent(event)

    def start(self) -> None:
        if not self._can_talk():
            return
        described = self.custom.text().strip()
        script = self._chosen_script()
        if described:
            scenario = conversation.custom_scenario(described)
        elif script is not None:
            scenario = script.scenario()
        else:
            item = self.scenarios.currentItem()
            key = item.data(Qt.ItemDataRole.UserRole) if item else "restaurant"
            scenario = next(s for s in conversation.SCENARIOS if s.key == key)
        self._clean_speech()
        self.conv = conversation.Conversation(scenario, self.corrections_mode.currentData())
        self.run = scripted.Run(script) if script is not None else None
        try:
            self.level = conversation.learner_level(self.conn)
        except sqlite3.OperationalError:
            self.level = conversation.Level([], [], [])
        engine = self.engine()
        self.voice = conversation.pick_voice(engine, scenario.gender) if engine else ""
        # One folder in the data folder, emptied for each conversation: a killed app
        # leaves at most one conversation's speech behind, and the next one clears it.
        self.speech_dir = paths.data_dir() / "talk"
        shutil.rmtree(self.speech_dir, ignore_errors=True)
        paths.ensure_dir(self.speech_dir)
        self._title()
        self.lines.clear()
        self._suggest([])
        self.input.clear()
        self.end_button.setText("End")
        self.pages.setCurrentIndex(1)
        self.input.setFocus(Qt.FocusReason.OtherFocusReason)    # typing answers from here
        self._update_mics()
        self.ask_button.setVisible(self.run is None)     # a script has no teacher to ask
        if self.run is not None:
            self._show_turn(self.run.start(self.conv))
            self._status(("" if self.voice else NO_VOICE + " ") + STUCK)
            return
        self._send("start")

    # -- the conversation ------------------------------------------------------------

    def _talk_page(self) -> QWidget:
        page = QWidget()
        self.scene_title = QLabel(objectName="courseTitle")
        self.scene_title.setTextFormat(Qt.TextFormat.RichText)   # a call's telephone icon
        self.end_button = QPushButton("End")
        self.end_button.setToolTip("End the conversation and see how it went")
        self.end_button.clicked.connect(self.end)
        head = QHBoxLayout()
        head.addWidget(self.scene_title, 1)
        head.addWidget(self.end_button)

        self.lines = QListWidget(objectName="courseSentences")
        self.lines.setItemDelegate(SentenceDelegate(self.lines))
        self.lines.setResizeMode(QListView.ResizeMode.Adjust)
        self.lines.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.lines.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lines.itemClicked.connect(self._line_clicked)
        # Like a chat: kept at the newest line through any re-layout (a resize, English
        # on or off), unless you've scrolled up to read; a new line brings it back down.
        self._stick = True
        bar = self.lines.verticalScrollBar()
        bar.rangeChanged.connect(lambda _lo, hi: self._stick and bar.setValue(hi))
        bar.valueChanged.connect(lambda v: setattr(self, "_stick", v >= bar.maximum() - 4))

        self.suggest_label = QLabel("You could say:", objectName="dim")
        self.suggestion_buttons = []
        suggest = QHBoxLayout()
        suggest.setContentsMargins(0, 0, 0, 0)
        suggest.addWidget(self.suggest_label)
        for n in range(3):
            b = QPushButton(objectName="suggestion")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setShortcut(QKeySequence(f"Ctrl+{n + 1}"))
            b.clicked.connect(lambda _on=False, b=b: self._use_suggestion(b))
            suggest.addWidget(b)
            self.suggestion_buttons.append(b)
        suggest.addStretch(1)
        self.suggest_bar = QWidget()
        self.suggest_bar.setLayout(suggest)

        self.input = QLineEdit(placeholderText="Type in Hungarian, or ask the teacher in "
                                               "English… (Enter sends)")
        self.input.returnPressed.connect(self._typed)
        self.send_button = QPushButton("Send", objectName="primary")
        self.send_button.clicked.connect(self._typed)
        typing = QHBoxLayout()
        typing.addWidget(self.input, 1)
        typing.addWidget(self.send_button)
        self.letters = LetterBar(self.input)
        self.accent_keys = self.letters.keys[0]

        self.speak_button = QPushButton("Speak Hungarian")
        icons.set_icon(self.speak_button, "mic")
        self.speak_button.setToolTip("Press, say your line, press again (Ctrl+R)")
        self.speak_button.clicked.connect(lambda: self._toggle_mic("spoke"))
        self.ask_button = QPushButton("Ask the teacher")
        icons.set_icon(self.ask_button, "mic")
        self.ask_button.setToolTip("Press, ask in English, press again (Ctrl+T)")
        self.ask_button.clicked.connect(lambda: self._toggle_mic("asked"))
        self.help_button = QPushButton("Help")
        self.help_button.setToolTip("The teacher suggests what you could say (F1)")
        self.help_button.setShortcut(QKeySequence("F1"))
        self.help_button.clicked.connect(lambda: self._send("help"))
        self.repeat_button = QPushButton("Repeat")
        self.repeat_button.setToolTip("The character's last line again (Ctrl+Space)")
        self.repeat_button.setShortcut(QKeySequence("Ctrl+Space"))
        self.repeat_button.clicked.connect(lambda: self._replay(slower=False))
        self.slower_button = QPushButton("Slower")
        self.slower_button.setToolTip("The character's last line, slower "
                                      "(Ctrl+Shift+Space)")
        self.slower_button.setShortcut(QKeySequence("Ctrl+Shift+Space"))
        self.slower_button.clicked.connect(lambda: self._replay(slower=True))
        self.mine_button = QPushButton("Me")
        icons.set_icon(self.mine_button, "play")
        self.mine_button.setToolTip("Hear your last recording (Ctrl+M)")
        self.mine_button.setAccessibleName("Hear your last recording")
        self.mine_button.setShortcut(QKeySequence("Ctrl+M"))
        self.mine_button.clicked.connect(self.recorder.play)
        self.english = QCheckBox("En&glish")
        self.english.setToolTip("Show the character's lines in English too (Alt+G)")
        self.english.toggled.connect(lambda _on: self._redraw())
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        actions = QHBoxLayout()
        for w in (self.speak_button, self.ask_button, self.help_button, self.repeat_button,
                  self.slower_button, self.mine_button):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            actions.addWidget(w)
        actions.addStretch(1)
        actions.addWidget(self.english)
        self.status_label = QLabel("", objectName="dim")
        self.status_label.setWordWrap(True)
        status = QHBoxLayout()
        status.addWidget(self.status_label, 1)
        status.addWidget(self.cancel_button)

        lay = QVBoxLayout(page)
        lay.addLayout(head)
        lay.addWidget(self.lines, 1)
        lay.addWidget(self.suggest_bar)
        lay.addLayout(typing)
        lay.addWidget(self.letters)
        lay.addLayout(actions)
        lay.addLayout(status)
        return page

    def _render_line(self, line: conversation.Line) -> str:
        c = theme.colour
        if line.who == "character":
            who = html.escape(speaker(self.conv.scenario))
            out = (f"<p style='margin:0; color:{c('text_bright')}'><span style='color:"
                   f"{c('accent')}; font-weight:600'>{who}</span>&nbsp;&nbsp;"
                   f"{html.escape(line.text)}</p>")
            if self.english.isChecked() and line.en:
                out += (f"<p style='margin:3px 0 0 0; color:{c('text_dim')}'>"
                        f"{html.escape(line.en)}</p>")
            return out
        if line.who == "learner":
            how = {"spoke": "said", "typed": "typed", "asked": "asked the teacher",
                   "help": ""}.get(line.how, "")
            return (f"<p style='margin:0; color:{c('text')}'><span style='color:"
                    f"{c('success')}; font-weight:600'>You</span>&nbsp;&nbsp;"
                    f"{html.escape(line.text)}"
                    + (f"&nbsp;&nbsp;<span style='color:{c('text_hint')}'>({how})</span>"
                       if how else "") + "</p>")
        if line.correction:
            fix = line.correction
            said = (f"<s>{html.escape(fix.get('said', ''))}</s> → " if fix.get("said")
                    else "")
            return (f"<p style='margin:0; color:{c('warning')}'>{icons.img('pencil', size=16)}"
                    f"&nbsp;{said}"
                    f"<b>{html.escape(fix.get('better', ''))}</b></p>"
                    + (f"<p style='margin:3px 0 0 0; color:{c('text_dim')}'>"
                       f"{html.escape(fix.get('why', ''))}</p>" if fix.get("why") else ""))
        return (f"<p style='margin:0; color:{c('warning')}'>Teacher&nbsp;&nbsp;"
                f"<span style='color:{c('text')}'>{html.escape(line.text)}</span></p>")

    def _add_lines(self, added: list[conversation.Line]) -> None:
        for line in added:
            item = QListWidgetItem(line.text)
            item.setData(Qt.ItemDataRole.UserRole, self.conv.lines.index(line))
            item.setData(BLOCK, self._render_line(line))
            self.lines.addItem(item)
        self._stick = True
        self.lines.scrollToBottom()

    def _title(self) -> None:
        scenario = self.conv.scenario
        self.scene_title.setText(html.escape(scenario.title) + phone_mark(scenario, 18))

    def redraw_icons(self) -> None:
        """A theme change (icons.refresh): the situations, the title and the lines
        drawn again, icons and colours."""
        for i in range(self.scenarios.count()):
            item = self.scenarios.item(i)
            key = item.data(Qt.ItemDataRole.UserRole)
            item.setData(BLOCK, scenario_html(next(s for s in situations() if s.key == key)))
        if self.conv is not None:
            self._title()
        self._redraw()

    def _redraw(self) -> None:
        if self.conv is None:
            return
        for i in range(self.lines.count()):
            item = self.lines.item(i)
            item.setData(BLOCK, self._render_line(self.conv.lines[item.data(
                Qt.ItemDataRole.UserRole)]))
        self.lines.doItemsLayout()

    def _suggest(self, suggestions: list[dict]) -> None:
        for n, (b, s) in enumerate(zip(self.suggestion_buttons, suggestions + [{}] * 3,
                                       strict=False)):
            b.setVisible(bool(s))
            if s:
                b.setText(s["hu"].replace("&", "&&"))      # an & isn't a mnemonic here
                b.setShortcut(QKeySequence(f"Ctrl+{n + 1}"))   # setText cleared it
                b.setToolTip(" · ".join(filter(None, [s.get("en", ""), f"Ctrl+{n + 1}"])))
        self.suggest_bar.setVisible(bool(suggestions))

    def _use_suggestion(self, button: QPushButton) -> None:
        if not button.isVisible():
            return
        self.input.setText(button.text().replace("&&", "&"))
        self.input.setFocus()

    def _status(self, text: str) -> None:
        self.status_label.setText(text)

    def _set_busy(self, busy: str) -> None:
        if busy and not self.busy:
            # Where typing went before the turn: the box (disabled meanwhile, so Qt moves
            # the cursor on to a button, where Enter would start a recording), or the
            # chooser just left (where Enter started the scene again).
            focus = self.focusWidget()
            self._type_after = (focus is None or focus is self.input
                                or not focus.isVisible())
        self.busy = busy
        idle = not busy
        for w in (self.send_button, self.help_button, self.input):
            w.setEnabled(idle)
        self._update_mics()
        self.cancel_button.setVisible(bool(busy))
        if idle and self.pages.currentIndex() == 1:
            focus = self.focusWidget()
            if self._type_after or focus is None or not focus.isVisible():
                self.input.setFocus(Qt.FocusReason.OtherFocusReason)
            self._type_after = False

    def _update_mics(self) -> None:
        has_key = roles.available(self.settings().ai, "transcriber", ai_keys.peek)
        can = bool(has_key is not False) and Recorder.available()
        recording = self.recorder.recording()
        for b, kind, label in ((self.speak_button, "spoke", "Speak Hungarian"),
                               (self.ask_button, "asked", "Ask the teacher")):
            mine = recording and self.recording_as == kind
            b.setText("Done" if mine else label)
            icons.set_icon(b, "stop" if mine else "mic")
            b.setProperty("recording", mine)
            b.style().unpolish(b)
            b.style().polish(b)
            b.setEnabled(can and (mine or (not self.busy and not recording)))
            if not can:
                b.setToolTip("No microphone found" if not Recorder.available()
                             else "Speaking needs a transcriber and a key for it: a NanoGPT "
                                  "key (Settings › AI)")
        self.mine_button.setVisible(self.recorder.has_recording() and not recording)

    # -- what the learner does -------------------------------------------------------

    def _typed(self) -> None:
        text = self.input.text().strip()
        if text and not self.busy and self._send("typed", text):
            self.input.clear()

    def _toggle_mic(self, kind: str) -> None:
        if kind == "asked" and self.run is not None and not self.recorder.recording():
            return                                       # a script has no teacher to ask
        if self.recorder.recording():
            self.recorder.stop()                       # -> _recorded
            return
        if self.busy:
            return
        self._stop_voice()
        self.recording_as = kind
        self.recorder.start()
        self._update_mics()
        if self.recorder.recording():
            self._status("Listening… press again when you've finished."
                         if kind == "spoke" else "Listening: ask in English, then press again.")

    def _level(self, value: float) -> None:
        b = self.speak_button if self.recording_as == "spoke" else self.ask_button
        heard = value >= 0.1
        if b.property("heard") != heard:
            b.setProperty("heard", heard)
            b.style().unpolish(b)
            b.style().polish(b)

    def _recorded(self) -> None:
        self._update_mics()
        if not self.recorder.has_recording() or self.recorder.seconds() < 0.3:
            self._status("Nothing heard. Is the microphone on? Try again, or type.")
            return
        kind = self.recording_as
        ai = self.settings().ai
        wav = self.recorder.wav()
        prompt = self.conv.heard_so_far() if self.conv else ""
        self.serial += 1
        serial = self.serial
        self._set_busy("hearing")
        self._status("Working out what you said…")

        def work() -> None:
            try:
                model = roles.model(ai, "transcriber", roles.key_state)
                text = transcribe(model, wav, language="hu" if kind == "spoke" else "en",
                                  prompt=prompt if kind == "spoke" else "")
                self.worker.heard.emit(serial, (kind, text))
            except AIError as exc:
                self.worker.heard.emit(serial, exc)

        threading.Thread(target=work, name="dateacher-transcribe", daemon=True).start()
        QTimer.singleShot(int((TRANSCRIBE_TIMEOUT + 2) * 1000), self,
                          lambda: self._heard(serial, AIError("no transcription in time")))

    def _heard(self, serial: int, result) -> None:
        if serial != self.serial or self.busy != "hearing":
            return
        self._set_busy("")
        if isinstance(result, Exception):
            log.info("transcribe: %s", result)
            self._status(f"Couldn't hear you: {result}. Try again, or type.")
            return
        kind, text = result
        if not text.strip():
            self._status("Nothing understood. Try again, a little closer to the microphone.")
            return
        self._send(kind, text)

    def _send(self, kind: str, text: str = "") -> bool:
        """Ask for the next turn; False if it can't be asked (nothing was sent)."""
        if self.conv is None or self.busy:
            return False
        if self.run is not None:                         # scripted: no AI, no wait
            added, slower = self.run.answer(self.conv, kind, text)
            self._show_turn(added, slower)
            return True
        ai = self.settings().ai
        if not roles.configured(ai, "conversation"):
            self._status("No model for conversations (Settings › AI › Plays conversations).")
            return False
        if roles.available(ai, "conversation", ai_keys.peek) is False:
            self._status(NEEDS_KEY)
            return False
        conv, level = self.conv, self.level
        self.serial += 1
        serial = self.serial
        self.pending = (kind, text)
        self._set_busy("thinking")
        self._status({"start": "Setting the scene…", "help": "Asking the teacher…"}.get(
            kind, f"“{text}” … thinking…" if text else "Thinking…"))

        def work() -> None:
            try:
                model = roles.model(ai, "conversation", roles.key_state)
                data = conversation.take_turn(model, conv, level, kind, text)
                self.worker.replied.emit(serial, (kind, text, data))
            except AIError as exc:
                self.worker.replied.emit(serial, exc)

        threading.Thread(target=work, name="dateacher-conversation", daemon=True).start()
        QTimer.singleShot(int((conversation.TURN_TIMEOUT + 2) * 1000), self,
                          lambda: self._replied(serial, AIError("no reply in time")))
        return True

    def _replied(self, serial: int, result) -> None:
        if serial != self.serial or self.busy != "thinking" or self.conv is None:
            return
        self._set_busy("")
        if isinstance(result, Exception):
            log.info("conversation: %s", result)
            kind, text = self.pending
            if kind == "typed":
                self.input.setText(text)               # not lost: send it again
            if isinstance(result, NoKey):
                self._status(NEEDS_KEY)
                return
            self._status(f"No reply: {result}. Try again.")
            return
        kind, text, data = result
        self._show_turn(conversation.apply(self.conv, kind, text, data))

    def _show_turn(self, added: list[conversation.Line], slower: bool = False) -> None:
        """The lines a turn added, the replies to suggest, and the character heard."""
        self._add_lines(added)
        self._suggest(self.conv.suggestions)
        spoken = next((ln for ln in added if ln.who == "character"), None)
        if self.conv.over and self.run is not None:
            self.end_button.setText("See how it went")
            self._status("Done: see how it went (or press End).")
        elif self.conv.over:
            self.end_button.setText("See how it went")
            self._status("The scene has come to an end. See how it went, or keep talking.")
        else:
            self._status("Your turn." if spoken else "")
        if spoken is not None:
            self._speak(spoken, slower=slower)

    # -- the character's voice ---------------------------------------------------------

    def _speak(self, line: conversation.Line, slower: bool = False) -> None:
        engine = self.engine()
        if engine is None or not self.voice or self.speech_dir is None:
            return
        # Piper can speak slower; any other voice is played slower, at the same pitch.
        rate = 0.75 if slower and engine.engine not in conversation.SLOWS_ITSELF else 1.0
        slower = slower and rate == 1.0
        if line.audio and not slower:
            self._play(line.audio, rate)
            return
        index = self.conv.lines.index(line)
        target = self.speech_dir / f"{index}{'-slow' if slower else ''}.wav"
        if target.exists():
            self._play(str(target), rate)
            return
        voice, phone, serial = self.voice, self.conv.scenario.phone, self.serial

        def work() -> None:
            try:
                conversation.speak(line.text, engine, voice, target, slower=slower,
                                   phone=phone)
                self.worker.spoken.emit(serial, (line, str(target), slower, rate))
            except (TTSError, OSError) as exc:
                self.worker.spoken.emit(serial, exc)

        threading.Thread(target=work, name="dateacher-speak", daemon=True).start()

    def _spoken(self, serial: int, result) -> None:
        if isinstance(result, Exception):
            log.info("conversation speech: %s", result)
            self._status(f"The voice failed: {result}")
            return
        line, path, slower, rate = result
        if not slower:
            line.audio = path
        if serial == self.serial and not self.recorder.recording() and self.isVisible():
            self._play(path, rate)

    def _play(self, path: str, rate: float = 1.0) -> None:
        stop_playback(self.player)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.setPlaybackRate(rate)
        to_default(self.output)
        self.player.play()

    def _replay(self, slower: bool) -> None:
        line = self.conv.last_character_line() if self.conv else None
        if line is not None:
            self._speak(line, slower=slower)

    def _line_clicked(self, item: QListWidgetItem) -> None:
        line = self.conv.lines[item.data(Qt.ItemDataRole.UserRole)] if self.conv else None
        if line is not None and line.who == "character":
            self._speak(line)

    def cancel(self) -> None:
        """Stop waiting: whatever comes back now is dropped."""
        if self.recorder.recording():
            self.recorder.release()
            self._update_mics()
        self.serial += 1
        if self.busy == "thinking":
            kind, text = getattr(self, "pending", ("", ""))
            if kind == "typed":
                self.input.setText(text)
        self._set_busy("")
        self._status("Cancelled.")

    # -- how it went ----------------------------------------------------------------

    def _summary_page(self) -> QWidget:
        page = QWidget()
        title = QLabel("How it went", objectName="courseTitle")
        self.summary_text = QLabel(objectName="lessonExplain")
        self.summary_text.setWordWrap(True)
        self.summary_text.setTextFormat(Qt.TextFormat.RichText)
        self.words_label = QLabel("New words: tick the ones to learn in your lessons.",
                                  objectName="dim")
        self.words = QListWidget()
        self.add_words_button = QPushButton("Add the ticked words to my &lessons",
                                            objectName="primary")
        self.add_words_button.clicked.connect(self._add_words)
        again = QPushButton("P&ractise it again")
        again.clicked.connect(self._again)
        other = QPushButton("Another &situation")
        other.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        buttons = QHBoxLayout()
        buttons.addWidget(self.add_words_button)
        buttons.addStretch(1)
        buttons.addWidget(again)
        buttons.addWidget(other)
        lay = QVBoxLayout(page)
        lay.addWidget(title)
        lay.addWidget(self.summary_text)
        lay.addWidget(self.words_label)
        lay.addWidget(self.words, 1)
        lay.addLayout(buttons)
        return page

    def end(self) -> None:
        if self.conv is None:
            return
        self.cancel()
        self._status("")
        self._stop_voice()
        c = theme.colour
        fixes = self.conv.corrections
        said = sum(1 for ln in self.conv.lines if ln.who == "learner" and ln.how != "help")
        parts = [f"<p>You said {said} thing{'s' if said != 1 else ''} in this conversation"
                 + (f", and the teacher corrected {len(fixes)}." if fixes else
                    ", with nothing to correct.") + "</p>"]
        if self.conv.outcome:
            again = self.run.script.again if self.run is not None else ""
            parts.insert(0, f"<p style='color:{c('success')}'><b>"
                            f"{html.escape(self.conv.outcome)}</b>"
                            + (f" {html.escape(again)}" if again else "") + "</p>")
        for fix in fixes:
            parts.append(f"<p style='margin:6px 0 0 0'><s style='color:{c('text_dim')}'>"
                         f"{html.escape(fix.get('said', ''))}</s> → <b>"
                         f"{html.escape(fix.get('better', ''))}</b><br><span style='color:"
                         f"{c('text_dim')}'>{html.escape(fix.get('why', ''))}</span></p>")
        self.summary_text.setText("".join(parts))
        self.words.clear()
        have = {r[0] for r in self.conn.execute("SELECT key FROM vocab")}
        for hu, en in sorted(self.conv.new_words.items(), key=lambda kv: kv[0].casefold()):
            if textnorm.normalize_answer(hu) in have:
                continue                                 # already in your words
            # A word the dictionary rejects may be misspelt: offered, but not ticked.
            doubtful = hu in self.conv.misspelt
            item = QListWidgetItem(f"{hu} — {en}" + ("   (not in the dictionary: check "
                                                     "the spelling first)" if doubtful else ""))
            item.setData(Qt.ItemDataRole.UserRole, (hu, en))
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if doubtful else Qt.CheckState.Checked)
            self.words.addItem(item)
        some = self.words.count() > 0
        self.words_label.setVisible(some)
        self.words.setVisible(some)
        self.add_words_button.setVisible(some)
        self.add_words_button.setEnabled(True)
        self.add_words_button.setText("Add the ticked words to my &lessons")
        self.pages.setCurrentIndex(2)

    def _add_words(self) -> None:
        chosen = [self.words.item(i).data(Qt.ItemDataRole.UserRole)
                  for i in range(self.words.count())
                  if self.words.item(i).checkState() == Qt.CheckState.Checked]
        try:
            added = stats.add_words(self.conn, chosen, source="met in a conversation")
        except sqlite3.OperationalError:
            self.add_words_button.setText("Busy (an import is running): try again shortly")
            return
        self.add_words_button.setText(f"Added {added} word{'s' if added != 1 else ''}")
        self.add_words_button.setEnabled(False)

    def _again(self) -> None:
        if self.conv is not None:
            self.custom.setText(self.conv.scenario.setting
                                if self.conv.scenario.key == "custom" else "")
            self.corrections_mode.setCurrentIndex(0 if self.conv.live_corrections else 1)
        self.start()

    # -- keys and closing -----------------------------------------------------------

    def eventFilter(self, obj, event) -> bool:
        if (obj is self.scenarios and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            self.start()
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        ctrl = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if self.pages.currentIndex() == 1 and ctrl and event.key() == Qt.Key.Key_R:
            self._toggle_mic("spoke")
        elif self.pages.currentIndex() == 1 and ctrl and event.key() == Qt.Key.Key_T:
            self._toggle_mic("asked")
        elif event.key() == Qt.Key.Key_Escape and self.busy:
            self.cancel()
        else:
            super().keyPressEvent(event)

    def _clean_speech(self) -> None:
        if self.speech_dir is not None:
            self._stop_voice(forget=True)
            shutil.rmtree(self.speech_dir, ignore_errors=True)
            self.speech_dir = None

    def release(self) -> None:
        """Quitting: let go of the microphone, the player and the speech files."""
        self.serial += 1
        self.recorder.release()
        self._clean_speech()

    def closeEvent(self, event) -> None:
        self.recorder.release()
        self._stop_voice()
        self.serial += 1                  # nothing still on its way is used
        if self.busy:
            self._set_busy("")
        super().closeEvent(event)
