# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray app: wires the timer, the desktop checks, the lesson window and the
other windows together.

When a lesson is due, the desktop is checked first (gui/desktop.py):
  show    -> the lesson window (also while a video plays in a window)
  wait    -> fullscreen, screen locked or user away: tried again a minute later,
             so the window comes soon after fullscreen ends
  queue   -> Do Not Disturb: held back as debt, the tray shows how many
Snoozed lessons are debt too, and the next lesson is taken from the debt first.
Silenced (tray menu), a due lesson is held back as debt without asking the desktop:
nothing pops up, and the learner catches up from the tray afterwards. Paused, nothing
is due at all.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import random
import signal
import sqlite3
import stat
import sys
import threading
import time
import weakref
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QEvent, QObject, QSocketNotifier, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .. import (
    APP_NAME,
    __version__,
    config,
    db,
    debt,
    explain,
    lessons,
    locking,
    paths,
    phrase,
    selector,
    srs,
    trigger,
)
from ..ai import keys as ai_keys
from ..ai import roles
from ..ai.client import AIError, NoKey
from ..desktop import APP_ID, probe
from ..grammar import course as grammar_course
from ..grammar import factory as grammar_factory
from ..grammar import grader as ai_grader
from ..grammar import review, syllabus
from ..tts import cache as tts_cache
from . import plain_text, popups, profile_transfer, size, stall_guard, theme, tray_icon
from .about import AboutWindow
from .addons_panel import AddonImport, AddonsPanel
from .desktop import Desktop
from .import_dialog import ImportDialog
from .lesson_window import LessonWindow
from .main_window import MainWindow
from .media import AudioPlayer, PictureFetcher
from .review_window import ReviewWindow
from .settings_dialog import SettingsDialog
from .speech import SpeechSetup
from .stats_window import StatsWindow
from .welcome import Welcome
from .word_list import WordListWindow

log = logging.getLogger(__name__)
TICK_MS = 15_000
SOCKET_TIMEOUT_MS = 500
HANDOVER_LIMIT = 10.0     # a second start waits this long for the running one to answer
INSTANCE_NAME = "dateacher-instance"
INSTANCE_FALLBACK = (None if os.name == "nt" else
                     Path("/tmp") / f"dateacher-runtime-{os.getuid()}")
MAX_SOCKET_PATH = 100     # a socket's path must fit in 108 bytes
STATE_RETRY_MS = 30_000   # a state write the database was too busy for is tried again
SYLLABUS_RETRY_MS = 30_000
CLOCK_JUMP = timedelta(seconds=30)   # the wall clock set back by more than this
WAIT_RECHECK = timedelta(minutes=1)  # locked or away: how often to look again
STUDY_IDLE_SECONDS = 10 * 60         # a study window left alone this long stops holding back
GRAMMAR_SHARE = "grammar_share_b4"   # state: the move to the new default was looked at
OLD_GRAMMAR_SHARE = 0.7              # learning.grammar_ratio's default until 1.0.0b4
SPEECH_AUTO = "speech_auto_b9"       # state: the move from Piper to Automatic was looked at
REVIEWS_WAITING_DAY = "reviews_waiting_day"   # state: the day the catch-up line was shown
PRACTICE_ONLY_DAY = "practice_only_day"       # ...and the line that only practice is left
WELCOME = "welcome_seen"
ALPHABET_MUTED = "alphabet_muted"    # state: "1" when letter names aren't said by themselves
PAUSED = "paused_until"              # state: a time, "indefinitely", or "" when not paused
SILENCED = "silenced_until"          # state: the same, for a silence


Pause = datetime | Literal["indefinitely"]
now_local = trigger.now_local
NO_KEY_FOR_EXPLAIN = "explanations need an AI key (Settings › AI)"
# Making another voice: the engine's own limit (tts_cache.render_limit), and this over
# it for the database and the thread.
VOICE_SLACK = 5.0
ONE_SPEAKER = ("Only one speaker has this. More voices: Settings › Audio (NanoGPT's "
               "voices with a NanoGPT key, or Piper's free ones).")


def _late_emit(signal, *args) -> None:
    """From a worker thread: its answer, unless the controller has gone meanwhile (the
    timer that waits for it has handled it, or the app is quitting)."""
    try:
        signal.emit(*args)
    except RuntimeError:
        pass


