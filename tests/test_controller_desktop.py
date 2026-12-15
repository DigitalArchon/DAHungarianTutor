# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The controller and the desktop: a busy database, the schedule across restarts and
clock changes, and what waits for what."""
from __future__ import annotations

import sqlite3
import time
from datetime import timedelta

import pytest

from conftest import close_controller, easy, magyarok
from dateacher import config, db, debt, paths
from dateacher.anki import importer
from dateacher.desktop import probe
from dateacher.gui import app as app_module
from dateacher.gui.app import Controller
from dateacher.gui.desktop import Desktop


class NoMedia:
    def media_bytes(self, name):
        return None


class FakeDesktop(Desktop):
    """No D-Bus, no X11: checks answer with a set Activity."""

    def __init__(self):
        super().__init__(start_service=False)
        self.activity = probe.Activity()
        self.checks = 0

    def check(self):
        self.checks += 1
        self.checked.emit(self.activity)
        return True


def _controller(qapp, desktop=None, lock_wait=1.0):
    conn = db.connect(timeout=lock_wait)
    cfg = config.Config()
    cfg.learning.phrase_of_the_day = False
    cfg.schedule.active_hours = "00:00-00:00"
    return Controller(qapp, cfg, conn, desktop=desktop or FakeDesktop(), start_factory=False)


def test_verb_upgrade_note_is_shown_once(ctl):
    c, _ = ctl
    db.set_state(c.conn, db.VERB_NOTE, "Updated the examples on saved verb cards.")
    c._verb_note()
    assert "Updated" in c.last_notice and "backups" in c.last_notice
    c.last_notice = ""
    c._verb_note()
    assert not c.last_notice


def _close(c):
    close_controller(c)


@pytest.fixture
def ctl(qapp):
    conn = db.connect()
    importer.import_notes(conn, [magyarok(1, "kutya", "~k", "dog"), easy(3, "Mert", "Because")],
                          NoMedia(), paths.media_dir())
    conn.close()
    c = _controller(qapp)
    yield c, c.desktop
    _close(c)


@pytest.fixture
def locked_db():
    """Another process's import holds the write lock while the test runs."""
    db.connect().close()                             # the profile exists
    other = sqlite3.connect(paths.database_file(), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    yield other
    if other.in_transaction:
        other.execute("ROLLBACK")
    other.close()


# The controller's wait for a lock someone else holds: what follows it is the same
# whatever its length, so these tests don't sit through the second it has in use.
QUICK_MS = 50


def _impatient(c):
    c.conn.execute(f"PRAGMA busy_timeout = {QUICK_MS}")


def _due(c):
    c.next_at = c.next_at - timedelta(days=1)
    c._tick()


# -- a database busy with an import ------------------------------------------

def test_the_app_starts_while_an_import_holds_the_database(qapp, locked_db):
    c = _controller(qapp, lock_wait=QUICK_MS / 1000)
    assert not c.syllabus_problem
    assert c.conn.execute("SELECT count(*) FROM grammar_points").fetchone()[0] == 0
    locked_db.execute("ROLLBACK")
    c._sync_syllabus()                               # what the retry timer does
    assert c.conn.execute("SELECT count(*) FROM grammar_points").fetchone()[0] > 0
    _close(c)


def test_pause_and_resume_work_while_an_import_holds_the_database(ctl, locked_db):
    c, _fake = ctl
    _impatient(c)
    c.pause(1)
    assert c._active_pause() is not None             # in effect at once
    assert c.state_retry.isActive()                  # saved once the import is done
    locked_db.execute("ROLLBACK")
    c._save_state()
    assert db.get_state(c.conn, "paused_until") == c.paused.isoformat()
    c.resume()
    assert c._active_pause() is None and db.get_state(c.conn, "paused_until") == ""


def test_newest_state_wins_when_saved_later(ctl, locked_db):
    c, _fake = ctl
    _impatient(c)
    c.pause(1)
    c.resume()                                       # both while the import runs
    locked_db.execute("ROLLBACK")
    c._save_state()
    assert db.get_state(c.conn, "paused_until") == ""


@pytest.mark.parametrize("mode", ["silence", "dnd"])
def test_held_back_lessons_while_an_import_holds_the_database(ctl, locked_db, mode):
    c, fake = ctl
    _impatient(c)
    if mode == "silence":
        c.silence(1)
    else:
        fake.activity = probe.Activity(dnd=True)
    _due(c)
    _due(c)
    assert not c.window.isVisible() and debt.count(c.conn) == 0
    assert c.tray_look[0] == 2
    locked_db.execute("ROLLBACK")
    c._save_state()
    assert debt.count(c.conn) == 2
    c.lesson_now()
    assert c.window.isVisible() and debt.count(c.conn) == 1


def test_snooze_and_catch_up_during_an_import_survive_restart(ctl, locked_db, qapp):
    c, _ = ctl
    _impatient(c)
    c.cfg.learning.grammar_ratio = 0
    c.silence("indefinitely")
    _due(c)
    _due(c)
    c.lesson_now()
    item = c.lesson.item_id
    c._snooze()
    assert c.tray_look[0] == 2
    locked_db.execute("ROLLBACK")
    c._save_state()
    again = _controller(qapp)
    try:
        assert again.tray_look[:3] == (2, False, True)
        assert [e["item"] for e in debt.load(again.conn)] == [None, item]
    finally:
        _close(again)


def test_the_first_start_answer_is_kept_while_an_import_runs(ctl, locked_db):
    c, _fake = ctl
    _impatient(c)
    c.show_welcome()
    c.welcome.done_button.click()
    locked_db.execute("ROLLBACK")
    c._save_state()
    assert db.get_state(c.conn, app_module.WELCOME) == "1"


# -- the schedule across restarts ---------------------------------------------------

def test_the_next_lesson_time_survives_a_restart(ctl, qapp):
    c, _fake = ctl
    when = app_module.now_local() + timedelta(minutes=20)
    c.next_at = when
    again = _controller(qapp)
    assert again.next_at == when
    c.next_at = app_module.now_local() - timedelta(minutes=5)    # passed while it was off
    later = _controller(qapp)
    assert later.next_at > app_module.now_local()
    _close(again)
    _close(later)


def test_a_malformed_pause_is_not_a_pause(ctl, qapp):
    c, _fake = ctl
    db.set_state(c.conn, "paused_until", "tomorrow-ish")
    again = _controller(qapp)
    assert again._active_pause() is None
    again._tick()                                    # no error at each tick
    _close(again)


# -- what waits for what, and when --------------------------------------

def test_a_lesson_waiting_for_fullscreen_to_end_waits_for_tomorrow_at_night(ctl):
    c, fake = ctl
    fake.activity = probe.Activity(fullscreen=True)
    _due(c)
    assert "waiting until fullscreen ends" in c.tray.toolTip()
    now = app_module.now_local()
    c.cfg.schedule.active_hours = (f"{(now + timedelta(hours=2)):%H:%M}-"
                                   f"{(now + timedelta(hours=3)):%H:%M}")
    fake.activity = probe.Activity()
    c._tick()                                       # fullscreen over, but so is the day
    assert not c.window.isVisible() and c.next_at > now
    assert "waiting" not in c.tray.toolTip()


def test_a_clock_set_back_does_not_delay_the_lesson(ctl):
    c, _fake = ctl
    fast = app_module.now_local() + timedelta(hours=1)     # the clock was an hour fast
    c.last_tick_at = fast
    c.next_at = fast + timedelta(minutes=10)               # drawn from the fast clock
    c._tick()                                              # now it's right
    left = c.next_at - app_module.now_local()
    assert timedelta(minutes=9) < left <= timedelta(minutes=10)
    assert not c.window.isVisible()


def test_fullscreen_recheck_survives_clock_rollback(ctl, monkeypatch):
    c, fake = ctl
    now = app_module.now_local()
    monkeypatch.setattr(app_module, "now_local", lambda: now)
    fake.activity = probe.Activity(fullscreen=True)
    _due(c)
    now -= timedelta(hours=1)
    fake.activity = probe.Activity(fullscreen=False)
    c._tick()
    assert c.recheck_at == now + app_module.WAIT_RECHECK
    now += app_module.WAIT_RECHECK
    c._tick()
    assert c.window.isVisible()


@pytest.mark.parametrize(("show", "window"), [
    ("show_conversation", "conversation_window"), ("show_grammar", "grammar_window"),
    ("show_courses", "course_window"), ("show_alphabet", "alphabet_window"),
])
def test_open_study_tool_holds_back_even_a_late_desktop_check(ctl, show, window):
    c, fake = ctl
    getattr(c, show)()
    study = getattr(c, window)
    study.showMinimized()                           # focus has moved elsewhere
    fake.activity = probe.Activity(fullscreen=True)
    _due(c)
    c.purpose = "due"                               # a check started before the lesson
    fake.checked.emit(fake.activity)
    assert c._occupied() and not c.window.isVisible()
    assert "while you study" in c.tray.toolTip()
    study.close()
    c._tick()                                       # checked now: it waits for fullscreen
    assert not c._occupied() and "waiting until fullscreen ends" in c.tray.toolTip()


@pytest.mark.parametrize(("show", "window"), [
    ("show_conversation", "conversation_window"), ("show_grammar", "grammar_window"),
    ("show_courses", "course_window"), ("show_alphabet", "alphabet_window"),
])
def test_a_study_window_left_alone_lets_lessons_come_again(ctl, show, window):
    c, fake = ctl
    getattr(c, show)()
    study = getattr(c, window)
    study.showMinimized()
    c._tick()
    assert c._occupied() and "while you study" in c.tray.toolTip()
    # Last looked at longer ago than the window's limit: forgotten, not studied.
    c.study_seen[study] = time.monotonic() - c.study_idle_seconds - 1
    fake.activity = probe.Activity(fullscreen=True)
    _due(c)
    assert not c._occupied() and "waiting until fullscreen ends" in c.tray.toolTip()
    study.close()


def test_indefinite_pause_survives_restart_until_resumed(ctl, qapp):
    c, _fake = ctl
    pause = next(a.menu() for a in c.tray.contextMenu().actions() if a.text() == "&Pause")
    next(a for a in pause.actions() if a.text() == "&Indefinitely").trigger()
    again = _controller(qapp)
    try:
        assert "Paused indefinitely" in again.tray.toolTip() and again.resume_action.isEnabled()
        _due(again)
        assert not again.window.isVisible()
        again.lesson_now()
        assert again.window.isVisible()
        again._finished()
        assert again._active_pause() == "indefinitely"
        again.resume_action.trigger()
        assert db.get_state(again.conn, "paused_until") == ""
        _due(again)
        assert again.window.isVisible()
    finally:
        _close(again)


# -- silence: lessons fall due but wait in the tray ------------------------------------

def _menu_item(c, menu: str, item: str):
    sub = next(a.menu() for a in c.tray.contextMenu().actions() if a.text() == menu)
    return next(a for a in sub.actions() if a.text() == item)


def test_silenced_lessons_wait_in_the_tray_to_catch_up_on(ctl):
    c, fake = ctl
    _menu_item(c, "Sile&nce", "For &3 hours").trigger()
    assert "Silenced until" in c.tray.toolTip() and "lessons wait in the tray" in c.tray.toolTip()
    assert c.unsilence_action.isEnabled() and not c.resume_action.isEnabled()
    for owed in (1, 2, 3):
        _due(c)                              # nothing would hold it back but the silence
        assert not c.window.isVisible() and debt.count(c.conn) == owed
        assert c.next_at > c.next_at.now().astimezone()   # the next one is drawn as usual
    assert fake.checks == 0                  # nothing to show: the desktop isn't asked
    assert c.tray_look[:3] == (3, False, True)    # a badge of 3, not faded, the bell
    c.lesson_now()                           # the learner catches up whenever they like
    assert c.window.isVisible() and debt.count(c.conn) == 2
    c._finished()
    c.unsilence_action.trigger()
    assert db.get_state(c.conn, "silenced_until") == "" and not c.tray_look[2]
    _due(c)
    assert c.window.isVisible() and fake.checks == 1


def test_a_lesson_found_due_just_before_silencing_is_held_back(ctl):
    c, fake = ctl
    c.next_at = c.next_at - timedelta(days=1)
    c.silence(1)
    c.purpose = "due"                        # the check that was running when it began
    c._checked(probe.Activity())
    assert not c.window.isVisible() and debt.count(c.conn) == 1


def test_catching_up_only_counts_a_lesson_that_can_be_shown(ctl):
    c, _ = ctl
    c.silence(1)
    _due(c)
    c.cfg.learning.grammar_ratio = 0
    c.cfg.learning.new_words_per_day = 0
    c.lesson_now()
    assert not c.window.isVisible() and debt.count(c.conn) == 1
    c.cfg.learning.new_words_per_day = 1
    c.lesson_now()
    assert c.window.isVisible() and debt.count(c.conn) == 0


def test_a_silence_that_has_ended_lets_lessons_come(ctl):
    c, _fake = ctl
    c.silence(1)
    c.silenced = c.silenced - timedelta(hours=2)          # an hour after it ended
    assert c._active_silence() is None
    _due(c)
    assert c.window.isVisible() and debt.count(c.conn) == 0


@pytest.mark.parametrize("mode", ["silence", "pause"])
def test_tray_updates_when_the_timer_ends_between_lessons(ctl, monkeypatch, mode):
    c, fake = ctl
    now = app_module.now_local()
    monkeypatch.setattr(app_module, "now_local", lambda: now)
    c.next_at = now + timedelta(minutes=70)
    getattr(c, mode)(1)
    assert any(c.tray_look[1:3])
    now += timedelta(hours=1)
    c._tick()
    assert c.tray_look[1:3] == (False, False)
    assert "Next lesson around" in c.tray.toolTip()
    assert not c.unsilence_action.isEnabled() and not c.resume_action.isEnabled()
    assert fake.checks == 0 and c.next_at == now + timedelta(minutes=10)


def test_silence_survives_a_restart_and_pause_replaces_it(ctl, qapp):
    c, _fake = ctl
    _menu_item(c, "Sile&nce", "&Indefinitely").trigger()
    again = _controller(qapp)
    try:
        assert again._active_silence() == "indefinitely"
        assert "Silenced: lessons wait in the tray" in again.tray.toolTip()
        _due(again)
        assert not again.window.isVisible() and debt.count(again.conn) == 1
        again.pause(1)                       # one or the other, never both
        assert again._active_silence() is None and again._active_pause() is not None
        assert db.get_state(again.conn, "silenced_until") == ""
        again.silence(None)                  # until tomorrow
        assert again._active_pause() is None and again._active_silence() is not None
        assert db.get_state(again.conn, "paused_until") == ""
        assert db.get_state(again.conn, "silenced_until") == again.silenced.isoformat()
    finally:
        _close(again)


def test_a_malformed_silence_is_not_a_silence(ctl, qapp):
    c, _fake = ctl
    db.set_state(c.conn, "silenced_until", "after lunch")
    again = _controller(qapp)
    try:
        assert again._active_silence() is None
    finally:
        _close(again)


# -- the shortcut in the menu -------------------------------------------------------

def test_the_menu_shows_the_shortcut_only_once_the_desktop_took_it(ctl):
    c, fake = ctl
    fake.hotkey_info.emit("asking the desktop…")
    assert c.lesson_action.text() == "&Lesson now"
    fake.hotkey_info.emit("bound: Ctrl+Alt+H")
    assert c.lesson_action.text() == "&Lesson now (Ctrl+Alt+H)"
    fake.hotkey_info.emit("bound: Ctrl+Alt+H (in Cinnamon's keyboard shortcuts)")
    assert c.lesson_action.text() == "&Lesson now (Ctrl+Alt+H)"
    fake.hotkey_info.emit("couldn't set it: gsettings didn't answer")
    assert c.lesson_action.text() == "&Lesson now"


def test_the_default_shortcut_and_a_chosen_one(tmp_path):
    assert config.Config().ui.hotkey == "Ctrl+Alt+H"
    path = tmp_path / "config.toml"
    path.write_text('[ui]\nhotkey = "Meta+H"\n')
    assert config.load(path).ui.hotkey == "Meta+H"   # the user's own choice stays
    path.write_text('[ui]\nposition = "top-left"\n')
    assert config.load(path).ui.hotkey == "Ctrl+Alt+H"


# -- first start ------------------------------------------------------------------

def test_nothing_downloads_on_a_stray_enter(ctl, monkeypatch, qtbot):
    from PySide6.QtCore import Qt
    c, _ = ctl
    started = []
    monkeypatch.setattr(c.speech_setup, "start", started.append)
    c.show_welcome()
    w = c.welcome
    qtbot.keyClick(w, Qt.Key.Key_Return)
    assert not started
    w.close()
    assert db.get_state(c.conn, app_module.WELCOME) == "1"
    c.show_welcome()
    assert c.welcome is None


def test_download_from_welcome_shows_progress_and_the_end(ctl, monkeypatch):
    c, _ = ctl
    started, said = [], []

    def start(voices):
        started.append(voices)
        c.speech_setup.running = True
        c.speech_setup.cancelled = False
        c.speech_setup.progress.emit("Downloading Imre")
        c.speech_setup.percent.emit(45)

    monkeypatch.setattr(c.speech_setup, "start", start)
    monkeypatch.setattr(c.tray, "showMessage", lambda *a: said.append(a[1]))
    c.show_welcome()
    w = c.welcome
    w.voice.click()
    assert started == [["hu_HU-imre-medium"]] and w.progress.isVisible()
    assert w.progress.bar.value() == 45 and w.progress.cancel_button.isVisible()
    w.progress.cancel_button.click()
    assert w.voice.isVisible() and not c.speech_setup.running and not said
    w.voice.click()
    w.close()
    assert c.speech_setup.running
    c.speech_setup.running = False
    c.speech_setup.finished.emit(False, "Not installed: download of x failed")
    assert said and "wasn't installed" in said[0]


def test_fresh_profile_opens_one_welcome_and_can_start_a_lesson(qapp, qtbot, monkeypatch):
    monkeypatch.setattr(app_module.grammar_factory.Factory, "start", lambda self: None)
    monkeypatch.setattr(app_module.ai_keys, "peek", lambda _: False)
    c = Controller(qapp, config.Config(), db.connect(), desktop=FakeDesktop())
    try:
        qtbot.waitUntil(lambda: c.welcome is not None)
        w = c.welcome
        assert w.isVisible() and c._occupied() and not w.lesson.isEnabled()
        assert w.voice.isVisible() and w.key.isVisible() and w.addons.isVisible()
        assert not c.speech_setup.running and not c.addon_import.running
        assert not c.settings_dialog
        c.show_welcome()
        assert c.welcome is w
        db.set_state(c.conn, "deck_version", "test")
        c._factory_changed("putting new words in order")
        calls = []
        monkeypatch.setattr(c, "lesson_now", lambda: calls.append(1))
        w.lesson.click()
        assert calls == [1] and c.welcome is None and not c._occupied()
        assert db.get_state(c.conn, app_module.WELCOME) == "1"
    finally:
        if c.welcome:
            c.welcome.close()
        _close(c)


@pytest.mark.parametrize("old", ["speech_offered", "addons_offered", "ai_offered",
                                 "deck_version", app_module.WELCOME])
def test_returning_learners_skip_welcome(ctl, old):
    c, _ = ctl
    db.set_state(c.conn, old, "1")
    assert not c._needs_welcome()


def test_first_key_save_is_masked_off_thread_and_retries_safely(ctl, qtbot, monkeypatch):
    import threading

    from PySide6.QtWidgets import QLineEdit

    from dateacher.ai import keys

    calls = []
    release = threading.Event()

    def store(provider, value):
        calls.append((provider, value, threading.current_thread() is threading.main_thread()))
        if len(calls) == 1:
            raise keys.KeyringUnavailable(value)
        assert release.wait(5)

    c, _ = ctl
    monkeypatch.setattr(keys, "peek", lambda _: False)
    monkeypatch.setattr(keys, "set", store)
    c.factory = app_module.grammar_factory.Factory(c._factory_settings)
    c.show_welcome()
    w = c.welcome
    assert w.provider.currentData() == "nanogpt"
    assert w.key.echoMode() == QLineEdit.EchoMode.Password
    w.provider.setCurrentIndex(w.provider.findData("openrouter"))
    w.key.setText("  fake test value  ")
    w.done_button.click()
    assert c.welcome is w and not calls
    w.save.click()
    qtbot.waitUntil(lambda: w.save.isEnabled())
    assert "try again" in w.key_status.text() and "fake" not in w.key_status.text()
    w.save.click()
    assert not w.save.isEnabled() and not w.provider.isEnabled()
    release.set()
    qtbot.waitUntil(lambda: not w.saving)
    assert calls == [("openrouter", "fake test value", False)] * 2
    assert not w.key.text() and "saved" in w.key_status.text() and c.factory.wake.is_set()
    assert not paths.config_file().exists()
    w.close()


def test_existing_key_and_voice_are_left_in_place(ctl, monkeypatch, qtbot):
    from dateacher.tts import piper
    c, _ = ctl
    monkeypatch.setattr(app_module.ai_keys, "peek", lambda name: name == "nanogpt")
    monkeypatch.setattr(piper, "ready", lambda: True)
    c.show_welcome()
    w = c.welcome
    assert not w.key.isEnabled() and not w.save.isEnabled()
    qtbot.waitUntil(lambda: not w.voice.isEnabled())
    assert not c.speech_setup.running
    w.close()


def test_addons_share_the_importer_and_settings_remain_available(ctl, monkeypatch, tmp_path):
    c, _ = ctl
    started = []
    monkeypatch.setattr(c.addon_import, "start", started.append)
    c.show_welcome()
    w = c.welcome
    w.addons.click()
    assert w.panel.isVisible() and w.back.isVisible() and not c.settings_dialog
    w.panel.folder.setText(str(tmp_path))
    w.panel.start.click()
    assert started == [str(tmp_path)]
    w.back.click()
    assert w.key.isVisible() and not w.panel.isVisible()
    c.addon_import.finished.emit("Imported one add-on.", "correct")
    assert w.import_status.text() == "Imported one add-on."
    w.close()
    c.show_settings(tab="Add-ons")
    d = c.settings_dialog
    assert d.addons_panel.runner is c.addon_import and d.speech is c.speech_setup
    assert d.addons_panel.isVisible()
    d.close_unasked()
