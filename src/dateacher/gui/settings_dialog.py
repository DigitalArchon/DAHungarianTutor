# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings: when lessons come, how many new words a day, the lesson window.

One window, not modal: lessons carry on while it's open. What it can't take is said
in red, naming the tab and the field, and that tab is shown with the cursor in the
field; closing it with changes not saved asks first.
"""

from __future__ import annotations

import copy
import os
import threading
import time

from PySide6.QtCore import QObject, Qt, QTime, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from .. import config, trigger
from ..ai import keys as ai_keys
from ..ai import roles, usage
from ..ai.client import PROVIDERS, AIError, ModelRef
from ..desktop import entries
from ..tts import azure, nanogpt, piper
from . import size, theme

MODEL_SUGGESTIONS = [
    "anthropic:claude-opus-5-5", "anthropic:claude-sonnet-5-5", "anthropic:claude-fable-5-2",
    "nanogpt:openai/gpt-6.2-astra", "nanogpt:google/gemini-3.1-pro-preview",
    "nanogpt:deepseek/deepseek-v4-pro-0813", "nanogpt:z-ai/glm-5.3",
]
TRANSCRIBER_SUGGESTIONS = [
    "nanogpt:Whisper-Large-V3", "nanogpt:gpt-4o-mini-transcribe", "nanogpt:Wizper",
]
VALIDATOR_SUGGESTIONS = [
    "nanogpt:google/gemini-3.1-pro-preview", "nanogpt:openai/gpt-6.2-astra",
    "nanogpt:z-ai/glm-5.3", "anthropic:claude-opus-5-5",
]


# Shown in the lists; the config keeps the ids.
ENGINES = {"auto": "Automatic: NanoGPT's voices with a NanoGPT key, else Piper (recommended)",
           "nanogpt": "NanoGPT's voices (MAI-Voice): the clearest",
           "piper": "Piper, on this computer: free, but less clear",
           "azure": "Azure Speech", "off": "Off: no speech"}
ANOTHER_VOICE = {"ask": "Ask before making one of NanoGPT's voices",
                 "make": "Make one of NanoGPT's voices without asking",
                 "free": "Free voices only"}
POSITIONS = {"bottom-right": "Bottom right", "bottom-left": "Bottom left",
             "top-right": "Top right", "top-left": "Top left", "center": "Centre"}
AZURE_NAMES = {"hu-HU-NoemiNeural": "Noémi", "hu-HU-TamasNeural": "Tamás"}
# Tabs: the name errors use, and the title with its Alt key (not S or C: Save, Cancel).
TABS = {"Schedule": "Sc&hedule", "Learning": "&Learning", "Lesson window": "Lesson &window",
        "AI": "&AI", "Audio": "A&udio", "Add-ons": "A&dd-ons"}


KEY_STATES = {ai_keys.STORED: "A key is stored in the keyring.",
              ai_keys.NONE: "No key stored.",
              ai_keys.LOCKED: "The keyring is locked: unlock it to see or change the key.",
              ai_keys.NO_ANSWER: "The keyring didn't answer; try again later.",
              "": "Checking the keyring…"}
TEST_LIMIT = 30.0          # seconds a key's test may take before the dialog stops waiting
# A cheap model to test a key with, when no role uses that provider.
TEST_MODELS = {"anthropic": "anthropic:claude-haiku-5-5",
               "nanogpt": "nanogpt:anthropic/claude-haiku-5.5",
               "openrouter": "openrouter:anthropic/claude-haiku-5.5"}


class _KeyCheck(QObject):
    """Asks the keyring which keys are stored, and reads the AI usage so far, off the GUI
    thread (both can be slow)."""
    found = Signal(str, str)
    tally = Signal()

    def start(self, names: list[str]) -> None:
        def work() -> None:
            usage.TALLY.load()
            try:
                self.tally.emit()
                for name in names:
                    self.found.emit(name, ai_keys.state(name))
            except RuntimeError:
                return                           # the dialog has gone
        threading.Thread(target=work, name="dateacher-keycheck", daemon=True).start()


class _Tester(QObject):
    """Tests a key off the GUI thread; the answer comes back by serial number."""
    done = Signal(str, int, str)


class _KeyRow(QWidget):
    """A provider's key: a field for a new one, what the keyring holds, Test and Remove.
    An empty field leaves the stored key as it is."""
    changed = Signal()

    def __init__(self, name: str, test, parent=None):
        super().__init__(parent)
        self.name = name
        self.test = test
        self.found = ""                      # what the keyring said (ai_keys.STORED...)
        self.field = QLineEdit(placeholderText="paste a new key here")
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.textChanged.connect(lambda _t: self._show())
        self.test_button = QPushButton("Test")
        self.test_button.setToolTip("Send one short request with this key (the one typed, "
                                    "or the stored one): a fraction of a cent.")
        self.test_button.clicked.connect(lambda: self.test(self))
        self.remove_button = QPushButton("Remove", checkable=True)
        self.remove_button.setToolTip("Remove the stored key when you save")
        self.remove_button.toggled.connect(lambda _on: self._show())
        self.state = QLabel(KEY_STATES[""], objectName="dim")
        self.state.setWordWrap(True)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.field, 1)
        row.addWidget(self.test_button)
        row.addWidget(self.remove_button)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addLayout(row)
        lay.addWidget(self.state)
        self.remove_button.setEnabled(False)

    def set_found(self, found: str) -> None:
        self.found = found
        self.remove_button.setEnabled(found == ai_keys.STORED)
        self._show()

    def say(self, text: str) -> None:
        self.state.setText(text)

    def _show(self) -> None:
        if self.remove_button.isChecked():
            text = "The stored key will be removed when you save."
        elif self.field.text().strip():
            text = "The key typed here will be stored when you save."
        else:
            text = KEY_STATES.get(self.found, KEY_STATES[""])
        self.state.setText(text)
        self.changed.emit()

    def has_key(self) -> bool | None:
        """Whether there will be a key once saved: True, False, or None (not known)."""
        if self.remove_button.isChecked():
            return False
        if self.field.text().strip():
            return True
        return {ai_keys.STORED: True, ai_keys.NONE: False}.get(self.found)


SIZE_HINT = ("How big text, buttons, menus and windows are. Pick a larger size if letters "
             "with accents (á, ő, ű) are hard to read. A new size is used once "
             "DAHungarianTutor restarts; it offers to do that when you save.")


class SettingsDialog(QDialog):
    def __init__(self, cfg: config.Config, desktop=None, speech=None, parent=None,
                 addons_panel: QWidget | None = None, tab: str = ""):
        super().__init__(parent)
        self.desktop = desktop
        self.speech = speech
        self.addons_panel = addons_panel
        self.discard_box: QMessageBox | None = None
        self.setWindowTitle("DAHungarianTutor: settings")
        self.setMinimumWidth(460)
        self.cfg = copy.deepcopy(cfg)
        s, lr, ui = self.cfg.schedule, self.cfg.learning, self.cfg.ui

        self.min_gap = _spin(1, 1440, s.min_gap_minutes, " min")
        self.max_gap = _spin(1, 1440, s.max_gap_minutes, " min")
        start, end = trigger.parse_hours(s.active_hours)
        self.start = QTimeEdit(QTime(start.hour, start.minute))
        self.end = QTimeEdit(QTime(end.hour, end.minute))
        for t in (self.start, self.end):
            t.setDisplayFormat("HH:mm")
        self.snooze = _spin(1, 1440, s.snooze_minutes, " min")
        self.idle = _spin(1, 1440, s.idle_pause_minutes, " min")
        schedule = QFormLayout()
        schedule.addRow("Shortest gap between lessons", self.min_gap)
        schedule.addRow("Longest gap between lessons", self.max_gap)
        schedule.addRow("Lessons from", self.start)
        schedule.addRow("until", self.end)
        schedule.addRow("Snooze for", self.snooze)
        schedule.addRow("Wait while I'm away for", self.idle)
        hint = QLabel("An end earlier than the start runs past midnight "
                      "(09:00 until 01:00). The same time twice means all day.", objectName="dim")
        hint.setWordWrap(True)
        schedule.addRow(hint)

        self.new_words = _spin(0, 500, lr.new_words_per_day, " a day")
        self.new_word_share = _spin(0, 100, round(lr.new_word_share * 100), " % of cards")
        self.new_word_share.setToolTip(
            "At least this share of the cards you answer in a day are new words, up to "
            "the number above, even while reviews are waiting. Higher: more new words, "
            "and reviews wait longer. 0: a new word only when nothing is due. With more "
            "than a day's worth of reviews waiting, new words wait until you've caught up.")
        self.retention = QDoubleSpinBox()
        self.retention.setRange(0.70, 0.99)
        self.retention.setSingleStep(0.01)
        self.retention.setValue(lr.desired_retention)
        self.grammar_ratio = _spin(0, 100, round(lr.grammar_ratio * 100), " % grammar")
        self.new_grammar = _spin(0, 30, lr.new_grammar_per_day, " a day")
        self.gate = _spin(0, 100, round(lr.new_point_accuracy_gate * 100), " %")
        self.words_per_point = _spin(0, 200, lr.words_per_grammar_point, " words met each")
        self.words_per_point.setToolTip(
            "The card for a new grammar lesson waits until you've met this many words "
            "or phrases per point, the next one included, or until the grammar you've "
            "begun has gone right for a week. You can open Grammar lessons yourself at "
            "any time.")
        self.early_grammar = _spin(0, 50, lr.early_grammar_per_day, " a day per point")
        self.early_grammar.setToolTip(
            "When no grammar is due, a point you've started is practised ahead of its "
            "time, at most this often a day, while it has a question you haven't been "
            "asked or you've missed one of your last three answers on it. Higher: more "
            "grammar between reviews.")
        learning = QFormLayout()
        learning.addRow("New words", self.new_words)
        learning.addRow("…at least", self.new_word_share)
        learning.addRow("Target recall", self.retention)
        learning.addRow("Grammar share of reviews", self.grammar_ratio)
        self.gate.setToolTip("Accuracy affects new grammar only. You still get reminders "
                             "to finish a lesson you've started.")
        learning.addRow("New grammar points", self.new_grammar)
        learning.addRow("…only while grammar accuracy is at least", self.gate)
        learning.addRow("…and once you've met", self.words_per_point)
        learning.addRow("Extra grammar practice", self.early_grammar)
        self.course_ratio = _spin(0, 100, round(lr.course_ratio * 100), " % of lessons")
        self.course_ratio.setToolTip("Once a text you own is open (you know most of its "
                                     "words): about this share of lessons come from it.")
        self.new_sentences = _spin(0, 50, lr.new_sentences_per_day, " a day")
        learning.addRow("Stories and dialogues", self.course_ratio)
        learning.addRow("New sentences from them", self.new_sentences)
        self.known_days = _spin(1, 365, lr.known_vocab_stability_days, " days")
        self.known_days.setToolTip("Grammar exercises are built from words you know: those "
                                   "marked Known, those you've remembered this long, and "
                                   "those you're learning and got right the last three times.")
        learning.addRow("A word counts as known after", self.known_days)
        self.grammar_known = QComboBox()
        self.grammar_known.addItem("marked Known, or remembered as long as a word",
                                   "both")
        self.grammar_known.addItem("only when marked Known (K)", "button")
        self.grammar_known.setCurrentIndex(max(self.grammar_known.findData(
            lr.grammar_known), 0))
        self.grammar_known.setToolTip("This controls the learned label in Grammar lessons. "
                                      "Mark a point Known to stop its pop-up questions. "
                                      "You can still practise it in Grammar lessons.")
        learning.addRow("A grammar point is learned when", self.grammar_known)
        self.phrase = QCheckBox("A useful phrase in the first lesson after")
        self.phrase.setChecked(lr.phrase_of_the_day)
        mh, mm = map(int, lr.morning.split(":"))
        self.morning = QTimeEdit(QTime(mh, mm))
        self.morning.setDisplayFormat("HH:mm")
        learning.addRow(self.phrase, self.morning)
        self.anki_deck = QLineEdit(self.cfg.anki.new_words_deck,
                                   placeholderText=config.Anki.new_words_deck)
        self.anki_deck.setToolTip("Stats › Send to Anki adds the words to this deck "
                                  "(through AnkiConnect); :: makes a deck inside another.")
        learning.addRow("Anki deck for new words", self.anki_deck)
        rhint = QLabel("Target recall is how likely you should be to remember a word when it "
                       "comes back. Higher means more reviews.", objectName="dim")
        rhint.setWordWrap(True)
        learning.addRow(rhint)

        self.position = QComboBox()
        for key in config.POSITIONS:
            self.position.addItem(POSITIONS.get(key, key), key)
        self.position.setCurrentIndex(max(0, self.position.findData(ui.position)))
        self.theme = QComboBox()
        for key, label in theme.LABELS.items():
            self.theme.addItem(label, key)
        self.theme.setCurrentIndex(max(0, self.theme.findData(theme.known(ui.theme))))
        self.theme.setToolTip("The colours of every DAHungarianTutor window. High contrast: white "
                              "on black, with outlines that show.")
        self.text_size = QComboBox()
        for key, label in size.LABELS.items():
            self.text_size.addItem(label, key)
        self.text_size.setCurrentIndex(max(0, self.text_size.findData(size.known(ui.size))))
        self.size_hint = QLabel(objectName="dim")
        self.size_hint.setWordWrap(True)
        self.text_size.currentIndexChanged.connect(self._size_changed)
        self._size_changed()
        self.autoplay = QCheckBox("Play the Hungarian after each answer")
        self.autoplay.setChecked(ui.autoplay_audio)
        self.hotkey = QLineEdit(ui.hotkey, placeholderText="off")
        self.hotkey.setToolTip("For example Ctrl+Alt+H or Meta+F12. Empty turns it off.")
        state = desktop.hotkey_state if desktop is not None else ""
        self.hotkey_state = QLabel(state, objectName="dim")
        self.hotkey_state.setWordWrap(True)
        if desktop is not None:
            desktop.hotkey_info.connect(self.hotkey_state.setText)
        self.autostart = QCheckBox("Start DAHungarianTutor when I log in")
        self.autostart.setChecked(entries.autostart_enabled())
        window = QFormLayout()
        window.addRow("Colours", self.theme)
        window.addRow("Size", self.text_size)
        window.addRow("", self.size_hint)
        window.addRow("Position", self.position)
        window.addRow(self.autoplay)
        window.addRow("Lesson now shortcut", self.hotkey)
        window.addRow("", self.hotkey_state)
        window.addRow(self.autostart)
        whint = QLabel("On KDE Plasma (Wayland) a small KWin script keeps the lesson window in "
                       "its corner and out of the taskbar. Other Wayland desktops place it "
                       "themselves; drag it to move it.", objectName="dim")
        if os.name == "nt":
            self.hotkey.setToolTip("For example Ctrl+Alt+H or Ctrl+F9. Empty turns it off.")
            whint.setText("Click the tutor icon beside the clock for a lesson now. "
                          "If it's hidden, look under the arrow beside the clock.")
        whint.setWordWrap(True)
        window.addRow(whint)

        ai = self.cfg.ai
        self.generator = _models(ai.generator, MODEL_SUGGESTIONS)
        self.validator = _models(ai.validator, VALIDATOR_SUGGESTIONS)
        self.grader = _models(ai.grader, MODEL_SUGGESTIONS)
        self.explainer = _models(ai.explainer, MODEL_SUGGESTIONS)
        self.explainer.lineEdit().setPlaceholderText("the grader's model")
        self.explainer.setToolTip("Writes the fuller explanation after \"I don't know\" or "
                                  "Explain. Empty: the grader's model.")
        self.conversation = _models(ai.conversation, MODEL_SUGGESTIONS)
        self.conversation.setToolTip("Plays the character and the teacher in conversation "
                                     "practice. A quick model keeps the replies coming fast.")
        self.transcriber = _models(ai.transcriber, TRANSCRIBER_SUGGESTIONS)
        self.transcriber.setToolTip("Turns what you say into text in conversation practice "
                                    "(a NanoGPT speech-to-text model).")
        self.grader_timeout = QDoubleSpinBox()
        self.grader_timeout.setRange(1, 60)
        self.grader_timeout.setSuffix(" s")
        self.grader_timeout.setValue(ai.grader_timeout)
        self.queue = _spin(0, 200, ai.queue_target, " exercises")
        self.tester = _Tester(self)
        self.tester.done.connect(self._tested)
        self.test_serials: dict[str, int] = {}     # per key: the one test still wanted
        self.test_limit = TEST_LIMIT
        self.key_rows: dict[str, _KeyRow] = {}
        ai_form = QFormLayout()
        for name, provider in PROVIDERS.items():
            row = _KeyRow(name, self._test_key)
            row.changed.connect(self._refresh_roles)
            self.key_rows[name] = row
            ai_form.addRow(f"{provider.label} key", row)
        # Each role, the key it needs and whether it works (updated as you edit).
        self.roles_panel = QLabel(textFormat=Qt.TextFormat.RichText)
        self.roles_panel.setWordWrap(True)
        ai_form.addRow(self.roles_panel)
        ai_form.addRow("Writes exercises", self.generator)
        ai_form.addRow("Double-checks them", self.validator)
        ai_form.addRow("Grades free answers", self.grader)
        ai_form.addRow("Grader time limit", self.grader_timeout)
        ai_form.addRow("Explains cards", self.explainer)
        ai_form.addRow("Plays conversations", self.conversation)
        ai_form.addRow("Hears you in them", self.transcriber)
        self.grade = QComboBox()
        self.grade.addItem("Every wrong answer", "all")
        self.grade.addItem("Only translations (words and sentences)", "translations")
        self.grade.setCurrentIndex(max(0, self.grade.findData(ai.grade)))
        self.grade.setToolTip("A wrong answer the grader checks may still be right in other "
                              "words; each check is one AI call.")
        ai_form.addRow("Grader checks", self.grade)
        ai_form.addRow("Keep ready", self.queue)
        ahint = QLabel("Models are provider:model. The checker should come from another "
                       "maker than the writer (Anthropic, Google, OpenAI…), whichever "
                       "service it goes through, so one model's blind spots don't pass "
                       "unseen. Leave the writer empty to turn grammar off; vocabulary needs "
                       "no AI.", objectName="dim")
        ahint.setWordWrap(True)
        ai_form.addRow(ahint)
        cost = QLabel("What costs money: once a key is stored, the writer works in the "
                      "background, keeping up to the number above ready, each exercise one "
                      "call to the writer and one to the checker. Grading an answer worded "
                      "differently, \"I don't know\", Explain, and each turn of a "
                      "conversation are one call each.", objectName="dim")
        cost.setWordWrap(True)
        ai_form.addRow(cost)
        self.usage_label = QLabel(objectName="dim")
        self.usage_label.setWordWrap(True)
        self.usage_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ai_form.addRow("AI calls so far", self.usage_label)
        self._show_usage()
        for box in (self.generator, self.validator, self.grader, self.explainer,
                    self.conversation, self.transcriber):
            box.currentTextChanged.connect(lambda _t: self._refresh_roles())

        t = self.cfg.tts
        self.engine = QComboBox()
        for key, label in ENGINES.items():
            self.engine.addItem(label, key)
        self.engine.setCurrentIndex(max(0, self.engine.findData(t.engine)))
        self.voice_boxes: dict[str, QCheckBox] = {}
        audio = QFormLayout()
        audio.addRow("Speech", self.engine)
        for name, v in piper.VOICES.items():
            box = QCheckBox(f"{v.label} ({v.gender})")
            box.setChecked(name in t.voices)
            self.voice_boxes[name] = box
            audio.addRow("Piper voice" if name == next(iter(piper.VOICES)) else "", box)
        self.download = QPushButton()
        self.download.setAutoDefault(False)
        self.download.clicked.connect(self._download)
        state = (speech.state if speech is not None and speech.state else
                 f"Installed: {', '.join(piper.installed_voices())}" if piper.ready()
                 else "Not downloaded yet (about 25 MB, plus 63 MB a voice).")
        self.speech_state = QLabel(state, objectName="dim")
        self.speech_state.setWordWrap(True)
        if speech is not None:
            # Methods, not lambdas: Settings is deleted on close, and Qt drops a method's
            # connection with it (a lambda's would reach a deleted label).
            speech.progress.connect(self._speech_changed)
            speech.finished.connect(self._speech_ended)
        self._download_label()
        audio.addRow(self.download)
        audio.addRow(self.speech_state)
        self.nanogpt_boxes: dict[str, QCheckBox] = {}
        for name, (label, gender) in nanogpt.VOICES.items():
            box = QCheckBox(f"{label} ({gender})")
            box.setChecked(name in t.nanogpt_voices)
            self.nanogpt_boxes[name] = box
            audio.addRow("NanoGPT voice" if name == next(iter(nanogpt.VOICES)) else "", box)
        # Asked for another speaker, once the chosen speech's own voices have been heard.
        self.another_voice = QComboBox()
        for key, label in ANOTHER_VOICE.items():
            self.another_voice.addItem(label, key)
        self.another_voice.setCurrentIndex(max(0, self.another_voice.findData(t.another_voice)))
        audio.addRow("Another speaker", self.another_voice)
        another_hint = QLabel("When Piper (or Azure) reads a sentence and you ask for another "
                              "speaker (Ctrl+Shift+Space), one of NanoGPT's voices can say it, "
                              "made with your NanoGPT key: about a tenth of a cent, and kept.",
                              objectName="dim")
        another_hint.setWordWrap(True)
        audio.addRow(another_hint)
        self.listening = _spin(0, 100, round(t.listening_share * 100), " % listening")
        audio.addRow("Listening lessons", self.listening)
        self.azure_region = QLineEdit(t.azure_region, placeholderText="e.g. westeurope")
        self.azure_key = _KeyRow("azure", self._test_key)
        audio.addRow("Azure region", self.azure_region)
        audio.addRow("Azure key", self.azure_key)
        self.azure_boxes: dict[str, QCheckBox] = {}
        for name, gender in azure.VOICES.items():
            box = QCheckBox(f"{AZURE_NAMES.get(name, name)} ({gender})")
            box.setChecked(name in t.azure_voices)
            self.azure_boxes[name] = box
            audio.addRow("Azure voice" if name == next(iter(azure.VOICES)) else "", box)
        tts_hint = QLabel("NanoGPT's voices (Microsoft MAI-Voice) are the clearest and use "
                          "your NanoGPT key: about a tenth of a cent a sentence. Automatic "
                          "uses them whenever you have a NanoGPT key. Piper speaks on this "
                          "computer, offline, for free, but is harder to understand; Imre is "
                          "its clearest voice. Azure's (Noémi, Tamás) need an Azure Speech "
                          "key. Each sentence is spoken once and kept.", objectName="dim")
        tts_hint.setWordWrap(True)
        audio.addRow(tts_hint)

        self.forms = (schedule, learning, window, ai_form, audio)
        tabs = QTabWidget()
        self.tab_names: list[str] = []
        for title, form in (("Schedule", schedule), ("Learning", learning),
                            ("Lesson window", window), ("AI", ai_form), ("Audio", audio)):
            page = QWidget()
            page.setLayout(form)
            # Scrolls rather than cutting off a wrapped hint at the bottom.
            scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            tabs.addTab(scroll, TABS[title])
            self.tab_names.append(title)
        if addons_panel is not None:
            scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(addons_panel)
            tabs.addTab(scroll, TABS["Add-ons"])
            self.tab_names.append("Add-ons")
        self.tabs = tabs
        self.show_tab(tab)
        if addons_panel is not None:
            self.resize(max(self.sizeHint().width(), 760), 680)
        self.key_check = _KeyCheck(self)
        self.key_check.found.connect(self._key_state)
        self.key_check.tally.connect(self._show_usage)
        self.key_check.start([*self.key_rows, "azure"])
        self._refresh_roles()
        self.error = QLabel(objectName="error", wordWrap=True)
        self.error.hide()
        self.marked: list[QWidget] = []
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(self.error)
        lay.addWidget(buttons)
        self.initial = self._values()

    def show_tab(self, name: str) -> None:
        if name in self.tab_names:
            self.tabs.setCurrentIndex(self.tab_names.index(name))

    def _key_state(self, name: str, found: str) -> None:
        row = self.azure_key if name == "azure" else self.key_rows.get(name)
        if row is not None:
            row.set_found(found)

    def _ai_now(self) -> config.AI:
        """The AI settings as the fields have them now, saved or not."""
        ai = copy.deepcopy(self.cfg.ai)
        for role, box in (("generator", self.generator), ("validator", self.validator),
                          ("grader", self.grader), ("explainer", self.explainer),
                          ("conversation", self.conversation),
                          ("transcriber", self.transcriber)):
            setattr(ai, role, box.currentText().strip())
        return ai

    def _has_key(self, provider: str) -> bool | None:
        row = self.key_rows.get(provider)
        return row.has_key() if row is not None else None

    def _refresh_roles(self) -> None:
        if not hasattr(self, "transcriber"):
            return                                 # still being built
        words = {ai_keys.LOCKED: "the keyring is locked", ai_keys.NO_ANSWER:
                 "the keyring didn't answer", "": "checking the keyring…"}
        self.roles_panel.setText(roles.describe(
            self._ai_now(), self._has_key,
            lambda p: words.get(self.key_rows[p].found if p in self.key_rows else "", "")))

    def _show_usage(self) -> None:
        self.usage_label.setText(usage.summary() or "None yet.")

    # -- testing a key, off the GUI thread ------------------------------------------------

    def _test_key(self, row: _KeyRow) -> None:
        typed = row.field.text().strip() or None
        if row.remove_button.isChecked():
            row.say("Marked for removal: nothing to test.")
            return
        name = row.name
        serial = self.test_serials.get(name, 0) + 1
        self.test_serials[name] = serial
        region = self.azure_region.text().strip()
        model = self._test_model(name)
        row.say("Testing…")
        tester = self.tester

        def work() -> None:
            text = try_key(name, typed, model, region)
            try:
                tester.done.emit(name, serial, text)
            except RuntimeError:
                pass                               # the dialog has gone

        threading.Thread(target=work, name="dateacher-keytest", daemon=True).start()
        # Whatever the test does, the dialog stops waiting for it after the limit.
        QTimer.singleShot(int(self.test_limit * 1000), self, lambda: self._tested(
            name, serial, f"No answer in {self.test_limit:g} s."))

    def _test_model(self, provider: str) -> str:
        """The model a test of `provider`'s key asks: the one a role will use there (so
        the test checks its name too), else a cheap one."""
        ai = self._ai_now()
        for role in ("grader", "conversation", "generator", "validator", "explainer"):
            chosen = roles.model(ai, role, lambda p: p == provider)
            if chosen.startswith(provider + ":"):
                return chosen
        return TEST_MODELS.get(provider, "")

    def _tested(self, name: str, serial: int, text: str) -> None:
        if serial != self.test_serials.get(name):
            return                                 # late, or another test since
        self.test_serials[name] = serial + 1
        row = self.azure_key if name == "azure" else self.key_rows.get(name)
        if row is not None:
            row.say(text)

    # -- what Settings can't take ---------------------------------------------------------

    def _label(self, widget: QWidget) -> str:
        for form in self.forms:
            label = form.labelForField(widget)
            if isinstance(label, QLabel) and label.text():
                return label.text()
        return ""

    def _fail(self, widget: QWidget, message: str) -> None:
        """Say what's wrong in red, naming the tab and the field in their own words;
        show that tab, mark the field and put the cursor in it."""
        page = next((i for i in range(self.tabs.count())
                     if self.tabs.widget(i).isAncestorOf(widget)), self.tabs.currentIndex())
        self.tabs.setCurrentIndex(page)
        label = self._label(widget)
        where = self.tab_names[page] + (f" › {label}" if label else "")
        self.error.setText(f"{where}: {message}")
        self.error.show()
        self._mark(widget, True)
        self.marked.append(widget)
        widget.setFocus(Qt.FocusReason.OtherFocusReason)

    @staticmethod
    def _mark(widget: QWidget, invalid: bool) -> None:
        widget.setProperty("invalid", invalid)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _clear_marks(self) -> None:
        self.error.hide()
        self.error.setText("")
        for widget in self.marked:
            self._mark(widget, False)
        self.marked = []

    def _problem(self) -> bool:
        """The first thing that can't be saved, said by `_fail`; False if there's none."""
        if self.min_gap.value() > self.max_gap.value():
            self._fail(self.min_gap, "the shortest gap can't be longer than the longest "
                                     f"({self.max_gap.value()} min).")
            return True
        for box in (self.generator, self.validator, self.grader, self.explainer,
                    self.conversation, self.transcriber):
            value = box.currentText().strip()
            if not value:
                continue
            try:
                ModelRef.parse(value)
            except AIError:
                self._fail(box, f"“{value}” isn't a model DAHungarianTutor can ask. Write the "
                                "provider, a colon and the model, as the list does (for "
                                "example anthropic:claude-opus-5-5). Providers: "
                                f"{', '.join(PROVIDERS)}.")
                return True
        writer = self.generator.currentText().strip()
        checker = self.validator.currentText().strip()
        if roles.same_maker(writer, checker):
            self._fail(self.validator, "the checker should come from another maker than the "
                                       "writer (Anthropic, Google, OpenAI…), whichever "
                                       "service it goes through, so one model's blind spots "
                                       "don't pass unseen.")
            return True
        engine = self.engine.currentData()
        boxes = {"piper": self.voice_boxes, "nanogpt": self.nanogpt_boxes,
                 "azure": self.azure_boxes}.get(engine, {})
        if boxes and not any(b.isChecked() for b in boxes.values()):
            self._fail(self.engine, "tick at least one of its voices below.")
            return True
        if engine == "auto" and not any(b.isChecked() for b in [*self.voice_boxes.values(),
                                                                *self.nanogpt_boxes.values()]):
            self._fail(self.engine, "tick at least one of NanoGPT's or Piper's voices below.")
            return True
        if engine == "azure" and not self.azure_region.text().strip():
            self._fail(self.azure_region, "Azure's voices need your Azure Speech region "
                                          "(for example westeurope).")
            return True
        if (engine == "azure" and self.azure_key.has_key() is False
                and not self.azure_key.field.text().strip()):
            self._fail(self.azure_key.field, "Azure's voices need an Azure Speech key: paste "
                                             "it here.")
            return True
        nanogpt_key = self.key_rows.get("nanogpt")
        if (engine == "nanogpt" and nanogpt_key is not None
                and nanogpt_key.has_key() is False
                and not nanogpt_key.field.text().strip()):
            self._fail(self.engine, "NanoGPT's voices need your NanoGPT key: paste it in "
                                    "the AI tab, or choose another speech.")
            return True
        return False

    # -- closing with changes not saved -----------------------------------------------------

    def _values(self) -> dict:
        """What the fields hold now, field by field (the add-ons panel holds no
        settings). By field, not in a list: Qt lists a dialog's widgets in another
        order once its tabs have been shown, and every field then seemed changed."""
        out: dict = {}
        for w in self.findChildren(QWidget):
            if self.addons_panel is not None and (w is self.addons_panel
                                                  or self.addons_panel.isAncestorOf(w)):
                continue
            if isinstance(w, QComboBox):
                out[w] = w.currentText()
            elif isinstance(w, QAbstractSpinBox):
                out[w] = w.text()
            elif isinstance(w, QCheckBox) or (isinstance(w, QPushButton) and w.isCheckable()):
                out[w] = w.isChecked()           # a key's Remove too
            elif isinstance(w, QLineEdit) and not isinstance(
                    w.parentWidget(), QComboBox | QAbstractSpinBox):
                out[w] = w.text()
        return out

    def show_another_voice(self, value: str) -> None:
        """The lesson's "Always" saved it meanwhile: shown, and not a change to save."""
        index = self.another_voice.findData(value)
        if index >= 0:
            self.another_voice.setCurrentIndex(index)
            self.initial[self.another_voice] = self.another_voice.currentText()

    def close_unasked(self) -> None:
        """Quitting: gone at once, whatever was changed (nothing is saved)."""
        self.initial = self._values()
        QDialog.reject(self)

    def reject(self) -> None:
        """Cancel, Esc or closing the window: with changes not saved, ask first. The
        question is modal to Settings alone, so lessons carry on meanwhile."""
        if self._values() == self.initial:
            super().reject()
            return
        if self.discard_box is not None:
            self.discard_box.raise_()
            return
        box = QMessageBox(QMessageBox.Icon.Question, "DAHungarianTutor: settings",
                          "Close Settings without saving your changes?", parent=self)
        discard = box.addButton("&Discard changes", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("&Keep editing", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)

        def answered() -> None:
            self.discard_box = None
            if box.clickedButton() is discard:
                QDialog.reject(self)

        box.finished.connect(answered)
        self.discard_box = box
        box.open()

    def _download(self) -> None:
        if self.speech is not None and self.speech.running:
            self.speech.cancel()
            return
        voices = [n for n, box in self.voice_boxes.items() if box.isChecked()]
        if not voices:
            self.speech_state.setText("Tick at least one voice.")
        elif self.speech is not None:
            self.speech.start(voices)

    def _download_label(self) -> None:
        running = self.speech is not None and self.speech.running
        self.download.setText("Cancel the download" if running
                              else "Download Piper and the voices")

    def _speech_changed(self, text: str) -> None:
        self.speech_state.setText(text)
        self._download_label()

    def _speech_ended(self, _ok: bool, text: str) -> None:
        self.speech_state.setText(text)
        self._download_label()

    def _size_changed(self) -> None:
        """What a size does, and when it shows: Qt takes a new one only at a start. The
        same words whatever is chosen: a line more or less moved the whole tab."""
        self.size_hint.setText(SIZE_HINT)

    def _save(self) -> None:
        s, lr, ui = self.cfg.schedule, self.cfg.learning, self.cfg.ui
        self._clear_marks()
        if self._problem():
            return
        s.min_gap_minutes, s.max_gap_minutes = self.min_gap.value(), self.max_gap.value()
        s.active_hours = (f"{self.start.time().toString('HH:mm')}-"
                          f"{self.end.time().toString('HH:mm')}")
        s.snooze_minutes = self.snooze.value()
        s.idle_pause_minutes = self.idle.value()
        ui.hotkey = self.hotkey.text().strip()
        lr.new_words_per_day = self.new_words.value()
        lr.new_word_share = self.new_word_share.value() / 100
        lr.desired_retention = round(self.retention.value(), 2)
        lr.grammar_ratio = self.grammar_ratio.value() / 100
        lr.new_grammar_per_day = self.new_grammar.value()
        lr.words_per_grammar_point = self.words_per_point.value()
        lr.early_grammar_per_day = self.early_grammar.value()
        lr.new_point_accuracy_gate = self.gate.value() / 100
        lr.course_ratio = self.course_ratio.value() / 100
        lr.new_sentences_per_day = self.new_sentences.value()
        lr.phrase_of_the_day = self.phrase.isChecked()
        lr.morning = self.morning.time().toString("HH:mm")
        lr.known_vocab_stability_days = self.known_days.value()
        lr.grammar_known = self.grammar_known.currentData()
        self.cfg.anki.new_words_deck = (self.anki_deck.text().strip()
                                        or config.Anki.new_words_deck)
        ai = self.cfg.ai
        ai.generator = self.generator.currentText().strip()
        ai.validator = self.validator.currentText().strip()
        ai.grader = self.grader.currentText().strip()
        ai.explainer = self.explainer.currentText().strip()
        ai.conversation = self.conversation.currentText().strip()
        ai.transcriber = self.transcriber.currentText().strip()
        ai.grader_timeout = round(self.grader_timeout.value(), 1)
        ai.grade = self.grade.currentData()
        ai.queue_target = self.queue.value()
        ui.position = self.position.currentData()
        ui.theme = self.theme.currentData()
        ui.size = self.text_size.currentData()
        ui.autoplay_audio = self.autoplay.isChecked()
        problems = self.cfg.validate()
        if problems:
            # Each field is checked in its own words above: this is what slips past.
            self.error.setText("Couldn't save: " + "; ".join(problems))
            self.error.show()
            return
        t = self.cfg.tts
        t.engine = self.engine.currentData()
        t.voices = [n for n, box in self.voice_boxes.items() if box.isChecked()]
        t.nanogpt_voices = [n for n, box in self.nanogpt_boxes.items() if box.isChecked()]
        t.azure_voices = [n for n, box in self.azure_boxes.items() if box.isChecked()]
        t.listening_share = self.listening.value() / 100
        t.another_voice = self.another_voice.currentData()
        t.azure_region = self.azure_region.text().strip()
        # The keyring is written here, on the GUI thread: all of it within one short limit.
        until = time.monotonic() + ai_keys.KEYRING_LIMIT
        for row in [*self.key_rows.values(), self.azure_key]:
            text = row.field.text().strip()
            if not text and not row.remove_button.isChecked():
                continue                            # left as it is
            label = PROVIDERS[row.name].label if row.name in PROVIDERS else "Azure"
            try:
                ai_keys.set(row.name, "" if row.remove_button.isChecked() else text,
                            limit=max(0.2, until - time.monotonic()))
            except ai_keys.KeyringUnavailable as exc:
                self._fail(row.field, f"couldn't {'remove' if not text else 'store'} the "
                                      f"{label} key: {exc}")
                return
        try:
            config.save(self.cfg)
            if self.autostart.isChecked() != entries.autostart_enabled():
                entries.set_autostart(self.autostart.isChecked())
        except OSError as exc:
            self.error.setText(f"Couldn't save the settings: {exc}")
            self.error.show()
            return
        self.initial = self._values()
        self.accept()


def try_key(provider: str, key: str | None, model: str, region: str = "") -> str:
    """Try a key with one short request; what happened, in a few words. Worker thread
    only. `key`: the one typed, or None for the stored one (the user asked for this, so
    a locked keyring may ask for its password)."""
    started = time.monotonic()
    if provider == "azure":
        return _test_azure(key, region)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}},
              "required": ["ok"], "additionalProperties": False}
    try:
        ModelRef.parse(model)
        from ..ai.client import complete_json
        complete_json(model, "Answer in JSON.", 'Answer {"ok": true}.', schema,
                      effort="low", timeout=TEST_LIMIT - 5, unlock=True, key=key)
    except AIError as exc:
        return f"Didn't work: {exc}"
    return (f"Works: {model.partition(':')[2]} answered in "
            f"{time.monotonic() - started:.1f} s.")