class Controller(QObject):
    factory_changed = Signal(str)
    key_saved = Signal(str, bool)
    graded = Signal(int, object)        # serial, Verdict or the AIError
    explained = Signal(int, object)     # serial, (key, explanation, model) or the AIError
    voice_made = Signal(int, object)    # serial, the media name or the error

    def __init__(self, app: QApplication, cfg: config.Config, conn: sqlite3.Connection,
                 desktop: Desktop | None = None, start_factory: bool = True):
        super().__init__()
        self.app = app
        self.cfg = cfg
        self.conn = conn
        self.rng = random.Random()
        self.scheduler = srs.make_scheduler(cfg.learning.desired_retention)
        self.audio = AudioPlayer(self)
        self.pictures = PictureFetcher(conn, self)
        self.window = LessonWindow(cfg.ui.position)
        self.word_list: WordListWindow | None = None
        self.import_dialog: ImportDialog | None = None
        self.review_window: ReviewWindow | None = None
        self.stats_window: StatsWindow | None = None
        self.course_window = None
        self.alphabet_window = None
        self.grammar_window = None
        self.verb_window = None
        self.conversation_window = None
        self.speech_setup = SpeechSetup()
        self.speech_setup.finished.connect(self._speech_finished)
        self.welcome: Welcome | None = None
        self.key_saved.connect(self._key_saved)
        self.lesson: lessons.Lesson | None = None
        # The lesson whose answer was a typing slip, asked again once (lessons.typing_slip).
        self.slip_for: lessons.Lesson | None = None
        self.last_item: int | None = None
        # Small state saved for later when an import holds the database (newest wins).
        self.unsaved_state: dict[str, str] = {}
        self.state_retry = QTimer(self, singleShot=True, interval=STATE_RETRY_MS)
        self.state_retry.timeout.connect(self._save_state)
        self.paused = self._load_pause()
        self.silenced = self._load_pause(SILENCED)
        self._next_at = self._restore_next()
        self.last_tick_at = now_local()
        self.recheck_at: datetime | None = None   # after "wait", look again then
        self.waiting = ""          # why a due lesson waits, for the tray: "" when it doesn't
        self.last_notes: list[str] = []
        self.last_activity: probe.Activity | None = None
        self.purpose = ""          # what the running desktop check is for
        self.grade_serial = 0
        self.pending_answer = ""
        self.unsaved: tuple | None = None        # a verdict the database was too busy for
        self.factory_status = ""
        self.syllabus_problem = ""
        # When each study window was last shown, focused or left (time.monotonic()), and
        # how long after that it still holds timed lessons back.
        # Held weakly: a window deleted since (a replaced Ask window) isn't kept for this.
        self.study_seen: weakref.WeakKeyDictionary[QObject, float] = \
            weakref.WeakKeyDictionary()
        self.study_idle_seconds = STUDY_IDLE_SECONDS
        self.reminder_state = (None, None, False)  # pause, silence and study shown in the tray
        self._sync_syllabus()
        self.graded.connect(self._graded)
        self.explained.connect(self._explained)
        self.explain_serial = 0
        self.factory_changed.connect(self._factory_changed)
        self.addon_import = AddonImport(self)
        self.addon_import.changed.connect(self._addons_changed)
        self.addon_import.finished.connect(self._addons_finished)
        self.addon_import.ask.connect(self._ask_addon_fixes)
        self.restart_box: QMessageBox | None = None
        self.restart_after = False               # set by offer_restart, read by run
        self.settings_dialog: SettingsDialog | None = None
        self.about_window: AboutWindow | None = None
        self.main_window: MainWindow | None = None        # only when there's no tray
        self.hotkey_asked = False
        self.last_notice = ""
        self.factory: grammar_factory.Factory | None = None
        if start_factory:
            self.factory = grammar_factory.Factory(
                self._factory_settings, on_change=self.factory_changed.emit)
            if self._needs_welcome():
                QTimer.singleShot(0, self, self.show_welcome)
            self.factory.start()
        from .. import shared
        if self._state(shared.NOTICE):
            QTimer.singleShot(3000, self, self._shared_note)
        if not self._state(GRAMMAR_SHARE):
            if abs(self.cfg.learning.grammar_ratio - OLD_GRAMMAR_SHARE) < 1e-9:
                QTimer.singleShot(3000, self, self._grammar_share_note)
            else:
                self._remember(GRAMMAR_SHARE)       # a new profile, or a share chosen
        if not self._state(SPEECH_AUTO):
            if self.cfg.tts.engine == "piper":
                QTimer.singleShot(3000, self, self._speech_auto_note)
            else:
                self._remember(SPEECH_AUTO)         # a new profile, or another engine chosen
        from .. import decks
        if self._state(decks.RETIRED_NOTE):
            QTimer.singleShot(3000, self, self._retired_note)
        if self._state(db.UPGRADE_NOTE):
            QTimer.singleShot(3000, self, self._upgrade_note)
        if self._state(db.VERB_NOTE):
            QTimer.singleShot(3000, self, self._verb_note)
        if self._state(db.FRESH_NOTE):
            QTimer.singleShot(3000, self, self._fresh_note)

        w = self.window
        w.submitted.connect(self._submitted)
        w.typing_started.connect(self._typing_started)
        w.snoozed.connect(self._snooze)
        w.finished.connect(self._finished)
        w.known.connect(self._known)
        w.unknown.connect(lambda: self._known(False))
        w.flagged.connect(self._flagged)
        w.flag_note.connect(self._flag_note)
        self.flag_id: int | None = None
        w.replay.connect(self._replay)
        w.another_speaker.connect(self._another_speaker)
        w.speaker_chosen.connect(self._choose_speaker)
        w.speakers = self._speakers
        w.voice_offer_answered.connect(self._voice_offer_answered)
        # One of NanoGPT's voices offered, waiting for the learner's answer:
        # (lesson, text, engine, voice); and the lesson whose offer was turned down.
        self.voice_offer: tuple | None = None
        self.paid_declined: lessons.Lesson | None = None
        self.voice_serial = 0
        self.compared = False          # a sound's compare word was the last played
        self.voice_for: lessons.Lesson | None = None
        self.voice_made.connect(self._voice_made)
        w.recording_started.connect(self.audio.stop)
        w.play_example.connect(self.audio.play_aside)
        self.audio.started.connect(self._audio_started)
        w.dont_know.connect(self._dont_know)
        w.explain_requested.connect(self._explain)
        w.ask_requested.connect(self._ask)
        self.ask_window = None
        w.next_requested.connect(self._next)
        w.lesson_requested.connect(self._open_lesson)
        w.self_marked.connect(self._self_marked)
        w.retry_save.connect(lambda: self.unsaved and self._finish(*self.unsaved))

        self.desktop = desktop or Desktop(cfg.ui.position)
        self.desktop.checked.connect(self._checked)
        self.desktop.hotkey.connect(self.lesson_now)
        self.desktop.hotkey_info.connect(lambda _t: self._update_tooltip())
        self.desktop.hotkey_info.connect(self._hotkey_result)

        self.tray = QSystemTrayIcon(tray_icon.icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray_look = (0, False, False, theme.current())  # what it shows
        self.tray.setContextMenu(self._menu())
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.desktop.set_hotkey(cfg.ui.hotkey)
        self.window.installEventFilter(self)
        self._update_tooltip()

    # -- menu ------------------------------------------------------------------------

    def _menu(self) -> QMenu:
        # The same menu is the tray's and, with no tray, the main window's.
        menu = QMenu()
        self.lesson_action = menu.addAction("&Lesson now", self.lesson_now)
        pause = menu.addMenu("&Pause")
        for label, hours in (("For &1 hour", 1), ("For &3 hours", 3),
                             ("Until &tomorrow", None)):
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, h=hours: self.pause(h))
            pause.addAction(act)
        pause.addAction("&Indefinitely", lambda: self.pause("indefinitely"))
        pause.addSeparator()
        self.resume_action = pause.addAction("&Resume now", self.resume)
        # Lessons still fall due, but wait in the tray instead of popping up.
        silence = menu.addMenu("Sile&nce")
        for label, hours in (("For &1 hour", 1), ("For &3 hours", 3),
                             ("Until &tomorrow", None), ("&Indefinitely", "indefinitely")):
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, h=hours: self.silence(h))
            silence.addAction(act)
        silence.addSeparator()
        self.unsilence_action = silence.addAction("&Resume now", self.resume)
        menu.addSeparator()
        # Shown only when there is something in them (_show_what_can_be_used): a phrase
        # not marked Known, a course's stories and dialogues once one is imported.
        self.phrase_action = menu.addAction("Learn a useful p&hrase", self.show_phrase)
        menu.addAction("&Words…", self.show_words)
        menu.addAction("&Stats…", self.show_stats)
        self.courses_action = menu.addAction("Stories and &dialogues…", self.show_courses)
        menu.addAction("Alphabe&t practice…", self.show_alphabet)
        menu.addAction("&Grammar lessons…", self.show_grammar)
        menu.addAction("&Verb endings…", self.show_verbs)
        menu.addAction("&Conversation practice…", self.show_conversation)
        self.review_action = menu.addAction("&Flagged items…", self.show_review)
        menu.addAction("&Add-ons…", self.show_addons)
        menu.addAction("&Import decks and courses…", self.show_import)
        backups = menu.addMenu("Profile backup")
        backups.addAction("Export backup…", lambda: profile_transfer.export_dialog(self))
        backups.addAction("Restore backup…", lambda: profile_transfer.restore_dialog(self))
        menu.addAction("S&ettings…", self.show_settings)
        menu.addAction("A&bout DAHungarianTutor…", self.show_about)
        menu.addSeparator()
        self.status_action = menu.addAction("")
        self.status_action.setEnabled(False)
        # What holds grammar back (no key, no cross-check), when anything does.
        self.ai_action = menu.addAction("", lambda: self.show_settings(tab="AI"))
        self.ai_action.setVisible(False)
        menu.addAction("&Quit", self.quit)
        menu.aboutToShow.connect(self._update_tooltip)
        return menu

    def _show_what_can_be_used(self) -> None:
        """The menu offers what has something in it: stories and dialogues once a course
        is imported, a useful phrase while one isn't marked Known. Asked each time the
        menu opens, so an import shows them at once."""
        try:
            texts = self.conn.execute("SELECT 1 FROM texts LIMIT 1").fetchone() is not None
            phrases = phrase.pick(self.conn) is not None
        except sqlite3.OperationalError:
            return                                   # an import holds the database: as was
        self.courses_action.setVisible(texts)
        self.phrase_action.setVisible(phrases)

    def _tray_clicked(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.lesson_now()

    def _update_tooltip(self) -> None:
        try:
            c = selector.counts(self.conn, db.now())
            owed = len(self._queue())
        except sqlite3.OperationalError:
            return
        self._show_what_can_be_used()
        paused = self._active_pause()
        silenced = self._active_silence()
        occupied = self._occupied()
        self.reminder_state = (paused, silenced, occupied)
        if paused == "indefinitely":
            when = "Paused indefinitely"
        elif paused:
            when = f"Paused until {paused.strftime('%a %H:%M')}"
        elif silenced == "indefinitely":
            when = "Silenced: lessons wait in the tray"
        elif silenced:
            when = f"Silenced until {silenced.strftime('%a %H:%M')}: lessons wait in the tray"
        elif occupied:
            when = "Reminders paused while you study"
        elif self.waiting and now_local() >= self.next_at:
            when = f"A lesson is waiting {self.waiting}"
        else:
            when = f"Next lesson around {self.next_at.strftime('%H:%M')}"
        status = (f"{when} · {c['due']} due · "
                  f"{c['new_today']}/{self.cfg.learning.new_words_per_day} new today")
        if owed:
            status += f" · {owed} snoozed"
        grammar = f"{c['grammar']} grammar points · {c['ready']} exercises ready"
        if self.factory_status and not self.factory_status[0].isdigit():
            grammar += f" ({self.factory_status})"
        flagged = review.count_open(self.conn)
        self.review_action.setText(f"&Flagged items ({flagged})…" if flagged
                                   else "&Flagged items…")
        # Only a shortcut the desktop really took is worth showing.
        hotkey = self.desktop.registered_hotkey()
        self.lesson_action.setText(f"&Lesson now ({hotkey})" if hotkey else "&Lesson now")
        summary = (f"{status}\n{c['learning']} learning · {c['known']} known · "
                   f"{c['words']} words\n{grammar}")
        # Only when they change: a new icon is drawn and sent to the desktop's tray over
        # D-Bus, and this runs at every menu opening and window shown or hidden.
        tip = f"{APP_NAME}\n{summary}"
        if tip != self.tray.toolTip():
            self.tray.setToolTip(tip)
        look = (owed, bool(paused) or occupied, silenced is not None,
                theme.current())                         # its colours are the theme's
        if look != self.tray_look:
            self.tray_look = look
            self.tray.setIcon(tray_icon.icon(*look[:3]))
        if self.main_window is not None:
            self.main_window.set_status(summary)
        self.status_action.setText(status)
        self.resume_action.setEnabled(paused is not None)
        self.unsilence_action.setEnabled(silenced is not None)
        stopped = self.factory is not None and self.factory.stopped()
        ai_line = ("Grammar paused until tomorrow: AI calls kept failing (Settings › AI)"
                   if stopped else roles.status_line(self.cfg.ai, ai_keys.peek))
        self.ai_action.setText(ai_line)
        self.ai_action.setVisible(bool(ai_line))

    # -- small state, kept even while an import holds the database -----------------------

    def _state(self, key: str, default: str = "") -> str:
        try:
            return db.get_state(self.conn, key, default)
        except sqlite3.OperationalError:
            return default

    def _remember(self, key: str, value: str = "1") -> None:
        """Save a state value; if the database is busy (an import), try again later."""
        self.unsaved_state[key] = value
        if not self.state_retry.isActive():      # still busy, most likely: wait for it
            self._save_state()

    def _save_state(self) -> None:
        for key, value in list(self.unsaved_state.items()):
            try:
                db.set_state(self.conn, key, value)
            except sqlite3.OperationalError as exc:
                log.info("not saved yet (%s): %s", key, exc)
                if not self.state_retry.isActive():
                    self.state_retry.start()
                return
            if self.unsaved_state.get(key) == value:
                del self.unsaved_state[key]
        self.state_retry.stop()                  # all saved

    def _sync_syllabus(self) -> None:
        try:
            points = syllabus.load()
            syllabus.sync(self.conn, points)
            syllabus.sync_examples(self.conn, points)
            self.syllabus_problem = ""
        except (syllabus.SyllabusError, OSError) as exc:
            self.syllabus_problem = str(exc)
            log.warning("syllabus: %s", exc)
        except sqlite3.OperationalError as exc:
            # An import holds the database: start anyway, and sync once it's done.
            log.info("syllabus not synced yet: %s", exc)
            QTimer.singleShot(SYLLABUS_RETRY_MS, self, self._sync_syllabus)

    # -- timing ------------------------------------------------------------------------

    def _schedule_next(self) -> datetime:
        s = self.cfg.schedule
        return trigger.next_lesson_at(now_local(), s.active_hours, s.min_gap_minutes,
                                      s.max_gap_minutes, self.rng)

    @property
    def next_at(self) -> datetime:
        return self._next_at

    @next_at.setter
    def next_at(self, when: datetime) -> None:
        # Kept, so that a restart doesn't draw a new gap each time.
        self._next_at = when
        self._remember("next_lesson_at", when.isoformat())

    def _restore_next(self) -> datetime:
        """The time drawn before a restart, if it is still ahead and within one gap."""
        try:
            kept = datetime.fromisoformat(self._state("next_lesson_at")).astimezone()
        except ValueError:
            return self._schedule_next()
        ahead = kept - now_local()
        if timedelta(0) < ahead <= timedelta(minutes=self.cfg.schedule.max_gap_minutes):
            return kept
        return self._schedule_next()

    def _load_pause(self, key: str = PAUSED) -> Pause | None:
        """A pause or a silence (`key`) kept from before a restart."""
        value = self._state(key)
        if value == "indefinitely":
            return "indefinitely"
        if not value:
            return None
        try:
            return datetime.fromisoformat(value).astimezone()
        except ValueError:
            log.warning("%s %r isn't a time: not in effect", key, value)
            return None

    @staticmethod
    def _in_effect(until: Pause | None) -> Pause | None:
        return until if until == "indefinitely" or (until and until > now_local()) else None

    def _active_pause(self) -> Pause | None:
        return self._in_effect(self.paused)

    def _active_silence(self) -> Pause | None:
        return self._in_effect(self.silenced)

    def _until(self, hours: int | Literal["indefinitely"] | None) -> Pause:
        if hours == "indefinitely":
            return "indefinitely"
        now = now_local()
        return (now + timedelta(hours=hours) if hours is not None
                else trigger.tomorrow_morning(now, self.cfg.schedule.active_hours,
                                              self.cfg.learning.morning))

    @staticmethod
    def _stored(until: Pause | None) -> str:
        return "" if until is None else until if until == "indefinitely" else until.isoformat()

    def pause(self, hours: int | Literal["indefinitely"] | None) -> None:
        """No timed lessons at all. Ends a silence."""
        self.paused, self.silenced = self._until(hours), None
        self._remember(PAUSED, self._stored(self.paused))
        self._remember(SILENCED, "")
        self._update_tooltip()

    def silence(self, hours: int | Literal["indefinitely"] | None) -> None:
        """Timed lessons still fall due, but are held back in the tray (the debt) instead
        of popping up, to catch up on afterwards. Ends a pause."""
        self.silenced, self.paused = self._until(hours), None
        self._remember(SILENCED, self._stored(self.silenced))
        self._remember(PAUSED, "")
        self._update_tooltip()

    def resume(self) -> None:
        """Ends a pause or a silence."""
        self.paused = self.silenced = None
        self._remember(PAUSED, "")
        self._remember(SILENCED, "")
        self.next_at = self._schedule_next()
        self._update_tooltip()

    def _occupied(self) -> bool:
        """A lesson on screen, or a study window in use: no timed lesson now. A study
        window counts while it's focused, recording or playing, and for a while after
        the learner switches away from it; one left open and forgotten (minimised, on
        another workspace) lets lessons come again."""
        if self.window.isVisible() or self.welcome is not None:
            return True
        return any(w is not None and w.isVisible() and self._studying(w) for w in (
            self.conversation_window, self.course_window, self.alphabet_window,
            self.grammar_window, self.verb_window, self.ask_window))

    def _studying(self, w) -> bool:
        if w.isActiveWindow():
            return True
        recorder = getattr(w, "recorder", None)
        audio = getattr(w, "audio", None)
        if (recorder is not None and recorder.recording()) or (
                audio is not None and audio.playing()):
            return True
        seen = self.study_seen.get(w)
        return seen is not None and time.monotonic() - seen < self.study_idle_seconds

    def eventFilter(self, obj, event) -> bool:
        # Only study windows install this filter.
        if event.type() in (QEvent.Type.Show, QEvent.Type.WindowActivate,
                            QEvent.Type.WindowDeactivate):
            self.study_seen[obj] = time.monotonic()
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            QTimer.singleShot(0, self, self._update_tooltip)
        return super().eventFilter(obj, event)

    def _tick(self) -> None:
        now = now_local()
        jump, self.last_tick_at = self.last_tick_at - now, now
        if jump > CLOCK_JUMP:
            # The clock was set back (time sync at login): the gap keeps its length.
            self._next_at -= jump
            if self.recheck_at is not None:
                self.recheck_at -= jump
        paused, silenced, occupied = self._active_pause(), self._active_silence(), self._occupied()
        # A pause or silence can expire long before the next lesson is due.
        if (paused, silenced, occupied) != self.reminder_state:
            self._update_tooltip()
        if paused or occupied:
            return
        if now >= self.next_at:
            if not trigger.in_active_hours(now, self.cfg.schedule.active_hours):
                self.next_at = self._schedule_next()
                self._update_tooltip()
                return
            if silenced:
                self._hold_back()            # the desktop needn't be asked: nothing shows
                return
            if self.recheck_at and now < self.recheck_at:
                return                       # it had to wait a moment ago: not every tick
            self._check("due")

    def _check(self, purpose: str) -> None:
        # Set first: the answer may come before check() returns.
        previous, self.purpose = self.purpose, purpose
        if not self.desktop.check():
            self.purpose = previous           # one is already running; it decides

    def _checked(self, activity: probe.Activity) -> None:
        self.last_activity = activity
        purpose, self.purpose = self.purpose, ""
        if activity.notes != self.last_notes:
            # Said once when it changes: a check that failed counts as no objection.
            self.last_notes = activity.notes
            if activity.notes:
                log.log(logging.WARNING if any(n.startswith("kwin") for n in activity.notes)
                        else logging.INFO, "desktop check: %s", "; ".join(activity.notes))
        action = probe.decide(activity, self.cfg.schedule.idle_pause_minutes)
        log.info("lesson %s: %s (fullscreen=%s inhibited=%s dnd=%s idle_ms=%s locked=%s)",
                 purpose or "check", action, activity.fullscreen, activity.inhibited,
                 activity.dnd, activity.idle_ms, activity.locked)
        if self._active_pause() or self._occupied():
            return
        if purpose != "due":
            return
        if now_local() < self.next_at:
            # A lesson came by the hotkey or tray while the check ran: no longer due.
            return
        if self._active_silence():
            action = "queue"                       # silenced while the check ran
        if action == "wait":
            self.recheck_at = now_local() + WAIT_RECHECK
            waiting = ("until fullscreen ends" if activity.fullscreen and not activity.locked
                       else "until you're back")
            if waiting != self.waiting:
                self.waiting = waiting
                self._update_tooltip()
            return                                 # tried again in a while
        if action == "queue":
            self._hold_back()
            return
        self.recheck_at = None
        self.waiting = ""
        self.next_at = self._schedule_next()
        lesson = self._next_lesson()
        if lesson:
            self._present(lesson, unbidden=True)
        self._update_tooltip()

    def _hold_back(self) -> None:
        """The due lesson goes into the debt (the tray's badge) instead of popping up."""
        self.recheck_at = None
        self.waiting = ""
        self.next_at = self._schedule_next()
        try:
            entries = self._queue()
            debt.append(entries, None, False)
            self._remember(debt.KEY, db.dumps(entries))
        except sqlite3.OperationalError as exc:
            log.info("could not read held-back lessons: %s", exc)
        self._update_tooltip()

    # -- lessons -------------------------------------------------------------------------

    def lesson_now(self) -> None:
        """The tray, the hotkey, --lesson-now: always the window, at once."""
        if self.window.isVisible():
            self.window.raise_()
            self.window.activateWindow()
            return
        lesson = self._next_lesson()
        if lesson:
            self._present(lesson)
        else:
            self.notice("Nothing to study right now. (On the very first start, DAHungarianTutor's "
                        "cards and recordings take about ten seconds to add, longer on a "
                        "slow disk.)", 8)
        self._update_tooltip()

    def show_lesson(self) -> bool:
        lesson = self._next_lesson()
        if lesson:
            self._present(lesson)
        return lesson is not None

    def _queue(self) -> list[dict]:
        return debt.load(self.conn, self.unsaved_state.get(debt.KEY))

    def _next_lesson(self) -> lessons.Lesson | None:
        """The morning's useful phrase (once, after the morning), the oldest debt, then
        what the selector picks (what's due first)."""
        try:
            lr = self.cfg.learning
            if lr.phrase_of_the_day and phrase.due(self.conn, now_local(), lr.morning):
                vid = phrase.choose(self.conn, now_local())
                if vid is not None:
                    return lessons.build_phrase(self.conn, vid)
            entries = self._queue()
            for index, owed in enumerate(entries):
                if owed.get("item") is None:
                    # A held-back slot only counts once there's something to show.
                    lesson = self._fresh_lesson()
                    if lesson is None:
                        return None
                else:
                    lesson = self._snoozed_lesson(owed)
                    if lesson is None:
                        continue
                self._remember(debt.KEY, db.dumps(entries[index + 1:]))
                return lesson
            if entries:  # every snoozed item has gone or is no longer eligible
                self._remember(debt.KEY, "[]")
            return self._fresh_lesson()
        except sqlite3.OperationalError as exc:
            log.info("no lesson now: %s", exc)
            return None

    def _snoozed_lesson(self, owed: dict) -> lessons.Lesson | None:
        item = owed["item"]
        if owed.get("phrase") is not None:
            known = self.conn.execute("SELECT known FROM study_vocab WHERE id=?",
                                      (owed["phrase"],)).fetchone()
            if known is None or known[0]:
                return None                     # gone, or marked Known since
            try:
                return lessons.build_phrase(self.conn, owed["phrase"])
            except (LookupError, TypeError):
                return None                     # the word has gone
        kind = self.conn.execute("SELECT kind FROM items WHERE id=?",
                                 (item,)).fetchone()
        if kind is None:
            return None
        if kind[0] in ("grammar", "form") and not selector.can_resume(
                self.conn, item, kind[0]):
            return None
        if kind[0] == "form":
            try:
                return lessons.build(self.conn, item)
            except (LookupError, TypeError):
                return None                     # the drill's form has gone
        if kind[0] == "grammar":
            exercise = owed.get("exercise")
            usable = self.conn.execute(
                f"SELECT 1 FROM exercises e WHERE e.id=? AND e.item_id=? "
                f"AND {selector.USABLE}", (exercise, item)).fetchone()
            try:
                lesson = lessons.build(
                    self.conn, item,
                    exercise_id=exercise if usable else None)
            except LookupError:
                return None                 # nothing ready for it any more
            # Undo complete can cancel a review before the first answer. Don't
            # introduce the point again through the snooze queue. Older queues
            # didn't distinguish new first-step questions from reviews.
            if (lesson.new_point and not owed.get("new")
                    and lesson.point in grammar_course.course_points(grammar_course.load())):
                return None
            return lesson
        if kind[0] in ("sentence", "question"):
            try:
                return lessons.build(self.conn, item, new=bool(owed.get("new")))
            except (LookupError, TypeError):
                return None                 # the course has gone
        # A word taken out of lessons or flagged since it was snoozed waits too.
        row = self.conn.execute(
            "SELECT v.known FROM items i JOIN study_vocab v ON v.id=i.ref_id WHERE i.id=? "
            "AND i.suspended=0 AND v.kind!='letter' AND NOT EXISTS "
            "(SELECT 1 FROM flags f WHERE f.vocab_id=v.id AND f.resolution IS NULL)",
            (item,)).fetchone()
        if row is not None and not row[0]:
            return lessons.build(self.conn, item, new=bool(owed.get("new")))
        return None

    def _mix(self) -> selector.Mix:
        lr = self.cfg.learning
        return selector.Mix(lr.new_words_per_day, lr.grammar_ratio, lr.new_grammar_per_day,
                            lr.new_point_accuracy_gate, lr.course_ratio,
                            lr.new_sentences_per_day, lr.words_per_grammar_point,
                            lr.early_grammar_per_day, lr.new_word_share)

    def _fresh_lesson(self) -> lessons.Lesson | None:
        mix = self._mix()
        card = self._lesson_card(mix)
        if card is not None:
            return card
        choice = selector.next_item(self.conn, db.now(), mix, exclude=self.last_item,
                                    rng=self.rng)
        if choice is None:
            return None
        if self.factory and choice.kind == "grammar":
            self.factory.poke()              # one used: make the next
        listen = (not choice.new and not choice.needs_recall
                  and self.cfg.tts.listening_share > 0
                  and self.rng.random() < self.cfg.tts.listening_share)
        if listen and choice.kind == "grammar":
            # Dictation never counts as recalling the rule. Even at 100% listening
            # the learner must get a chance to unlock the following points.
            key = self.conn.execute(
                "SELECT g.key FROM grammar_points g JOIN items i ON i.ref_id=g.id "
                "WHERE i.id=?", (choice.item_id,)).fetchone()[0]
            listen = key in selector.recalled_points(self.conn)
        return lessons.build(self.conn, choice.item_id, new=choice.new,
                             exercise_id=choice.exercise_id, listen=listen)

    def _lesson_card(self, mix: selector.Mix) -> lessons.Lesson | None:
        """The card that says which grammar lesson is next, when its turn has come
        (selector.lesson_due): once a day at most, among the usual lessons. New grammar
        starts in the grammar lessons, so this is how the learner hears it's time."""
        day = phrase.today(now_local())
        if mix.grammar_ratio <= 0 or self._state(grammar_course.CARD_DAY) == day:
            return None                          # no grammar wanted, or said today
        course = grammar_course.load()
        grammar_course.update_done(self.conn, course)
        due = selector.lesson_due(self.conn, db.now(), mix)
        if due is None:
            return None
        db.set_state(self.conn, grammar_course.CARD_DAY, day)
        return lessons.build_lesson_card(due.lesson.number, due.lesson.title, due.left,
                                         due.total,
                                         first=not grammar_course.started(self.conn))

    def _open_lesson(self) -> None:
        """The card's button: its grammar lesson, in the grammar lessons window."""
        if self.lesson is None or self.lesson.mode != lessons.LESSON_CARD:
            return
        self._end_session()
        self.show_grammar()
        self.grammar_window.show_next()

    def _present(self, lesson: lessons.Lesson, unbidden: bool = False) -> None:
        """Show the lesson. `unbidden`: it pops up by itself (its time came), not asked
        for: the window ignores keys for a moment (they were meant elsewhere)."""
        self.audio.load(lesson.audio)
        if not self.audio.has_audio():
            lesson = lessons.without_recording(self.conn, lesson)
        self.lesson = lesson
        lessons.question_open(self, lesson)     # the dictionary stays while it's open
        self.last_item = lesson.item_id
        lesson.shown_at = db.now()
        lesson.started_at = lesson.submitted_at = None
        lesson.hints = lesson.replays = 0
        self.compared = False
        pix = self.pictures.picture(lesson.images,
                                    lambda late: self._late_picture(lesson, late))
        self.window.position = self.cfg.ui.position
        self.window.show_lesson(lesson, pix, self.audio.has_audio(), unbidden=unbidden)
        if lesson.vocab_id is not None:
            # A word already marked Known (a phrase asked for, one snoozed): it says so,
            # and K undoes it.
            try:
                row = self.conn.execute("SELECT known FROM study_vocab WHERE id=?",
                                        (lesson.vocab_id,)).fetchone()
            except sqlite3.OperationalError:
                row = None
            if row is not None and row[0]:
                self.window.show_known(True)
        if lesson.display_only:
            # Nothing to answer: Next at once.
            self._set_next()
        # Heard as it's shown: a card you answer by ear, and anything new (a word or a
        # sentence met for the first time is heard before it's typed).
        if lesson.mode in ("listen", "respond", "phrase", "read", "new"):
            self.audio.play_next()

    def _audio_started(self, name: str) -> None:
        """The red mark beside Play while a recording no person has checked plays (an
        example's has its own mark in More)."""
        lesson = getattr(self, "lesson", None)
        if lesson is not None:
            self.window.show_unsure(name in lesson.unsure_audio)

    def _owed(self) -> int:
        """How many lessons are owed (Next gives these first): missed ones (the debt), the
        morning's useful phrase if not yet shown, and reviews whose time has come."""
        try:
            lr = self.cfg.learning
            phrase_owed = lr.phrase_of_the_day and phrase.due(self.conn, now_local(),
                                                               lr.morning)
            return (len(self._queue()) + int(bool(phrase_owed))
                    + selector.due_now(self.conn, db.now()))
        except sqlite3.OperationalError:
            return 0

    def _set_next(self) -> None:
        """Next's count, and a line under the lesson when there's something to say about
        what Next gives: a lot of reviews waiting, or only practice of cards met."""
        owed = self._owed()
        message = self._catch_up()
        # A new sentence is only recorded on Next, when its dictation can become due.
        if not message and not owed and self.lesson.mode != "read":
            message = self._practice_only()
        self.window.set_next(owed, message)

    def _practice_only(self) -> str:
        """Once a day, when nothing is due and today's new words have all been met: a line
        that says Next brings back cards already met, ahead of their time. Without it, a
        learner pressing Next met the same dozen cards six times each and thought the
        app was stuck."""
        try:
            day = phrase.today(now_local())
            if self._state(PRACTICE_ONLY_DAY) == day:
                return ""
            now = db.now()
            mix = self._mix()
            if not selector.practice_only(self.conn, now, mix, self.last_item):
                return ""
            if (mix.grammar_ratio > 0 and self._state(grammar_course.CARD_DAY) != day
                    and selector.lesson_due(self.conn, now, mix) is not None):
                return ""
            due = selector.next_due(self.conn)
        except sqlite3.OperationalError:
            return ""
        self._remember(PRACTICE_ONLY_DAY, day)
        n = mix.new_words_per_day
        done = (f"You've met all {n} of today's new words" if n > 1
                else "You've met today's new word" if n else "New words are set to 0 a day")
        when = ""
        if due is not None:
            local = due.astimezone(now_local().tzinfo)
            when = (f" The next review is due at {local:%H:%M}."
                    if local.date() == now_local().date() else
                    " The next review is due tomorrow." if local.date()
                    == (now_local() + timedelta(days=1)).date() else "")
        return (f"{done}, and nothing is due now: Next brings back cards you've already "
                f"met, ahead of their time, so the same few come round often.{when} For "
                "more new words, raise New words in Settings › Learning.")

    def _catch_up(self) -> str:
        """Once a day, when more than a day's worth of reviews is waiting: a line under
        the lesson that says so, and that Next catches up. (New words give way until
        then: selector.new_word_owed.)"""
        try:
            day = phrase.today(now_local())
            if self._state(REVIEWS_WAITING_DAY) == day:
                return ""
            waiting = selector.reviews_waiting(self.conn, db.now())
        except sqlite3.OperationalError:
            return ""
        if not waiting:
            return ""
        self._remember(REVIEWS_WAITING_DAY, day)
        return (f"You have {waiting} reviews waiting, more than a day's worth. Press Next "
                "(N) a few times to catch up. New words slow down until you have.")

    def _owe(self, lesson: lessons.Lesson) -> None:
        """Snooze: into the debt, and back in snooze_minutes."""
        if lesson.mode == lessons.LESSON_CARD:
            return                               # said for today: nothing is owed
        try:
            entries = self._queue()
            debt.append(entries, lesson.item_id, lesson.new_point or lesson.mode in ("new", "read"),
                        exercise=lesson.exercise_id,
                        phrase=lesson.vocab_id if lesson.mode == "phrase" else None)
            self._remember(debt.KEY, db.dumps(entries))
        except sqlite3.OperationalError:
            return
        self.next_at = now_local() + timedelta(minutes=self.cfg.schedule.snooze_minutes)

    def _late_picture(self, lesson: lessons.Lesson, pix: QPixmap) -> None:
        # Only on the lesson that asked: the download may outlast it.
        if lesson is self.lesson and self.window.isVisible():
            self.window.set_picture(pix)

    def _typing_started(self) -> None:
        if self.lesson is not None and self.lesson.started_at is None:
            self.lesson.started_at = db.now()

    def _replay(self) -> None:
        """Ctrl+Space: the same speaker again, counted while the card is unanswered. A
        new word with a sound to compare: the word, then the one it's mixed up with."""
        lesson = self.lesson
        if not self.audio.has_audio():
            return
        if lesson is not None and lesson.submitted_at is None:
            lesson.replays += 1
        if (lesson is not None and lesson.compare_audio and self.audio.index >= 0
                and not self.compared):
            self.audio.play_aside(lesson.compare_audio[0])
            self.compared = True
            return
        self.compared = False
        self.audio.replay()

    def _another_speaker(self) -> None:
        """Ctrl+Shift+Space: the next recording of it, then a speech voice not heard yet
        (made once, off this thread, and kept), then round the speakers again. One of
        NanoGPT's voices, when another engine reads the sentences, is made only once the
        learner agrees (tts.another_voice: ask), as it's paid for with their key."""
        lesson = self.lesson
        if lesson is None or not self.audio.has_audio():
            return
        if lesson.submitted_at is None:
            lesson.replays += 1
        self.window.hide_voice_offer()
        if self.audio.index + 1 < len(self.audio.files):
            self.audio.play_next()
            self._say_speaker()
            return
        self._next_voice(lesson, paid=lesson is not self.paid_declined)

    def _next_voice(self, lesson: lessons.Lesson, paid: bool) -> None:
        """A voice not heard yet: one made already, else the first to make (one of
        NanoGPT's asked about first); `paid`: NanoGPT's may be offered. None left: round
        the speakers again."""
        engine = self.speech_engine()
        text = tts_cache.word_text(lesson.hu)
        voices: list[tuple[str, tts_cache.Engine]] = []
        try:
            if text:
                heard = {tts_cache.voice_of(self.conn, f) for f in self.audio.files}
                more = tts_cache.other_voices(engine, self.paid_voices(engine) if paid else None)
                voices = [(v, e) for v, e in more if v not in heard]
            made = next((n for v, _ in voices
                         if (n := tts_cache.cached_as(self.conn, text, v))), None)
        except sqlite3.OperationalError:
            voices, made = [], None
        if made and self.audio.add(made):
            self._say_speaker()
        elif voices:
            voice, maker = voices[0]
            if (tts_cache.is_paid_extra(engine, maker)
                    and self.cfg.tts.another_voice != "make"):
                self.voice_offer = (lesson, text, maker, voice)
                self.window.offer_voice(tts_cache.voice_label(voice))
            else:
                self._make_voice(lesson, text, maker, voice)
        elif len(self.audio.files) > 1:
            self.audio.play_next()
            self._say_speaker()
        else:
            self.audio.replay()
            self.window.show_speaker(ONE_SPEAKER)

    def _voice_offer_answered(self, answer: str) -> None:
        """The learner's answer to "make one of NanoGPT's voices?": yes, always (and
        never asked again), or no (free voices only, for this card)."""
        offer, self.voice_offer = self.voice_offer, None
        self.window.hide_voice_offer()
        if offer is None or offer[0] is not self.lesson or self._making_voice():
            return
        lesson, text, maker, voice = offer
        if answer == "no":
            self.paid_declined = lesson
            self._next_voice(lesson, paid=False)
            return
        if answer == "always":
            self._always_make_voices()
        self._make_voice(lesson, text, maker, voice)

    def _always_make_voices(self) -> None:
        """"Always": NanoGPT's voices are made without asking from now on (Settings ›
        Audio › Another speaker), and an open Settings shows it too."""
        updated = copy.deepcopy(self.cfg)
        updated.tts.another_voice = "make"
        if self._save_config(updated, "another speaker"):
            self.cfg.tts.another_voice = "make"
            if self.settings_dialog is not None:
                self.settings_dialog.show_another_voice("make")
        else:
            self.notice("Couldn't save that choice. The tutor will ask again next time; you "
                        "can set it in Settings › Audio › Another speaker.")

    def _save_config(self, updated: config.Config, what: str) -> bool:
        """Save the settings within a second: a slow write must neither hold the windows
        nor replace a later save."""
        limit = 1.0
        deadline = time.monotonic() + limit
        try:
            stall_guard.within(limit, lambda: config.save(updated, deadline=deadline))
        except (OSError, stall_guard.NotAnswering) as exc:
            log.info("%s not saved: %s", what, exc)
            return False
        return True

    def _speakers(self) -> list[tuple[str, str, bool]]:
        """Everyone who can say this card's words: its recordings and the voices made
        (the one playing ticked), then the voices that can be made, each made when
        chosen. (what the menu says, its key, playing now)"""
        lesson = self.lesson
        if lesson is None or not self.audio.has_audio():
            return []
        files, now = list(self.audio.files), self.audio.current()
        engine = self.speech_engine()
        try:
            voices = {f: tts_cache.voice_of(self.conn, f) for f in files}
            text = tts_cache.word_text(lesson.hu)
            more = [(v, e) for v, e in tts_cache.other_voices(engine, self.paid_voices(engine))
                    if v not in voices.values()] if text else []
            made = {v: tts_cache.cached_as(self.conn, text, v) for v, _ in more}
        except sqlite3.OperationalError:
            return []
        people = [f for f in files if not voices[f]]
        out = []
        for f in files:
            what = (f"{tts_cache.voice_label(voices[f])} (a computer voice)" if voices[f]
                    else f"Recording {people.index(f) + 1}" if len(people) > 1
                    else "The recording")
            out.append((what, f, f == now))
        for v, maker in more:
            what = f"{tts_cache.voice_label(v)} (a computer voice)"
            if not made[v]:
                what += (", made with your NanoGPT key when chosen (about a tenth of a cent)"
                         if tts_cache.is_paid_extra(engine, maker) else ", made when chosen")
            out.append((what, made[v] or f"voice:{v}", False))
        return out

    def _choose_speaker(self, key: str) -> None:
        """One chosen from the speakers: played, and Play repeats it from then on. (A
        voice the menu says is paid for is made without asking again: choosing it is
        the answer.)"""
        lesson = self.lesson
        if lesson is None or not self.audio.has_audio() or self._making_voice():
            return
        if lesson.submitted_at is None:
            lesson.replays += 1
        self.voice_offer = None
        self.window.hide_voice_offer()
        if key.startswith("voice:"):
            voice = key.removeprefix("voice:")
            engine = self.speech_engine()
            maker = next((e for v, e in tts_cache.other_voices(engine, self.paid_voices(engine))
                          if v == voice), None)
            if maker is not None:
                self._make_voice(lesson, tts_cache.word_text(lesson.hu), maker, voice)
            return
        if self.audio.add(key):
            self._say_speaker()

    def _making_voice(self) -> bool:
        """A voice is being made: the menu's button waits for it (and so does this)."""
        return not self.window.voice_button.isEnabled()

    def _make_voice(self, lesson: lessons.Lesson, text: str, engine, voice: str) -> None:
        self.voice_serial += 1
        serial = self.voice_serial
        self.voice_for = lesson
        self.window.show_speaker(f"Making another voice ({tts_cache.voice_label(voice)})…",
                                 making=True)

        def work() -> None:
            try:
                conn = db.connect()
                try:
                    result = tts_cache.speak_as(conn, text, engine, voice)
                finally:
                    conn.close()
            except Exception as exc:                # a miss to say, not a crash
                log.info("another speaker: %s", exc)
                result = exc
            _late_emit(self.voice_made, serial, result)

        threading.Thread(target=work, name="dateacher-voice", daemon=True).start()
        # Whatever the thread does, the button is back after the limit.
        limit = tts_cache.render_limit(engine.engine) + VOICE_SLACK
        QTimer.singleShot(int(limit * 1000), self,
                          lambda: self._voice_made(serial, TimeoutError("it took too long")))

    def _voice_made(self, serial: int, result) -> None:
        if serial != self.voice_serial:
            return                                  # late: already answered or timed out
        self.voice_serial += 1
        if self.lesson is not self.voice_for or not self.window.isVisible():
            return                                  # another lesson now (it's kept anyway)
        if isinstance(result, Exception) or not result or not self.audio.add(result):
            self.window.show_speaker(f"No other voice this time: {result or 'none made'}")
            return
        self._say_speaker()

    def _say_speaker(self) -> None:
        """Who's speaking: a person's recording (which of how many) or a computer voice."""
        name = self.audio.current()
        try:
            voices = {f: tts_cache.voice_of(self.conn, f) for f in self.audio.files}
        except sqlite3.OperationalError:
            return
        if voices.get(name):
            text = f"Now: {tts_cache.voice_label(voices[name])} (a computer voice)"
        else:
            people = [f for f in self.audio.files if not voices[f]]
            text = f"Now: recording {people.index(name) + 1} of {len(people)}"
        self.window.show_speaker(text)

    def _submitted(self, text: str) -> None:
        if self.lesson is None or self.window.answered or self.window.waiting:
            return
        lesson = self.lesson
        lesson.submitted_at = db.now()          # the grader's wait isn't the learner's
        local = lessons.grade_answer(lesson, text)
        if local.result == "wrong" and lesson.mode == "en_hu":
            try:
                other = lessons.rival(self.conn, lesson, text)
            except sqlite3.OperationalError:
                other = None                # an import holds the database: as typed
            if other:
                # Not wrong, and not for the grader (which would keep it as this word's).
                self.window.show_other_word(other)
                return
        ai = self.cfg.ai
        wanted = ai.grade == "all" or lesson.translation
        # No key for the grader: no call; the miss is simply a miss, the answer shown.
        can = roles.available(ai, "grader", ai_keys.peek) is not False
        if not can and not lesson.accepted:
            self.pending_answer = text
            self.window.show_self_mark("", "There is no answer key for this question")
            return
        if (local.result == "wrong" and lesson.ai_task and can and wanted
                and not lessons.picked_wrong(lesson, text)):
            # Free text that matched nothing stored: ask the AI grader, off this thread.
            self.grade_serial += 1
            serial = self.grade_serial
            self.pending_answer = text
            limit = ai.grader_timeout
            self.window.show_checking()

            def work() -> None:
                try:
                    grader = roles.model(ai, "grader", roles.key_state)
                    verdict = ai_grader.grade(grader, lesson.ai_task, lesson.accepted, text,
                                              timeout=limit,
                                              hungarian=not lesson.english_answer)
                except AIError as exc:
                    verdict = exc
                except Exception as exc:        # anything else: a miss to mark, not a crash
                    log.warning("grader: %s", exc, exc_info=True)
                    verdict = AIError(f"the grader failed: {exc}")
                _late_emit(self.graded, serial, verdict)

            threading.Thread(target=work, name="dateacher-grader", daemon=True).start()
            # Whatever the thread does, the lesson moves on after the limit.
            QTimer.singleShot(int((limit + 1.5) * 1000), self,
                              lambda: self._graded(serial, AIError("no answer in time")))
            return
        if local.result == "wrong" and self.slip_for is not lesson:
            # No grader to call it understandable: a typing slip is asked again, once.
            try:
                slip = lessons.typing_slip(self.conn, lesson, text)
            except sqlite3.OperationalError:
                slip = False                # an import holds the database: as typed
            if slip:
                self.slip_for = lesson      # the next answer is graded as it is
                self.window.show_slip()
                return
        self._finish(text)

    def _graded(self, serial: int, verdict) -> None:
        if serial != self.grade_serial or self.window.waiting != "checking" or not self.lesson:
            return                                  # late, or already decided
        if isinstance(verdict, NoKey) and self.lesson.accepted:
            self._finish(self.pending_answer)          # no grader after all: as typed
            return
        if isinstance(verdict, Exception):
            log.info("grader: %s", verdict)
            self.window.show_self_mark(self.lesson.answer_first, "The grader didn't answer")
            return
        if verdict.add:
            try:
                lessons.accept_variant(self.conn, self.lesson, self.pending_answer)
            except sqlite3.OperationalError:
                pass
        self._finish(self.pending_answer, verdict.result, verdict.model, verdict.explanation)

    def _explained(self, serial: int, result) -> None:
        if not isinstance(result, Exception):
            key, data, model = result
            if key:
                try:
                    explain.save(self.conn, key, data, model)     # even if it came late
                except sqlite3.OperationalError:
                    pass
        if serial != self.explain_serial or self.lesson is None:
            return
        self.explain_serial += 1                       # answered: the time limit is moot
        if isinstance(result, Exception):
            log.info("explain: %s", result)
            why = (NO_KEY_FOR_EXPLAIN if isinstance(result, NoKey) else str(result))
            self.window.show_explanation_failed(why)
        else:
            self.window.show_explanation(explain.render(result[1]))

    def _self_marked(self, right: bool) -> None:
        if self.window.waiting == "self_mark":
            self._finish(self.pending_answer, "correct" if right else "wrong", "self")

    def _finish(self, text: str, result: str | None = None, model: str | None = None,
                explanation: str = "") -> None:
        self.unsaved = None
        try:
            answered = lessons.record(self.conn, self.lesson, text, self.scheduler,
                                      result=result, grader_model=model,
                                      explanation=explanation)
        except sqlite3.OperationalError:
            # Keep the verdict (the grader's, or the learner's own): Enter saves it.
            self.unsaved = (text, result, model, explanation)
            self.window.show_save_failed()
            return
        lessons.question_open(self, None)       # answered and explained
        self.window.show_result(answered, self.lesson.mode, gave_up=model == "dont_know")
        self._set_next()
        if self.cfg.ui.autoplay_audio:
            self.audio.replay()                 # the speaker heard before the answer
        self._update_tooltip()
        # Also explain after Enter saves a missed answer on the second try.
        if model == "dont_know" and roles.available(self.cfg.ai, "explainer",
                                                    ai_keys.peek) is not False:
            self._explain()

    def _dont_know(self) -> None:
        """The answer, counted as missed, and the AI's explanation of it."""
        if self.lesson is None or self.window.answered or self.window.waiting:
            return
        self._finish("", "wrong", "dont_know")

    def _explain(self) -> None:
        lesson = self.lesson
        if lesson is None or not self.window.answered or lesson.mode == lessons.LESSON_CARD:
            return
        try:
            key = explain.key_for(self.conn, lesson)
            kept = explain.cached(self.conn, key)
        except sqlite3.OperationalError:
            key, kept = "", None
        if kept:
            self.window.show_explanation(explain.render(kept))
            return
        ai = self.cfg.ai
        model = roles.model(ai, "explainer", ai_keys.peek)
        if not model:
            self.window.show_explanation_failed("no model for explanations (Settings › AI)")
            return
        if roles.available(ai, "explainer", ai_keys.peek) is False:
            self.window.show_explanation_failed(NO_KEY_FOR_EXPLAIN)
            return
        self.explain_serial += 1
        serial = self.explain_serial
        prompt = explain.prompt_for(lesson)
        self.window.show_explaining(model.partition(":")[2] or model)

        def work() -> None:
            try:
                data, served = explain.ask(roles.model(ai, "explainer", roles.key_state),
                                           prompt)
                result = (key, data, served)
            except AIError as exc:
                result = exc
            except Exception as exc:            # anything else: said, not a crash
                log.warning("explain: %s", exc, exc_info=True)
                result = AIError(f"the explanation failed: {exc}")
            _late_emit(self.explained, serial, result)

        threading.Thread(target=work, name="dateacher-explain", daemon=True).start()
        QTimer.singleShot(int((explain.TIMEOUT + 2) * 1000), self,
                          lambda: self._explained(serial, AIError("no answer in time")))

    def _ask(self) -> None:
        """Q: a short chat with the AI about this card (gui/ask_window.py); one at a time,
        and nothing of it kept."""
        lesson = self.lesson
        if lesson is None or not self.window.answered or lesson.mode == lessons.LESSON_CARD:
            return
        from .. import ask
        w = self.window
        result = w.result.accessibleName() or w.result.text()
        shown = w.deep.text() if w.deep_area.isVisible() else ""
        from PySide6.QtGui import QTextDocumentFragment
        chat = ask.Chat(ask.context_for(
            lesson, w.answer.text().strip(), QTextDocumentFragment.fromHtml(result).toPlainText(),
            QTextDocumentFragment.fromHtml(shown).toPlainText()))
        asked = lesson.hu if lesson.prompt == "Listen" else lesson.prompt
        about = asked if asked == lesson.answer_first else f"{asked} ({lesson.answer_first})"
        self._open_question(about, chat)

    def _open_question(self, about, chat) -> None:
        from .ask_window import AskWindow
        ai = self.cfg.ai
        if not roles.model(ai, "explainer", ai_keys.peek):
            no_model = "Questions need an AI model: Settings › AI."
        elif roles.available(ai, "explainer", ai_keys.peek) is False:
            no_model = "Questions need an AI key: Settings › AI."
        else:
            no_model = ""
        if self.ask_window is not None:
            self.ask_window.close()
            self.ask_window.deleteLater()     # its late answer, if any, is let go of
        self.ask_window = AskWindow(about, chat,
                                    lambda: roles.model(ai, "explainer", roles.key_state),
                                    no_model)
        self.ask_window.installEventFilter(self)
        self.ask_window.show()
        self.ask_window.raise_()
        self.ask_window.activateWindow()
        self.ask_window.input.setFocus()

    def _snooze(self) -> None:
        if self.lesson:
            self._owe(self.lesson)
        self._close_lesson()
        self._update_tooltip()

    def _finished(self) -> None:
        self._record_read()
        self._end_session()

    def _end_session(self) -> None:
        self._close_lesson()
        self.next_at = self._schedule_next()
        self._update_tooltip()

    def _record_read(self) -> None:
        if self.lesson is not None and self.lesson.mode == "read":
            # A sentence read and heard: that's meeting it (closing it counts too).
            try:
                lessons.record(self.conn, self.lesson, self.lesson.hu, self.scheduler)
            except sqlite3.OperationalError:
                self._owe(self.lesson)              # busy (an import): it comes back
        elif self.lesson is not None and self.lesson.mode == "preview":
            # A dictation whose recording is missing: not scored, so it waits a day
            # rather than come back at every lesson while the file is gone.
            try:
                lessons.postpone(self.conn, self.lesson.item_id)
            except sqlite3.OperationalError:
                pass                                # busy: it may come once more

    def _next(self) -> None:
        """Another lesson straight away: what's owed first (missed lessons, reviews due),
        then new words and sentences (within the day's limits), then practice. Extra
        lessons never hold back the automatic one: it comes at the usual random gap after
        the last lesson, however many were done."""
        if self.lesson is None or not self.window.answered or self.window.waiting:
            return
        self._record_read()
        lesson = self._next_lesson()             # the audio stops as the next one loads
        if lesson is None:
            # The sentence just read has already been recorded above.
            self._end_session()
            return
        self._present(lesson)
        self.next_at = self._schedule_next()        # the usual gap, from this lesson
        self._update_tooltip()

    def _known(self, known: bool = True) -> None:
        """K: the word is marked Known, and the window stays, saying so with an Undo
        (one stray key used to mark it and close the window without a word)."""
        lesson = self.lesson
        if lesson is None or (lesson.vocab_id is None and not lesson.point):
            return
        try:
            if lesson.vocab_id is not None:
                lessons.set_known(self.conn, lesson.vocab_id, known)
            else:
                grammar_course.set_known(self.conn, lesson.point, known)
        except sqlite3.OperationalError:
            self.window.show_known_failed()
            return
        self.window.show_known(known)
        if self.word_list and self.word_list.isVisible():
            self.word_list.refresh()
        self._update_tooltip()

    def _flagged(self) -> None:
        self.flag_id = None
        if self.lesson:
            try:
                kind = self.conn.execute("SELECT kind FROM items WHERE id=?",
                                         (self.lesson.item_id,)).fetchone()
                if kind and kind[0] == "form":
                    self.flag_id = lessons.flag_drill(self.conn, self.lesson.item_id)
                else:
                    with db.transaction(self.conn):     # the flag and the exercise's hold
                        self.flag_id = lessons.flag(self.conn, self.lesson.vocab_id,
                                                    exercise_id=self.lesson.exercise_id)
            except sqlite3.OperationalError:
                pass

    def _flag_note(self, note: str) -> None:
        if self.flag_id is not None:
            try:
                lessons.note_flag(self.conn, self.flag_id, note)
            except sqlite3.OperationalError:
                pass

    def _close_lesson(self) -> None:
        self.audio.stop()
        self.window.hide()
        self.lesson = None
        self.slip_for = None
        lessons.question_open(self, None)
        self.unsaved = None

    # -- other windows -------------------------------------------------------------------

    def show_words(self) -> None:
        if self.word_list is None:
            self.word_list = WordListWindow(self.conn, self.pictures)
            self.word_list.changed.connect(self._update_tooltip)
        self.word_list.refresh()
        self.word_list.show()
        self.word_list.raise_()
        self.word_list.activateWindow()

    def show_phrase(self) -> None:
        if self.window.isVisible():
            self.window.raise_()
            return
        try:
            vid = phrase.choose(self.conn, now_local())       # another each time
        except sqlite3.OperationalError:
            return
        if vid is None:
            self.notice("No phrase to show: every phrase in your words is marked "
                        "Known.", 5)
            return
        self._present(lessons.build_phrase(self.conn, vid))

    def show_courses(self) -> None:
        from .course_window import CourseWindow
        if self.course_window is None:
            self.course_window = CourseWindow(self.conn)
            self.course_window.installEventFilter(self)
        self.course_window.refresh()
        self.course_window.show()
        self.course_window.raise_()

    def show_alphabet(self) -> None:
        from .alphabet_window import AlphabetWindow
        if self.alphabet_window is None:
            self.alphabet_window = AlphabetWindow(
                muted=self._state(ALPHABET_MUTED) == "1",
                on_mute=lambda muted: self._remember(ALPHABET_MUTED, "1" if muted else "0"))
            self.alphabet_window.installEventFilter(self)
        self.alphabet_window.show()
        self.alphabet_window.raise_()
        self.alphabet_window.activateWindow()

    def show_grammar(self) -> None:
        from .grammar_window import GrammarWindow
        if self.grammar_window is None:
            self.grammar_window = GrammarWindow(self.conn, lambda: self.cfg,
                                                lambda: self.scheduler)
            self.grammar_window.installEventFilter(self)
            self.grammar_window.changed.connect(self._update_tooltip)
        was_open = self.grammar_window.isVisible()
        self.grammar_window.refresh()
        if not was_open:
            self.grammar_window.reopened()
        self.grammar_window.show()
        self.grammar_window.raise_()
        self.grammar_window.activateWindow()

    def show_verbs(self) -> None:
        from .verb_window import VerbWindow
        if self.verb_window is None:
            try:
                self.verb_window = VerbWindow(self.conn, lambda: self.cfg, self.speech_engine,
                                              self._remember, self._open_question)
            except sqlite3.OperationalError:
                self.notice("Couldn’t load your verb practice. Try again after the import.")
                return
            self.verb_window.installEventFilter(self)
        self.verb_window.show()
        self.verb_window.raise_()
        self.verb_window.activateWindow()

    def show_conversation(self) -> None:
        from .conversation_window import ConversationWindow
        if self.conversation_window is None:
            self.conversation_window = ConversationWindow(self.conn, lambda: self.cfg,
                                                          self.speech_engine)
            self.conversation_window.installEventFilter(self)
        self.conversation_window.show()
        self.conversation_window.raise_()
        self.conversation_window.activateWindow()

    def show_stats(self) -> None:
        if self.stats_window is None:
            self.stats_window = StatsWindow(self.conn, self.cfg)
            self.stats_window.changed.connect(self._update_tooltip)
        self.stats_window.cfg = self.cfg
        self.stats_window.refresh()
        self.stats_window.show()
        self.stats_window.raise_()
        self.stats_window.activateWindow()

    def show_review(self) -> None:
        if self.review_window is None:
            self.review_window = ReviewWindow(self.conn)
            self.review_window.changed.connect(self._update_tooltip)
            self.review_window.changed.connect(lambda: self.factory and self.factory.poke())
        self.review_window.refresh()
        self.review_window.show()
        self.review_window.raise_()
        self.review_window.activateWindow()

    def show_import(self) -> None:
        if self.import_dialog is None:
            self.import_dialog = ImportDialog(
                self.cfg, web_pictures=db.get_state(self.conn, "web_pictures") != "off")
            self.import_dialog.imported.connect(self._imported)
            self.import_dialog.notice.connect(self.notice)
        self.import_dialog.show()
        self.import_dialog.raise_()
        self.import_dialog.activateWindow()

    def _imported(self) -> None:
        self._update_tooltip()
        if self.word_list and self.word_list.isVisible():
            self.word_list.refresh()

    def show_addons(self) -> None:
        self.show_settings(tab="Add-ons")

    def _addons_changed(self) -> None:
        self._imported()
        if self.factory:
            self.factory.poke()                  # new words: put them in order

    def _addons_finished(self, text: str, _mark: str = "") -> None:
        self.notice(f"Add-ons: {text}")

    def _needs_welcome(self) -> bool:
        # Check before the factory installs the built-in deck. Existing learners
        # may have dismissed just one of the old questions, or already studied.
        try:
            return not self.conn.execute(
                "SELECT 1 FROM state WHERE key IN (?, 'speech_offered', 'addons_offered', "
                "'ai_offered', 'deck_version', 'next_lesson_at') AND value != '' "
                "UNION ALL SELECT 1 FROM reviews LIMIT 1", (WELCOME,)).fetchone()
        except sqlite3.OperationalError:
            return False

    def show_welcome(self) -> None:
        if self.welcome is not None or self._state(WELCOME) or getattr(self, "quitting", False):
            return
        w = self.welcome = Welcome(self.conn, self.addon_import, self.speech_setup,
                                   tray=self.main_window is None)
        w.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        w.download.connect(self._welcome_download)
        w.save_key.connect(self._save_key)
        w.finished.connect(self._welcomed)
        if self._state("deck_version"):
            w.deck_ready()
        w.show()
        w.raise_()
        w.activateWindow()
        self._update_tooltip()

    def _welcome_download(self) -> None:
        self.speech_setup.start(list(self.cfg.tts.voices))

    def _welcomed(self, result: int) -> None:
        self.welcome = None
        self._remember(WELCOME)
        if getattr(self, "quitting", False):
            return
        self._update_tooltip()
        if result == Welcome.DialogCode.Accepted:
            self.lesson_now()

    def _save_key(self, provider: str, secret: str) -> None:
        # A keyring may ask for an unlock. Never wait here or display its errors,
        # which may contain the value we're trying to store.
        def work():
            try:
                ai_keys.set(provider, secret)
            except ai_keys.KeyringUnavailable:
                _late_emit(self.key_saved, provider, False)
            else:
                _late_emit(self.key_saved, provider, True)
        threading.Thread(target=work, daemon=True, name="welcome-key").start()

    def _key_saved(self, provider: str, ok: bool) -> None:
        if ok:
            if self.factory:
                self.factory.resume()
            self._update_tooltip()
        if self.welcome:
            self.welcome.key_result(provider, ok)
        elif not ok:
            self.notice("Couldn’t save your key. Unlock the keyring and try Settings › AI.")

    def offer_restart(self) -> None:
        """A new size is used from the next start (Qt reads it only then): offer to
        restart now. Not modal, so a lesson that pops up meanwhile works."""
        if self.restart_box is not None:
            self.restart_box.close()
        box = QMessageBox(
            QMessageBox.Icon.Question, "DAHungarianTutor: size",
            f"The new size ({size.LABELS[self.cfg.ui.size]}) is used once DAHungarianTutor "
            "starts again. Restart it now?")
        restart = box.addButton("Restart now", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)

        def answered() -> None:
            if self.restart_box is box:
                self.restart_box = None
            if box.clickedButton() is restart:
                self.restart_after = True
                QTimer.singleShot(0, self.quit)

        box.finished.connect(answered)
        box.open()
        self.restart_box = box

    def show_settings(self, tab: str = "") -> None:
        """One Settings window, not modal: a lesson that pops up meanwhile works. Asked
        for again, the open one comes forward, on the tab asked for."""
        dialog = self.settings_dialog
        if dialog is None:
            dialog = SettingsDialog(self.cfg, self.desktop, self.speech_setup,
                                    addons_panel=AddonsPanel(self.conn, self.addon_import),
                                    tab=tab)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.accepted.connect(lambda d=dialog: self._settings_saved(d.cfg))
            dialog.finished.connect(lambda _r, d=dialog: self._settings_closed(d))
            self.settings_dialog = dialog
        else:
            dialog.show_tab(tab)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _settings_closed(self, dialog: SettingsDialog) -> None:
        if self.settings_dialog is dialog:
            self.settings_dialog = None

    def _settings_saved(self, cfg: config.Config) -> None:
        old = self.cfg
        self.cfg = cfg
        # A save during startup settles the share, even if the learner kept 70%.
        if not self._state(GRAMMAR_SHARE):
            self._remember(GRAMMAR_SHARE)
        if not self._state(SPEECH_AUTO):
            self._remember(SPEECH_AUTO)
        self.scheduler = srs.make_scheduler(self.cfg.learning.desired_retention)
        if self.import_dialog:
            self.import_dialog.cfg = self.cfg
        if self.cfg.ui.theme != old.ui.theme:
            theme.apply(self.app, self.cfg.ui.theme)
        if self.cfg.ui.size != old.ui.size and self.cfg.ui.size != size.current():
            QTimer.singleShot(0, self, self.offer_restart)
        if self.cfg.ui.hotkey != old.ui.hotkey:
            self.hotkey_asked = True          # what the desktop says is said at once
            self.desktop.set_hotkey(self.cfg.ui.hotkey)
        if self.cfg.ui.position != old.ui.position:
            self.desktop.set_corner(self.cfg.ui.position)
        self.next_at = self._schedule_next()
        if self.factory:
            self.factory.resume()          # new keys or models: try again now
        self._update_tooltip()

    def _hotkey_result(self, text: str) -> None:
        """A shortcut just chosen in Settings that the desktop wouldn't take: said now,
        not only when Settings is next opened."""
        if not self.hotkey_asked or text.endswith("…"):
            return                                   # not asked, or still asking
        self.hotkey_asked = False
        if text != "off" and not text.startswith("bound"):
            self.notice(f"The shortcut {self.cfg.ui.hotkey} couldn't be set: {text}. "
                        "Choose another in Settings › Lesson window.")

    def _verb_note(self) -> None:
        changes = self._state(db.VERB_NOTE)
        if changes:
            self.notice(f"{changes} Your scores and history are saved. Continue in Verb "
                        "endings as usual. A copy from before the update is in backups.",
                        seconds=30, keep=True)
            self._remember(db.VERB_NOTE, "")

    def _shared_note(self) -> None:
        from .. import shared
        try:
            count = self._state(shared.NOTICE)
            self.conn.execute("DELETE FROM state WHERE key=?", (shared.NOTICE,))
        except sqlite3.OperationalError:
            return
        if count:
            change = ("1 repeated entry now shares a card" if count == "1"
                      else f"{count} repeated entries now share cards")
            self.notice(f"{change} with the same spelling. "
                        "Your progress and Known marks carry over. Open Words to see the "
                        "sources and recordings. A copy from before the update is in backups.",
                        seconds=30, keep=True)

    def _retired_note(self) -> None:
        """Once, after the add-ons our deck replaces were taken out: what went, and where
        the copy from before is."""
        from .. import decks
        try:
            text = self._state(decks.RETIRED_NOTE)
            if not text:
                return
            self.conn.execute("DELETE FROM state WHERE key=?", (decks.RETIRED_NOTE,))
        except sqlite3.OperationalError:
            return                              # busy: said next time
        note = json.loads(text)
        lost = note.get("lost", 0)
        said = (f"{' and '.join(note.get('addons', []))} "
                f"{'are' if len(note.get('addons', [])) > 1 else 'is'} no longer used: "
                "DAHungarianTutor has its own, more detailed cards for these words, with "
                "its own examples and recordings. Your progress on words both had carried "
                "over.")
        if lost:
            said += (f" {lost:,} words only they had, which you had studied, went with "
                     "them.")
        said += f" A copy of your word list from before is in {note.get('backup', 'backups')}."
        self.notice(said, seconds=30, keep=True)

    def _grammar_share_note(self) -> None:
        """Once, for a profile from before 1.0.0b4 whose grammar share is still that
        version's default: words now come more often than grammar, so the share becomes
        the new default, and the learner is told where to set it back."""
        if GRAMMAR_SHARE in self.unsaved_state or self._state(GRAMMAR_SHARE):
            return
        if self.settings_dialog is not None:
            # Wait for the learner to finish editing the copy opened at startup.
            self.settings_dialog.finished.connect(self._grammar_share_note)
            return
        if abs(self.cfg.learning.grammar_ratio - OLD_GRAMMAR_SHARE) >= 1e-9:
            self._remember(GRAMMAR_SHARE)
            return
        share = config.Learning.grammar_ratio
        updated = copy.deepcopy(self.cfg)
        updated.learning.grammar_ratio = share
        if not self._save_config(updated, "grammar share"):
            self.notice("Couldn't save the new grammar share. It stays at "
                        f"{round(OLD_GRAMMAR_SHARE * 100)}% for now. The tutor will try again "
                        "next time it starts. You can set it in Settings › Learning.",
                        seconds=30, keep=True)
            return
        self.cfg.learning.grammar_ratio = share
        self._remember(GRAMMAR_SHARE)
        self.notice("Words now come more often than grammar. Grammar's share of your "
                    f"lessons went from {round(OLD_GRAMMAR_SHARE * 100)}% to "
                    f"{round(share * 100)}%. You can change it in Settings › Learning › Grammar "
                    "share of reviews.", seconds=30, keep=True)

    def _speech_auto_note(self) -> None:
        """Once, for a profile from before 1.0.0b9: Piper was every profile's speech (the
        app saves every setting, chosen or not), and now Automatic is the default: with
        a NanoGPT key, NanoGPT's much clearer voices read sentences. The learner is told,
        and where to set Piper back."""
        if SPEECH_AUTO in self.unsaved_state or self._state(SPEECH_AUTO):
            return
        if self.settings_dialog is not None:
            # Wait for the learner to finish editing the copy opened at startup.
            self.settings_dialog.finished.connect(self._speech_auto_note)
            return
        if self.cfg.tts.engine != "piper":
            self._remember(SPEECH_AUTO)
            return
        updated = copy.deepcopy(self.cfg)
        updated.tts.engine = "auto"
        if not self._save_config(updated, "speech"):
            return                              # tried again next time it starts
        self.cfg.tts.engine = "auto"
        self._remember(SPEECH_AUTO)
        if self.factory:
            self.factory.poke()                 # upcoming sentences in the new voices
        self.notice("Speech is now set to Automatic. With a NanoGPT key, sentences that have "
                    "no recording are read by NanoGPT's voices (Microsoft MAI-Voice), which "
                    "are much clearer than Piper's: about a tenth of a cent a sentence, each "
                    "made once and kept. Without a key, Piper reads them as before. To keep "
                    "Piper, choose it in Settings › Audio › Speech.", seconds=30, keep=True)

    def _upgrade_note(self) -> None:
        """Once, after the upgrade that gave each deck's note its own media: what had to
        be taken off, and how it comes back."""
        try:
            lost = json.loads(self._state(db.UPGRADE_NOTE) or "{}")
            self.conn.execute("DELETE FROM state WHERE key=?", (db.UPGRADE_NOTE,))
        except (sqlite3.OperationalError, ValueError):
            return
        parts = [f"{n} {what}" for what, n in lost.items() if n]
        if not parts:
            return
        self.notice("This version fixes recordings and pictures that could show on the "
                    f"wrong word. {' and '.join(parts)} whose word wasn't certain were taken "
                    "off. To get the right ones back, import your add-ons again: Settings › "
                    "Add-ons › Import from this folder. (A copy of your word list from "
                    "before the update is in the backups folder.)", seconds=30, keep=True)

    def _ask_addon_fixes(self, recognised: list) -> None:
        """The add-ons a folder import found have fixes: use them? (fixes_question)"""
        from . import fixes_question
        parent = self.settings_dialog or self.welcome
        self.addon_import.answer(fixes_question.ask(recognised, parent))

    def _fresh_note(self) -> None:
        """Once, after the update that keeps each deck apart: the old word list was saved
        whole and a new one started (db._fresh_start)."""
        try:
            saved = self._state(db.FRESH_NOTE)
            self.conn.execute("DELETE FROM state WHERE key=?", (db.FRESH_NOTE,))
        except sqlite3.OperationalError:
            return
        if not saved:
            return                      # said already
        self.notice("This version tracks each source deck separately. "
                    "Your word list from before couldn't be split that way, so it was "
                    f"saved whole ({saved}) and a new one started. Import your decks again "
                    "(Settings › Add-ons), then tick the words you already know.",
                    seconds=30, keep=True)

    def notice(self, text: str, seconds: int = 8, keep: bool = False) -> None:
        """A short message: from the tray icon, or with no tray, in the main window.
        `keep`: said once and not to be lost (an upgrade's notes, which can come together):
        the window adds it under what it shows instead of replacing that."""
        self.last_notice = text
        if self.main_window is not None:
            self.main_window.show_notice(text, keep=keep)
            return
        self.tray.showMessage(APP_NAME, text, QSystemTrayIcon.MessageIcon.Information,
                              seconds * 1000)

    def show_main_window(self) -> None:
        """No system tray: a small window carries the menu instead (closing it quits)."""
        if self.main_window is None:
            self.main_window = MainWindow(self.tray.contextMenu(), self.lesson_now,
                                          on_close=self.quit)
            self._update_tooltip()
        self.main_window.showNormal()
        self.main_window.raise_()
        self.main_window.activateWindow()

    def show_about(self) -> None:
        if self.about_window is None:
            about = self.about_window = AboutWindow()
            about.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            about.finished.connect(lambda _r: self.about_window is about
                                   and setattr(self, "about_window", None))
        self.about_window.show()
        self.about_window.raise_()
        self.about_window.activateWindow()

    def _factory_settings(self) -> grammar_factory.Settings:
        # Called on the factory's thread: read-only access to the config. The keyring is
        # asked here (never unlocked): the writer and checker in use depend on the keys.
        ai = self.cfg.ai
        writer = roles.model(ai, "generator", roles.key_state)
        off = ""
        if not writer:
            off = "extra grammar exercises are off: no model writes them (Settings › AI)"
        elif roles.key_state(roles.provider_of(writer)) is False:
            off = (f"extra grammar exercises need an API key for "
                   f"{roles.label(roles.provider_of(writer))} (Settings › AI)")
            writer = ""
        checker, _why = roles.checker(ai, roles.key_state)    # none: not cross-checked
        return grammar_factory.Settings(
            generator=writer, queue_target=ai.queue_target, validator=checker,
            speech=self.speech_engine(roles.key_state),
            known_days=self.cfg.learning.known_vocab_stability_days, off_reason=off)

    def _speech_finished(self, ok: bool, text: str) -> None:
        if ok and self.factory:
            self.factory.poke()              # sentences can be spoken now
        if self.speech_setup.cancelled:
            return                           # the user's own Cancel: nothing to announce
        if self.welcome and self.welcome.pages.currentIndex() == 0:
            return                           # it says so itself
        if ok:
            message = "Hungarian speech is ready: lessons can now be heard."
        else:
            message = f"Speech wasn't installed. {text}\nYou can try again in Settings › Audio."
        self.notice(message, 10)             # the tray's, or the main window's

    def speech_engine(self, key=None) -> tts_cache.Engine | None:
        """The engine that reads sentences. Automatic depends on the NanoGPT key: `key`
        says whether there is one (by default ai_keys.peek, which never waits; the
        factory's thread may ask the keyring itself: roles.key_state)."""
        t = self.cfg.tts
        has_key = (key or ai_keys.peek)("nanogpt") if t.engine == "auto" else None
        return tts_cache.chosen(t, has_key)

    def paid_voices(self, engine: tts_cache.Engine | None) -> tts_cache.Engine | None:
        """NanoGPT's voices, as other speakers for sentences another engine reads."""
        return tts_cache.paid_voices(self.cfg.tts, engine, ai_keys.peek("nanogpt"))

    def _factory_changed(self, status: str) -> None:
        self.factory_status = status
        if self.welcome and not self.welcome.lesson.isEnabled() and self._state("deck_version"):
            self.welcome.deck_ready()
        if status == grammar_factory.RETIRING:
            QTimer.singleShot(0, self, self._retired_note)

    def handle_message(self, message: str) -> None:
        if message == "lesson-now":
            self.lesson_now()
        elif self.main_window is not None:
            self.show_main_window()            # started again: the window it lives in
        else:
            self.show_words()

    def quit(self) -> None:
        # Never wait for background work: kill the import outright, then go.
        if getattr(self, "quitting", False):
            return                             # the main window's close calls it too
        self.quitting = True
        lessons.question_open(self, None)
        if self.import_dialog and self.import_dialog.proc:
            self.import_dialog.proc.kill()
        if self.addon_import.proc:
            self.addon_import.proc.kill()
        self.audio.release()
        self.window.recorder.release()
        if self.alphabet_window is not None:
            self.alphabet_window.audio.release()
        if self.course_window is not None:
            self.course_window.audio.release()
            self.course_window.recorder.release()
        if self.conversation_window is not None:
            self.conversation_window.release()
        if self.verb_window is not None:
            self.verb_window.release()
        if self.welcome:
            self.welcome.close()
        if self.unsaved_state:
            self._save_state()                   # a last try (a second at most)
        if self.factory:
            self.factory.stop()
        self.speech_setup.cancel()
        self.desktop.quit()
        self.tray.hide()
        if self.settings_dialog is not None:
            self.settings_dialog.close_unasked()
        # exit(), not quit(): Qt's quit() first asks every window to close, and one
        # that asks a question back (Settings with changes) would cancel quitting.
        self.app.exit(0)


def _instance_dir() -> Path | None:
    """Where the single-instance socket and its lock go: $XDG_RUNTIME_DIR (the user's
    own, 0700), else the data folder or a short user-owned directory under /tmp."""
    if os.name == "nt":
        return paths.profile_root()  # created and locked before the GUI starts
    run_dir = os.environ.get("XDG_RUNTIME_DIR", "")
    candidates = [Path(run_dir)] if run_dir and os.path.isabs(run_dir) else []
    try:
        candidates.append(paths.ensure_dir(paths.data_dir()))
    except OSError as exc:
        log.warning("data folder: %s", exc)
    for folder in [*candidates, INSTANCE_FALLBACK]:
        if len(os.fsencode(folder / INSTANCE_NAME)) > MAX_SOCKET_PATH:
            continue
        try:
            if folder == INSTANCE_FALLBACK:
                folder.mkdir(mode=0o700, exist_ok=True)
            st = folder.lstat()
        except OSError:
            continue
        # Ours, and nobody else can add a file to it.
        if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o022:
            return folder
    return None


def _claim_instance(folder: Path) -> int | None:
    """The lock that makes this process the one DAHungarianTutor: an open descriptor, kept
    until the process ends; None if another process holds it (running, or starting
    this very moment)."""
    flags = os.O_RDWR | os.O_CREAT
    if os.name != "nt":
        flags |= os.O_CLOEXEC | os.O_NOFOLLOW
    fd = os.open(folder / f"{INSTANCE_NAME}.lock", flags, 0o600)
    try:
        locking.acquire(fd, exclusive=True)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError:
        os.close(fd)
        raise
    return fd


def _send_to_running(name: str, message: str, wait_ms: int) -> str:
    """'ok': the running DAHungarianTutor took the message; 'none': nothing listens there;
    'silent': something took it but didn't answer in wait_ms (hung)."""
    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(SOCKET_TIMEOUT_MS):
        return "none"
    sock.write(message.encode() + b"\n")
    sock.waitForBytesWritten(SOCKET_TIMEOUT_MS)
    deadline = time.monotonic() + wait_ms / 1000
    answer = b""
    while b"\n" not in answer:
        left = int((deadline - time.monotonic()) * 1000)
        if left <= 0 or not sock.waitForReadyRead(left):
            break
        answer += bytes(sock.readAll())
    # An older DAHungarianTutor closes without answering: it read the message all the same.
    closed = sock.state() == QLocalSocket.LocalSocketState.UnconnectedState
    sock.abort()
    return "ok" if answer.startswith(b"ok") or closed else "silent"


def _hand_over(name: str, message: str, limit: float = HANDOVER_LIMIT) -> int:
    """Another DAHungarianTutor holds the lock: give it the message. 0 when it took it, 1 when
    it doesn't answer (hung, or still not started after `limit` seconds)."""
    deadline = time.monotonic() + limit
    while True:
        left = int((deadline - time.monotonic()) * 1000)
        answer = _send_to_running(name, message, max(left, 1))
        if answer == "ok":
            return 0
        if answer == "silent" or time.monotonic() >= deadline:
            print("DAHungarianTutor is already running but isn't answering. If it stays like "
                  "that, close it from your system monitor and start it again.",
                  file=sys.stderr)
            return 1
        time.sleep(0.1)                          # it's starting: not listening yet


def _forget_module_sources() -> None:
    """PySide reads the source of every module imported after it (looking for its
    `__feature__` imports), and Python keeps what was read (linecache): some 8 MB held
    all day for a traceback that never comes. Dropped now, and after each later import;
    a traceback still reads the lines it needs when it is written."""
    import linecache
    linecache.clearcache()
    try:
        from shibokensupport import feature
        check = feature._mod_uses_pyside
    except (ImportError, AttributeError):
        return                                   # another PySide: nothing to wrap

    def forgetting(module):
        try:
            return check(module)
        finally:
            linecache.clearcache()

    feature._mod_uses_pyside = forgetting


def _signal_wakeup(parent: QObject) -> QSocketNotifier:
    """A signal's byte (signal.set_wakeup_fd) wakes Qt's event loop; reading it runs
    Python, and with it the signal's handler."""
    import socket
    ours, theirs = socket.socketpair()
    for end in (ours, theirs):
        end.setblocking(False)
    signal.set_wakeup_fd(theirs.fileno(), warn_on_full_buffer=False)

    def drain() -> None:
        try:
            while ours.recv(512):
                pass
        except OSError:
            pass

    notifier = QSocketNotifier(ours.fileno(), QSocketNotifier.Type.Read, parent)
    notifier.activated.connect(drain)
    notifier.ends = (ours, theirs)            # kept open as long as the notifier
    return notifier


def run(lesson_now: bool = False) -> int:
    # Read before the QApplication is made: Qt takes the size only then (gui/size.py).
    _forget_module_sources()
    cfg = config.load()
    size.prepare(cfg.ui.size)
    app = QApplication(sys.argv)
    if size.current() != size.DEFAULT:
        app.fit_to_screen = size.install(app)    # a large size on a small screen
    # Before any widget and the stylesheet: labels are plain text unless made rich on
    # purpose, and tooltips show what they're given (gui/plain_text.py).
    plain_text.install(app)
    # On Wayland at a size other than 100%, Qt puts tooltips and drop-down lists in the
    # wrong place (gui/popups.py).
    app.popup_placement = popups.install(app)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    # The Wayland app id: the KWin helper, the portal and notifications match on it.
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    # From here on, windows that stop answering (a profile on a share that did) ask the
    # learner whether to wait or quit.
    guard = stall_guard.StallGuard(app)
    guard.start()

    message = "lesson-now" if lesson_now else "show"
    folder = _instance_dir()
    if folder is None:
        log.error("No secure folder is available for DAHungarianTutor's single-instance socket.")
        return 1
    try:
        lock = _claim_instance(folder)
    except OSError as exc:
        log.error("Cannot lock DAHungarianTutor's single-instance socket: %s", exc)
        return 1
    name = str(folder / INSTANCE_NAME)
    if os.name == "nt":
        # Qt uses a named pipe on Windows. Its name must not contain a path.
        name = INSTANCE_NAME + "-" + hashlib.sha256(os.fsencode(name.lower())).hexdigest()
    if lock is None:
        return _hand_over(name, message)
    # A socket left by a crash: nobody else can be listening, as we hold the lock.
    QLocalServer.removeServer(name)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(name):
        log.warning("single-instance socket: %s", server.errorString())

    theme.apply(app, cfg.ui.theme)
    app.setWindowIcon(tray_icon.icon())
    try:
        # Opened (and brought up to date) first on a thread of its own, for a time at
        # most: then here, at once (gui/stall_guard.py).
        stall_guard.within(stall_guard.PROFILE_LIMIT_S, lambda: db.connect().close())
        conn = db.connect()
    except stall_guard.NotAnswering:
        stall_guard.cant_start()
        return 1
    except db.NewerDatabase as exc:
        # Said once, plainly, instead of an app with nothing to study.
        QMessageBox.critical(None, APP_NAME, str(exc))
        return 1
    controller = Controller(app, cfg, conn)

    def incoming() -> None:
        sock = server.nextPendingConnection()
        if sock is None:
            return

        def read() -> None:
            message = bytes(sock.readAll()).decode(errors="replace").strip()
            sock.write(b"ok\n")                  # alive: the sender can exit
            sock.disconnectFromServer()          # once the answer is written
            if message:
                controller.handle_message(message)

        sock.readyRead.connect(read)
        sock.disconnected.connect(sock.deleteLater)

    server.newConnection.connect(incoming)

    # Logging out sends SIGTERM: quit properly (the KWin helper unloaded, any import
    # killed). Python only sees a signal when it runs: the signal's byte on a socket wakes
    # Qt's loop, which runs Python (no timer waking an idle app to look).
    def on_signal(*_args) -> None:
        QTimer.singleShot(0, controller.quit)

    if os.name == "nt":
        app.commitDataRequest.connect(lambda _session: controller.quit())
    else:
        app.signal_wakeup = _signal_wakeup(app)    # kept: its sockets close with it
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        log.warning("no system tray found; the menu is in a window of its own")
        controller.show_main_window()
    # A first start needs no import: DAHungarianTutor's own cards go in at once (the factory's
    # first step). Your decks and courses are for later, from Import….
    if lesson_now:
        QTimer.singleShot(0, controller.lesson_now)
    code = app.exec()
    # Quitting always ends the app, so nothing from here on waits without a limit. The
    # WAL is written back into the database (so the file alone is complete, to copy) for
    # 2 seconds at most, on a thread a share that stopped answering can't hold: past
    # that, all that was committed is still in the WAL, and the next start goes on from
    # it. The connections aren't closed, nor Qt's objects torn down: a killed import
    # worker's QProcess waits up to 30 s for it in its destructor.
    db.merge_before_exit()
    server.close()
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:  # pythonw has no console
            stream.flush()
    if filename := getattr(controller, "restore_file", ""):
        profile_transfer.restart("restore-profile", "--window", "--", filename)
    if getattr(controller, "restart_after", False):
        profile_transfer.restart()               # a new size (offer_restart)
    os._exit(code)

