# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""config.toml: the user's settings, as dataclasses.

Unknown keys are kept out (not an error), and a value of the wrong type falls
back to its default with a warning, so a hand-edited file never stops the app
from starting.
"""

from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import tomli_w

from . import netpolicy, paths

log = logging.getLogger(__name__)

POSITIONS = ("bottom-right", "bottom-left", "top-right", "top-left", "center")
# The sizes Settings offers, in percent (gui/size.py names them).
SIZES = tuple(range(100, 201, 10))
_HOURS = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


@dataclass
class Schedule:
    min_gap_minutes: int = 12
    max_gap_minutes: int = 60
    # Wraps past midnight when the end is earlier than the start.
    active_hours: str = "09:00-01:00"
    snooze_minutes: int = 10
    # Idle (no input) this long, or the screen locked: lessons wait for you.
    idle_pause_minutes: int = 5
    # (debt_cap, the most snoozed lessons kept, went after 1.0.0b6: all are kept now. An
    # old config's value is ignored, and gone at the next save.)


@dataclass
class Learning:
    new_words_per_day: int = 10
    desired_retention: float = 0.9
    # A word counts as known (for building sentences, M3) once its stability
    # passes this many days, or when it's marked Known.
    known_vocab_stability_days: int = 7
    # About this share of reviews are grammar, the rest vocabulary: words come more
    # often than grammar. (0.7 until 1.0.0b4.)
    grammar_ratio: float = 0.3
    new_grammar_per_day: int = 2
    # A new grammar point only when recent grammar accuracy is at least this.
    new_point_accuracy_gate: float = 0.8
    # ...and once this many words have been met for each grammar point open (the new
    # one included): grammar in words the learner knows, so a beginner meets words first.
    words_per_grammar_point: int = 10
    # A grammar point practised ahead of its time at most this often a day.
    early_grammar_per_day: int = 3
    # At least this share of the cards answered in a day are new words, while the
    # day's allowance (new_words_per_day) lasts, even with reviews waiting.
    new_word_share: float = 0.15
    # Courses (stories, conversations): about this share of lessons once a text is
    # open, and at most this many of their sentences or questions new a day.
    course_ratio: float = 0.25
    new_sentences_per_day: int = 6
    # When a grammar point counts as learned, so Grammar lessons suggests the next lesson:
    # "both" (marked Known, or remembered as long as a word must be to count as known),
    # or "button" (only marked Known).
    grammar_known: str = "both"
    # A useful phrase in the first lesson after this time (the tray menu gives more).
    phrase_of_the_day: bool = True
    morning: str = "07:00"


@dataclass
class AI:
    # Models as provider:model. The validator should be a different provider from the
    # generator (M4). Empty turns that role off: no generator, no grammar lessons.
    generator: str = "anthropic:claude-opus-5-5"
    validator: str = "nanogpt:google/gemini-3.1-pro-preview"
    grader: str = "anthropic:claude-opus-5-5"
    # Which wrong answers the grader checks: "all" (any typed answer that could be
    # right in another wording) or "translations" (word and sentence translations only).
    grade: str = "all"
    # How long a lesson waits for the grader before asking you to mark yourself.
    grader_timeout: float = 5.0
    # Writes the fuller explanation of a card ("I don't know", Explain). Empty: the
    # grader's model.
    explainer: str = ""
    # Plays the role-play conversations (the character and the teacher): quick replies
    # matter more here than for anything else.
    conversation: str = "anthropic:claude-sonnet-5-5"
    # Turns your speech into text in a conversation (an OpenAI-compatible
    # /audio/transcriptions model: NanoGPT).
    transcriber: str = "nanogpt:Whisper-Large-V3"
    # Checked exercises kept ready.
    queue_target: int = 25


@dataclass
class Anki:
    # AnkiConnect. Plain http is accepted only for a local address
    # (netpolicy.check_url); anywhere else it must be https.
    connect_url: str = "http://127.0.0.1:8765"
    # Anki search syntax; empty means every deck.
    query: str = ""
    # The last .colpkg / .apkg imported from, offered again next time.
    last_file: str = ""
    # Where "Send to Anki" puts new words.
    new_words_deck: str = "DAHungarianTutor::New words"


@dataclass
class UI:
    position: str = "bottom-right"
    autoplay_audio: bool = True
    theme: str = "dark"
    # How big text, buttons and windows are, in percent (gui/size.py: SIZES).
    size: int = 100
    # The global shortcut for "lesson now". Empty turns it off. Ctrl+Alt+H is taken by
    # none of KDE, Cinnamon, GNOME and Hyprland (Meta+H is GNOME's "Hide window").
    hotkey: str = "Ctrl+Alt+H"


ENGINES = ("auto", "nanogpt", "piper", "azure", "off")
ANOTHER_VOICE = ("ask", "make", "free")


@dataclass
class TTS:
    # auto (NanoGPT's voices with a NanoGPT key, else Piper), nanogpt (MAI-Voice, with
    # the NanoGPT key), piper (on this computer: free, but less clear), azure (neural
    # voices, needs an Azure key), or off.
    engine: str = "auto"
    # Imre is the clearest of Piper's Hungarian voices (compared by ear and by Whisper,
    # 2026-12-04); Anna and Berta mispronounce more.
    voices: list = field(default_factory=lambda: ["hu_HU-imre-medium"])
    # Share of eligible lessons given as listening (hear it, type it).
    listening_share: float = 0.2
    # Another speaker asked for when the engine that reads the sentences isn't NanoGPT,
    # and its own voices have all been heard: ask before making one of NanoGPT's voices
    # with the NanoGPT key, make one without asking, or use free voices only.
    another_voice: str = "ask"
    azure_region: str = ""
    azure_voices: list = field(default_factory=lambda: ["hu-HU-NoemiNeural",
                                                        "hu-HU-TamasNeural"])
    # The user's picks by ear (2026-12-04): Lilla and Bence (Flash), Réka (2.1).
    nanogpt_voices: list = field(default_factory=lambda: [
        "hu-HU-Lilla:MAI-Voice-2.1-Flash", "hu-HU-Bence:MAI-Voice-2.1-Flash",
        "hu-HU-Reka:MAI-Voice-2.1"])


@dataclass
class Config:
    schedule: Schedule = field(default_factory=Schedule)
    learning: Learning = field(default_factory=Learning)
    anki: Anki = field(default_factory=Anki)
    ui: UI = field(default_factory=UI)
    ai: AI = field(default_factory=AI)
    tts: TTS = field(default_factory=TTS)

    def validate(self) -> list[str]:
        """Problems that make a value unusable; each is reset to its default, except
        those marked Kept (left as written, and not used)."""
        problems: list[str] = []
        s = self.schedule
        if not _HOURS.match(s.active_hours):
            problems.append(f"schedule.active_hours {s.active_hours!r} isn't HH:MM-HH:MM")
            s.active_hours = Schedule.active_hours
        if not 1 <= s.min_gap_minutes <= s.max_gap_minutes <= 24 * 60:
            problems.append("schedule gaps must satisfy 1 <= min_gap <= max_gap <= 1440")
            s.min_gap_minutes = Schedule.min_gap_minutes
            s.max_gap_minutes = Schedule.max_gap_minutes
        if not 1 <= s.snooze_minutes <= 24 * 60:
            problems.append("schedule.snooze_minutes must be 1-1440")
            s.snooze_minutes = Schedule.snooze_minutes
        if not 1 <= s.idle_pause_minutes <= 24 * 60:
            problems.append("schedule.idle_pause_minutes must be 1-1440")
            s.idle_pause_minutes = Schedule.idle_pause_minutes
        lr = self.learning
        if not 0 <= lr.new_words_per_day <= 500:
            problems.append("learning.new_words_per_day must be 0-500")
            lr.new_words_per_day = Learning.new_words_per_day
        if not 0.7 <= lr.desired_retention <= 0.99:
            problems.append("learning.desired_retention must be 0.70-0.99")
            lr.desired_retention = Learning.desired_retention
        if not 0 <= lr.grammar_ratio <= 1:
            problems.append("learning.grammar_ratio must be 0-1")
            lr.grammar_ratio = Learning.grammar_ratio
        if not 0 <= lr.new_word_share <= 1:
            problems.append("learning.new_word_share must be 0-1")
            lr.new_word_share = Learning.new_word_share
        if not 0 <= lr.new_grammar_per_day <= 30:
            problems.append("learning.new_grammar_per_day must be 0-30")
            lr.new_grammar_per_day = Learning.new_grammar_per_day
        if not 0 <= lr.new_point_accuracy_gate <= 1:
            problems.append("learning.new_point_accuracy_gate must be 0-1")
            lr.new_point_accuracy_gate = Learning.new_point_accuracy_gate
        if not 0 <= lr.words_per_grammar_point <= 200:
            problems.append("learning.words_per_grammar_point must be 0-200")
            lr.words_per_grammar_point = Learning.words_per_grammar_point
        if not 0 <= lr.early_grammar_per_day <= 50:
            problems.append("learning.early_grammar_per_day must be 0-50")
            lr.early_grammar_per_day = Learning.early_grammar_per_day
        from .ai.client import AIError, ModelRef
        for role in ("generator", "validator", "grader", "explainer", "conversation",
                     "transcriber"):
            value = getattr(self.ai, role)
            if value:
                try:
                    ModelRef.parse(value)
                except AIError as exc:
                    problems.append(f"ai.{role}: {exc}")
                    setattr(self.ai, role, getattr(AI, role))
        from .ai import roles
        if roles.same_maker(self.ai.generator, self.ai.validator):
            # Left as written, but not used: exercises go out without a second model's
            # check, and Settings › AI and the tray menu say so (ai/roles.py).
            problems.append(Kept(
                f"ai.validator: {self.ai.validator} comes from the same maker as the writer "
                f"({self.ai.generator}), so it isn't used as the checker"))
        if not 1 <= self.ai.grader_timeout <= 60:
            problems.append("ai.grader_timeout must be 1-60 seconds")
            self.ai.grader_timeout = AI.grader_timeout
        if not 0 <= self.ai.queue_target <= 200:
            problems.append("ai.queue_target must be 0-200")
            self.ai.queue_target = AI.queue_target
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", lr.morning):
            problems.append("learning.morning must be HH:MM")
            lr.morning = Learning.morning
        if not 0 <= self.learning.course_ratio <= 1:
            problems.append("learning.course_ratio must be 0-1")
            self.learning.course_ratio = Learning.course_ratio
        if not 0 <= self.learning.new_sentences_per_day <= 200:
            problems.append("learning.new_sentences_per_day must be 0-200")
            self.learning.new_sentences_per_day = Learning.new_sentences_per_day
        if lr.grammar_known not in ("both", "button"):
            problems.append("learning.grammar_known must be both or button")
            lr.grammar_known = Learning.grammar_known
        if self.ai.grade not in ("all", "translations"):
            problems.append("ai.grade must be all or translations")
            self.ai.grade = AI.grade
        if self.tts.engine not in ENGINES:
            problems.append("tts.engine must be auto, nanogpt, piper, azure or off")
            self.tts.engine = TTS.engine
        if self.tts.another_voice not in ANOTHER_VOICE:
            problems.append("tts.another_voice must be ask, make or free")
            self.tts.another_voice = TTS.another_voice
        for name in ("voices", "azure_voices", "nanogpt_voices"):
            voices = getattr(self.tts, name)
            # Names only: a number or a list in there would fail at every word spoken.
            names = all(isinstance(v, str) and v.strip() for v in voices)
            in_use = name == {"piper": "voices", "azure": "azure_voices",
                              "nanogpt": "nanogpt_voices"}.get(self.tts.engine)
            if not names or (in_use and not voices):
                problems.append(f"tts.{name} must list voice names")
                setattr(self.tts, name, list(getattr(TTS(), name)))
        if not 0 <= self.tts.listening_share <= 1:
            problems.append("tts.listening_share must be 0-1")
            self.tts.listening_share = TTS.listening_share
        try:
            netpolicy.check_url(self.anki.connect_url)
        except netpolicy.InsecureURL as exc:
            problems.append(f"anki.connect_url: {exc}")
            self.anki.connect_url = Anki.connect_url
        if self.ui.position not in POSITIONS:
            problems.append(f"ui.position must be one of {', '.join(POSITIONS)}")
            self.ui.position = UI.position
        if (self.ui.size not in SIZES and isinstance(self.ui.size, int)
                and SIZES[0] < self.ui.size < SIZES[-1]):
            # A size from before the 10% steps (125%, 175%): the next one up, as large.
            self.ui.size = next(n for n in SIZES if n > self.ui.size)
        if self.ui.size not in SIZES:
            problems.append("ui.size must be 100-200, in steps of 10")
            self.ui.size = UI.size
        return problems


class Kept(str):
    """A problem with a value that is left as written (validate)."""


def _section(cls: type, raw: Any, name: str) -> Any:
    obj = cls()
    if not isinstance(raw, dict):
        return obj
    for f in fields(cls):
        if f.name not in raw:
            continue
        value = raw[f.name]
        default = getattr(obj, f.name)
        # bool is an int in Python; keep them apart. An int is fine for a float.
        ok = (
            isinstance(value, bool)
            if isinstance(default, bool)
            else isinstance(value, (int, float)) and not isinstance(value, bool)
            if isinstance(default, float)
            else isinstance(value, type(default)) and not isinstance(value, bool)
        )
        if ok:
            setattr(obj, f.name, type(default)(value))
        else:
            log.warning("config: %s.%s has the wrong type; using %r", name, f.name, default)
    return obj


def load(path: Path | None = None) -> Config:
    path = path or paths.config_file()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        log.warning("config: can't read %s (%s); using defaults", path, exc)
        return Config()
    cfg = Config(
        schedule=_section(Schedule, raw.get("schedule"), "schedule"),
        learning=_section(Learning, raw.get("learning"), "learning"),
        anki=_section(Anki, raw.get("anki"), "anki"),
        ui=_section(UI, raw.get("ui"), "ui"),
        ai=_section(AI, raw.get("ai"), "ai"),
        tts=_section(TTS, raw.get("tts"), "tts"),
    )
    for problem in cfg.validate():
        log.warning("config: %s%s", problem,
                    "" if isinstance(problem, Kept) else "; using the default")
    return cfg


def save(cfg: Config, path: Path | None = None, *, deadline: float | None = None) -> None:
    path = path or paths.config_file()
    paths.atomic_write(path, tomli_w.dumps(asdict(cfg)).encode("utf-8"), deadline=deadline)