def _test_azure(key: str | None, region: str) -> str:
    import urllib.error
    import urllib.request

    from .. import netpolicy
    from ..tts import azure
    from ..tts.piper import TTSError
    try:
        key = key or ai_keys.get("azure", unlock=True)
        if not key:
            return "No Azure key to test."
        problem = netpolicy.key_problem(key, "Azure", "Settings › Audio")
        if problem:
            return problem
        url = azure.endpoint(region).replace("/cognitiveservices/v1",
                                             "/cognitiveservices/voices/list")
        request = urllib.request.Request(url, headers={"Ocp-Apim-Subscription-Key": key,
                                                       "User-Agent": netpolicy.USER_AGENT})
        with netpolicy.urlopen(request, timeout=TEST_LIMIT - 5):
            pass  # The HTTP status alone tells whether Azure accepted the key.
    except TTSError as exc:
        return f"Didn't work: {exc}"
    except urllib.error.HTTPError as exc:
        return ("Didn't work: Azure refused the key (or it's for another region)"
                if exc.code in (401, 403) else f"Didn't work: Azure answered HTTP {exc.code}")
    except (OSError, ValueError) as exc:
        return f"Didn't work: {exc}"
    return "Works: Azure answered."


def _spin(lo: int, hi: int, value: int, suffix: str) -> QSpinBox:
    box = QSpinBox()
    box.setRange(lo, hi)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def _models(current: str, suggestions: list[str]) -> QComboBox:
    box = QComboBox()
    box.setEditable(True)
    box.addItems(list(dict.fromkeys([current] + suggestions)) if current else suggestions)
    box.setCurrentText(current)
    return box
