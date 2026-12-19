# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The real windows, driven offscreen (QT_QPA_PLATFORM=offscreen in CI)."""
from __future__ import annotations

import json
import time
from datetime import timedelta

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent

from conftest import close_controller, core100, easy, lessons_done, magyarok
from dateacher import config, db, debt, lessons, selector, srs
from dateacher.anki import importer
from dateacher.desktop import probe
from dateacher.gui import icons, lesson_window, theme
from dateacher.gui.app import Controller
from dateacher.gui.desktop import Desktop
from dateacher.gui.import_dialog import ImportDialog
from dateacher.gui.settings_dialog import SettingsDialog


class NoMedia:
    # No audio: fake MP3 bytes made FFmpeg fail on a thread of its own while a test
    # tore the player down, now and then crashing the test process.
    def media_bytes(self, name):
        return None


@pytest.fixture
def ctl(qapp, tmp_path):
    qapp.setStyleSheet(theme.stylesheet())
    conn = db.connect()
    importer.import_notes(conn, [magyarok(1, "kutya", "~k, ~t, ~ja", "dog",
                                          "A kutya ugat.<br>The dog barks."),
                                 core100(2, "kutya", "dog"), easy(3, "Mert", "Because")],
                          NoMedia(), tmp_path / "data" / "dateacher" / "media")
    cfg = config.Config()
    cfg.learning.phrase_of_the_day = False      # tests choose their own first lesson
    c = Controller(qapp, cfg, conn, desktop=Desktop(start_service=False),
                   start_factory=False)
    yield c
    close_controller(c)


def test_stylesheet_fills_every_colour():
    assert "@" not in theme.stylesheet()


def test_new_word_lesson_then_recall(ctl, qtbot):
    w = ctl.window
    assert ctl.show_lesson()
    qtbot.waitExposed(w)
    assert ctl.lesson.mode == "new" and w.prompt.accessibleName() == "kutya"
    assert "<u>ty</u>" in w.prompt.text()                  # a sound met for the first time
    assert "dog" in w.instruction.text() and "Sound: ty" in w.instruction.text()
    qtbot.keyClicks(w.answer, "kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.answered and w.result.property("grade") == "introduced"
    qtbot.keyClick(w, Qt.Key.Key_Return)          # Got it
    assert not w.isVisible()
    assert ctl.show_lesson()                       # the other direction, due straight away
    assert ctl.lesson.mode == "en_hu" and w.prompt.text() == "dog"
    assert not w.play_button.isVisible()           # would give the answer away
    qtbot.keyClick(w.answer, Qt.Key.Key_Tab)       # hint
    assert "k…" in w.instruction.text()
    w.answer.insert("kutyá")                       # QTest can't type non-ASCII offscreen
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.result.property("grade") == "accent"


def test_a_new_word_copied_with_an_accent_slip_says_so(ctl, qtbot):
    w = ctl.window
    assert ctl.show_lesson() and ctl.lesson.mode == "new"
    w.answer.insert("kutyá")                       # QTest can't type non-ASCII offscreen
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.result.property("grade") == "accent" and "Got it" not in w.result.text()


def test_escape_snoozes_and_lesson_now_brings_it_back(ctl, qtbot):
    ctl.show_lesson()
    item = ctl.lesson.item_id
    qtbot.keyClick(ctl.window.answer, Qt.Key.Key_Escape)
    assert not ctl.window.isVisible() and debt.count(ctl.conn) == 1
    ctl.lesson_now()
    assert ctl.lesson.item_id == item and debt.count(ctl.conn) == 0


def test_snoozed_grammar_checks_the_words_and_known_mark_again(ctl):
    from dateacher.grammar import course, syllabus

    points = syllabus.load()
    syllabus.sync(ctl.conn, points)
    syllabus.sync_examples(ctl.conn, points)
    item, exercise = course.practice(ctl.conn, course.load()[0])[0]
    ctl._owe(lessons.build(ctl.conn, item, exercise_id=exercise))
    ctl.conn.execute("UPDATE exercises SET payload=json_set(payload, '$.waits_for', "
                     "json_array('ház')) WHERE id=?", (exercise,))
    other = ctl._next_lesson()
    assert other.item_id == item and other.exercise_id != exercise
    ctl._owe(other)
    course.set_known(ctl.conn, "vowel_harmony", True)
    assert ctl._next_lesson().mode == "new"


def test_undo_complete_cancels_an_unanswered_snoozed_review(ctl):
    from dateacher.grammar import course

    _ready_for_grammar(ctl, words=0)
    first = course.load()[0]
    item, = course.mark_complete(ctl.conn, first, db.now())
    assert ctl.show_lesson() and ctl.lesson.item_id == item
    ctl._snooze()
    assert debt.count(ctl.conn) == 1
    course.unmark_complete(ctl.conn, first)
    assert ctl._next_lesson() is None
    assert debt.count(ctl.conn) == 0


def test_an_open_question_keeps_the_dictionary_until_it_is_answered(ctl):
    """The dictionary a wrong answer is explained from stays loaded while a question it
    may explain is open, however long that is, and is let go once it's answered or
    closed. A card answered in English has no ending to explain."""
    from dateacher.grammar import feedback
    items = dict(ctl.conn.execute(
        "SELECT direction, id FROM items WHERE kind='vocab' AND ref_id=(SELECT id FROM "
        "vocab WHERE key='kutya')"))

    def held():
        return id(ctl) in feedback._server._holders

    ctl._present(lessons.build(ctl.conn, items["en_hu"]))
    assert ctl.lesson.mode == "en_hu" and held()
    ctl.window.answer.setText("kutya")
    ctl.window._enter()
    assert ctl.window.answered and not held()
    ctl._present(lessons.build(ctl.conn, items["en_hu"]))
    assert held()
    ctl._close_lesson()
    assert not held()
    ctl._present(lessons.build(ctl.conn, items["hu_en"]))
    assert ctl.lesson.english_answer and not held()


def test_a_grammar_card_missed_shows_its_endings_when_it_comes_back(ctl, qtbot):
    """First the point's pages from the grammar course; missed, the same sentence comes
    back with the line of endings for its form, before the answer."""
    from dateacher.grammar import course, syllabus

    points = syllabus.load()
    syllabus.sync(ctl.conn, points)
    syllabus.sync_examples(ctl.conn, points)
    item = course.item_for(ctl.conn, "present_indefinite")
    exercise = selector.ready_exercise(ctl.conn, item)
    ctl._present(lessons.build(ctl.conn, item, exercise_id=exercise))
    w = ctl.window
    qtbot.waitExposed(w)
    assert w.rule_area.isVisible() and w.rule.text().startswith("The ending says who")
    want = ctl.lesson.answer_first
    # Missed (the AI grader isn't asked here: a wrong answer recorded as such).
    assert lessons.record(ctl.conn, ctl.lesson, "rossz", srs.make_scheduler(fuzz=False),
                          result="wrong").result == "wrong"
    w.hide()
    ctl._present(lessons.build(ctl.conn, item, exercise_id=exercise))
    assert ctl.lesson.answer_first == want and not w.answered
    assert w.rule_area.isVisible() and w.rule.text() == ctl.lesson.reminder
    assert "The ending says who" not in w.rule.text() and "(én)" in w.rule.text()


def test_a_snoozed_phrase_of_the_day_comes_back_as_the_phrase(ctl, qtbot):
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='mert'").fetchone()[0]
    ctl._owe(lessons.build_phrase(ctl.conn, vid))      # it was snoozed
    assert debt.count(ctl.conn) == 1
    ctl.lesson_now()
    assert ctl.lesson.mode == "phrase" and ctl.lesson.vocab_id == vid


def test_a_snoozed_phrase_marked_known_since_does_not_come_back(ctl, qtbot):
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='mert'").fetchone()[0]
    ctl._owe(lessons.build_phrase(ctl.conn, vid))
    lessons.set_known(ctl.conn, vid, True)
    ctl.lesson_now()
    assert ctl.lesson is None or ctl.lesson.vocab_id != vid


def test_a_known_word_opens_saying_so(ctl, qtbot):
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='mert'").fetchone()[0]
    lessons.set_known(ctl.conn, vid, True)
    ctl._present(lessons.build_phrase(ctl.conn, vid))
    w = ctl.window
    assert w.known_button.text() == "Undo Known" and "[K] undo Known" in w.keys.text()
    qtbot.keyClick(w, Qt.Key.Key_K)                          # K: not Known after all
    assert ctl.conn.execute("SELECT known FROM vocab WHERE id=?", (vid,)).fetchone()[0] == 0
    assert w.known_button.text() == "Mark Known"


def test_a_useful_phrase_shows_its_usage_note(ctl):
    ctl.conn.execute("UPDATE vocab SET note='Use this with friends.' WHERE key='mert'")
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='mert'").fetchone()[0]
    ctl._present(lessons.build_phrase(ctl.conn, vid))
    assert ctl.window.explain.isVisible()
    assert ctl.window.explain.text() == "Use this with friends."


def test_learn_a_useful_phrase_gives_another_and_never_a_known_one(ctl, qtbot):
    from conftest import fsi
    from dateacher import paths
    from dateacher.anki import importer as imp
    imp.import_notes(ctl.conn, [fsi(90, "Jó étvágyat!", "Enjoy your meal!"),
                                fsi(91, "Jó éjszakát!", "Good night!"),
                                fsi(92, "Jó reggelt!", "Good morning!")], NoMedia(),
                     paths.media_dir())
    w = ctl.window
    seen = []
    for _ in range(3):
        ctl.show_phrase()
        assert ctl.lesson.mode == "phrase" and w.isVisible()
        assert w.tag.text() == "useful phrase"
        assert w.known_button.text() == "Mark Known"
        seen.append(ctl.lesson.vocab_id)
        if len(seen) == 1:
            qtbot.keyClick(w, Qt.Key.Key_K)                  # the first: Known
            assert w.known_button.text() == "Undo Known"
        qtbot.keyClick(w, Qt.Key.Key_Return)
        assert not w.isVisible()
    assert seen[1] != seen[2]                                # another each time
    assert seen[0] not in seen[1:]                           # Known: not offered again


def test_known_key_marks_the_word(ctl, qtbot):
    ctl.show_lesson()
    vocab = ctl.lesson.vocab_id
    qtbot.keyClicks(ctl.window.answer, "x")
    qtbot.keyClick(ctl.window.answer, Qt.Key.Key_Return)
    qtbot.keyClick(ctl.window, Qt.Key.Key_K)
    assert ctl.conn.execute("SELECT known FROM vocab WHERE id=?", (vocab,)).fetchone()[0] == 1


def test_flag_records_once(ctl, qtbot):
    ctl.show_lesson()
    qtbot.keyClicks(ctl.window.answer, "x")
    qtbot.keyClick(ctl.window.answer, Qt.Key.Key_Return)
    qtbot.keyClick(ctl.window, Qt.Key.Key_F)
    qtbot.keyClick(ctl.window, Qt.Key.Key_F)
    assert ctl.conn.execute("SELECT count(*) FROM flags").fetchone()[0] == 1


def test_pause_and_resume(ctl):
    ctl.pause(1)
    assert ctl._active_pause() is not None
    ctl.resume()
    assert ctl._active_pause() is None


def test_word_list_search_filter_and_known(ctl, qtbot):
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)
    assert wl.model.rowCount() == 2                     # kutya once, with both sources
    wl.search.setText("kutya")
    assert wl.proxy.rowCount() == 1
    wl.table.selectRow(0)
    assert wl.detail.word.text() == "kutya"
    shown = wl.detail.body.text()
    assert "MagyarOK" in shown and "Hungarian Core 100" in shown
    wl._mark(True)
    qtbot.waitUntil(lambda: "1 known" in wl.counter.text(), timeout=2000)   # counted at once
    wl.filter.setCurrentText("Known")
    assert wl.proxy.rowCount() == 1
    wl.search.setText("")
    wl.filter.setCurrentText("Not known")
    assert sorted(r["hu"] for r in wl.model.rows if not r["known"]) == ["Mert"]


def test_ticking_known_updates_the_count_straight_away(ctl, qtbot):
    from PySide6.QtCore import Qt
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)
    assert " 0 known" in wl.counter.text()
    box = wl.proxy.index(0, 0)
    assert wl.proxy.setData(box, Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole)
    qtbot.waitUntil(lambda: " 1 known" in wl.counter.text(), timeout=2000)
    wl.table.selectAll()
    wl._mark(True)
    qtbot.waitUntil(lambda: " 2 known" in wl.counter.text(), timeout=2000)
    wl.filter.setCurrentText("Not known")
    assert wl.counter.text().startswith("Showing 0 of 2")


def test_word_list_searches_without_accents(ctl):
    ctl.conn.execute("UPDATE vocab SET hu='kőrös' WHERE key='mert'")
    ctl.show_words()
    ctl.word_list.search.setText("koros")
    assert ctl.word_list.proxy.rowCount() == 1


def test_settings_reject_bad_gaps_and_save_good_ones(qapp, tmp_path):
    d = SettingsDialog(config.Config())
    d.min_gap.setValue(50)
    d.max_gap.setValue(20)
    d._save()
    assert "shortest gap" in d.error.text()
    d.max_gap.setValue(70)
    d._save()
    assert config.load().schedule.max_gap_minutes == 70


def test_import_dialog_refuses_plain_http_to_the_internet(qapp):
    d = ImportDialog(config.Config())
    d.use_connect.setChecked(True)
    d.url.setText("http://example.org:8765")
    d._start()
    assert "only https" in d.result.text() and not d.running


def test_import_dialog_reports_a_bad_file(qapp, qtbot, tmp_path):
    bad = tmp_path / "x.colpkg"
    bad.write_bytes(b"not a zip")
    d = ImportDialog(config.Config())
    d.use_file.setChecked(True)
    d.path.setText(str(bad))
    d._start()
    qtbot.waitUntil(lambda: not d.running, timeout=20_000)
    assert "isn't an Anki package" in d.result.text()


def test_cancel_kills_an_import_stuck_on_a_dead_file(qapp, qtbot, stuck_import):
    d = ImportDialog(config.Config())
    d.use_file.setChecked(True)
    d.path.setText(str(stuck_import))
    d._start()
    qtbot.waitUntil(lambda: d.running, timeout=5_000)
    started = time.monotonic()
    d._cancel()
    qtbot.waitUntil(lambda: not d.running, timeout=5_000)
    assert time.monotonic() - started < 3       # control is back within seconds
    assert "cancelled" in d.result.text().lower()
    assert db.connect().execute("SELECT count(*) FROM vocab").fetchone()[0] == 0


def unkillable(proc):
    """A worker that won't end even killed (a read from a drive that stopped answering
    doesn't end until it answers): Cancel's signals don't reach this one. The real kill,
    to clean up, is QProcess.kill(proc)."""
    proc.terminate = lambda: None
    proc.kill = lambda: None
    return proc


def test_cancel_lets_go_of_an_import_that_wont_end(qapp, qtbot, tmp_path, stuck_import):
    from PySide6.QtCore import QProcess

    d = ImportDialog(config.Config())
    d.use_file.setChecked(True)
    d.path.setText(str(stuck_import))
    d._start()
    qtbot.waitUntil(lambda: d.running, timeout=5_000)
    proc = unkillable(d.proc)
    started = time.monotonic()
    d._cancel()
    qtbot.waitUntil(lambda: not d.running, timeout=6_000)
    assert time.monotonic() - started < 5            # control is back within seconds
    assert "cancelled" in d.result.text().lower() and d.start.isVisibleTo(d)
    said = d.result.text()
    # Another import starts, from a drive that works.
    bad = tmp_path / "x.colpkg"
    bad.write_bytes(b"not a zip")
    d.path.setText(str(bad))
    d._start()
    assert d.running and d.proc is not proc
    qtbot.waitUntil(lambda: not d.running, timeout=20_000)
    assert "isn't an Anki package" in d.result.text()
    # What the one let go of says when it does end is no news.
    QProcess.kill(proc)
    proc.waitForFinished(5_000)
    qapp.processEvents()
    assert "isn't an Anki package" in d.result.text() and said != d.result.text()


def test_lesson_record_survives_reimport_shape(ctl):
    # The lesson reads JSON columns as the importer writes them.
    v = ctl.conn.execute("SELECT * FROM vocab WHERE key='kutya' AND deck='MagyarOK+'"
                         ).fetchone()
    assert json.loads(v["examples"])[0]["en"] == "The dog barks."
    item = ctl.conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                            (v["id"],)).fetchone()[0]
    lesson = lessons.build(ctl.conn, item)
    assert any("Forms" in m for m in lesson.more)


def test_long_lists_of_linked_meanings_can_be_read_to_the_end(ctl, qtbot):
    w = ctl.window
    meanings = [f"meaning number {i}" for i in range(100)]
    ctl.conn.execute("UPDATE vocab SET meanings=? WHERE key='kutya' AND deck!='MagyarOK+'",
                     (json.dumps(meanings),))
    assert ctl.show_lesson()
    w.answer.insert("kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    qtbot.keyClick(w, Qt.Key.Key_M)
    assert w.more.isVisible() and meanings[-1] in w.more.text()
    scroll = w.more_area.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0)
    qtbot.keyClick(w, Qt.Key.Key_End)
    assert scroll.value() == scroll.maximum()


def test_more_is_as_tall_as_its_lines_when_no_explanation_was_ever_shown(qapp, qtbot):
    """More is measured at its own width: a hidden explanation's width (never shown yet,
    so Qt's default, wider than the window) made a long list look shorter than it is,
    and a scroll bar hid its last line."""
    from dateacher import lessons
    from dateacher.gui.lesson_window import LessonWindow
    also = "Also: " + "; ".join(f"meaning {n}" for n in range(1, 21))
    lesson = lessons.Lesson(item_id=1, vocab_id=1, mode="hu_en", prompt="kutya",
                            instruction="Type it in English", tag="HU → EN", accepted=["dog"],
                            english_answer=True, hu="kutya", en="dog", explanation="",
                            more=[also, "Forms: kutyák, kutyát"])
    w = LessonWindow()
    qtbot.addWidget(w)
    w.show_lesson(lesson, None, False)
    qtbot.waitExposed(w)
    w.answered, w.lesson = True, lesson
    w.more_button.setEnabled(True)
    assert w.explain.isHidden()
    w._toggle_more()
    needed = w.more.heightForWidth(w.more_area.viewport().width())
    assert w.more_area.height() >= needed
    assert w.more_area.verticalScrollBar().maximum() == 0


def test_mp3_recordings_load(qapp, qtbot):
    """Decks' recordings are MP3; Qt's format list omits it, but FFmpeg plays it."""
    from pathlib import Path

    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

    player, out = QMediaPlayer(), QAudioOutput()
    out.setVolume(0.0)
    player.setAudioOutput(out)
    with qtbot.waitSignal(player.mediaStatusChanged, timeout=5000,
                          check_params_cb=lambda s: s == QMediaPlayer.MediaStatus.LoadedMedia):
        player.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "data" / "tone.mp3")))
    assert player.error() == QMediaPlayer.Error.NoError


# -- M2: what the user is doing -------------------------------------------------------

class FakeDesktop(Desktop):
    """No D-Bus, no X11: checks answer with a set Activity."""

    def __init__(self):
        super().__init__(start_service=False)
        self.activity = probe.Activity()

    def check(self):
        self.checked.emit(self.activity)
        return True


@pytest.fixture
def busy(qapp, tmp_path):
    conn = db.connect()
    importer.import_notes(conn, [magyarok(1, "kutya", "~k", "dog"), easy(3, "Mert", "Because")],
                          NoMedia(), tmp_path / "media")
    fake = FakeDesktop()
    cfg = config.Config()
    cfg.learning.phrase_of_the_day = False
    c = Controller(qapp, cfg, conn, desktop=fake, start_factory=False)
    c.cfg.schedule.active_hours = "00:00-00:00"
    yield c, fake
    close_controller(c)


def _due(c):
    from datetime import timedelta
    c.next_at = c.next_at - timedelta(days=1)
    c._tick()


def test_fullscreen_holds_the_lesson_until_it_ends(busy):
    from datetime import timedelta
    c, fake = busy
    fake.activity = probe.Activity(fullscreen=True, dnd=True)   # Plasma adds DND
    _due(c)
    assert not c.window.isVisible()
    assert debt.count(c.conn) == 0                  # waiting, not held back for later
    assert "waiting until fullscreen ends" in c.tray.toolTip()
    c.recheck_at -= timedelta(minutes=1)
    c._tick()                                       # still fullscreen a minute later
    assert not c.window.isVisible()
    fake.activity = probe.Activity()
    c._tick()                                       # ended, but not a minute yet
    assert not c.window.isVisible()
    c.recheck_at -= timedelta(minutes=1)
    c._tick()
    assert c.window.isVisible()
    assert "waiting" not in c.tray.toolTip()


def test_a_video_in_a_window_does_not_hold_the_lesson_back(busy):
    c, fake = busy
    # Nothing touched for half an hour, but a video keeps the screensaver off.
    fake.activity = probe.Activity(inhibited=True, playing=True, fullscreen=False,
                                   idle_ms=30 * 60_000)
    _due(c)
    assert c.window.isVisible()


def test_a_lesson_comes_when_the_desktop_cannot_tell_what_is_fullscreen(busy):
    """Wayland outside Plasma: no window says it's fullscreen, so nothing holds it back."""
    c, fake = busy
    fake.activity = probe.Activity(inhibited=True, playing=True)
    _due(c)
    assert c.window.isVisible() and "waiting" not in c.tray.toolTip()


def test_do_not_disturb_queues_silently(busy):
    c, fake = busy
    fake.activity = probe.Activity(dnd=True)
    _due(c)
    assert not c.window.isVisible()
    assert debt.count(c.conn) == 1
    fake.activity = probe.Activity()
    _due(c)
    assert c.window.isVisible()                 # the held-back one, chosen fresh
    assert debt.count(c.conn) == 0


def test_locked_or_idle_waits_and_keeps_the_slot(busy):
    from datetime import timedelta
    c, fake = busy
    fake.activity = probe.Activity(locked=True)
    _due(c)
    assert not c.window.isVisible() and c.next_at < c.next_at.now().astimezone()
    fake.activity = probe.Activity(idle_ms=10 * 60_000)
    c.recheck_at -= timedelta(minutes=1)        # a minute later, it looks again
    c._tick()
    assert not c.window.isVisible()
    fake.activity = probe.Activity(idle_ms=1000)
    c._tick()                                   # not a minute yet: the desktop isn't asked
    assert not c.window.isVisible()
    c.recheck_at -= timedelta(minutes=1)
    c._tick()
    assert c.window.isVisible()


def test_hotkey_and_tray_paths_show_the_window_at_once(busy):
    c, fake = busy
    fake.activity = probe.Activity(fullscreen=True)
    fake.hotkey.emit()
    assert c.window.isVisible()


def test_tray_icon_badge(qapp):
    from dateacher.gui import tray_icon
    assert not tray_icon.icon(0).isNull() and not tray_icon.icon(3).isNull()
    assert tray_icon.badge_colour(2) != tray_icon.badge_colour(7)


# -- M3: grammar lessons and AI grading -------------------------------------------------------

def test_ai_grader_accepts_a_variant_and_keeps_it(ctl, qtbot, monkeypatch):
    from dateacher.grammar.grader import Verdict
    from dateacher.gui import app as app_module
    monkeypatch.setattr(app_module.ai_grader, "grade",
                        lambda *a, **k: Verdict("variant", "'canine' also fits.", True, "m", 0.1))
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    ctl.window.answer.setText("canine")
    ctl.window._enter()
    assert ctl.window.waiting == "checking"
    qtbot.waitUntil(lambda: ctl.window.answered, timeout=5000)
    assert "Accepted" in ctl.window.result.text()
    assert "canine" in lessons.build(ctl.conn, item).accepted       # right next time
    assert "canine" not in json.loads(ctl.conn.execute(
        "SELECT meanings FROM vocab WHERE key='kutya'").fetchone()[0])
    assert ctl.conn.execute("SELECT result, grader_model FROM reviews").fetchone()[:] == (
        "variant", "m")


def test_an_answer_is_timed_from_the_first_key_to_enter(ctl, qtbot, monkeypatch):
    from dateacher.grammar.grader import Verdict
    from dateacher.gui import app as app_module
    asked = []

    def grade(*a, **k):
        asked.append(ctl.lesson.submitted_at)          # stamped before the grader's wait
        return Verdict("variant", "", False, "m", 0.1)

    monkeypatch.setattr(app_module.ai_grader, "grade", grade)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    assert ctl.lesson.started_at is None                # not from the window appearing
    qtbot.keyClicks(ctl.window.answer, "hou")
    first = ctl.lesson.started_at
    assert first is not None
    qtbot.keyClicks(ctl.window.answer, "nd")
    assert ctl.lesson.started_at == first
    ctl.window._enter()
    qtbot.waitUntil(lambda: ctl.window.answered, timeout=5000)
    assert asked[0] is not None
    assert ctl.conn.execute("SELECT latency_ms FROM reviews").fetchone()[0] == int(
        (asked[0] - first).total_seconds() * 1000)


def test_grader_failure_lets_the_learner_mark_themselves(ctl, qtbot, monkeypatch):
    from dateacher.ai.client import AITimeout
    from dateacher.gui import app as app_module

    def slow(*a, **k):
        raise AITimeout("no answer in 5 s")

    monkeypatch.setattr(app_module.ai_grader, "grade", slow)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    ctl.window.answer.setText("hound")
    ctl.window._enter()
    qtbot.waitUntil(lambda: ctl.window.waiting == "self_mark", timeout=5000)
    qtbot.keyClick(ctl.window, Qt.Key.Key_Y)
    assert ctl.window.answered and ctl.window.result.property("grade") == "correct"
    assert ctl.conn.execute("SELECT result, grader_model FROM reviews").fetchone()[:] == (
        "correct", "self")


def test_a_verdict_the_database_was_too_busy_for_is_saved_on_enter(ctl, qtbot, monkeypatch):
    import sqlite3

    from dateacher.ai.client import AITimeout
    from dateacher.gui import app as app_module

    def slow(*a, **k):
        raise AITimeout("no answer in 5 s")

    monkeypatch.setattr(app_module.ai_grader, "grade", slow)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    ctl.window.answer.setText("hound")
    ctl.window._enter()
    assert ctl.window.waiting == "checking"
    qtbot.keyClick(ctl.window.answer, Qt.Key.Key_Tab)      # no hint once it's sent
    assert ctl.lesson.hints == 0
    qtbot.waitUntil(lambda: ctl.window.waiting == "self_mark", timeout=5000)
    real = app_module.lessons.record
    busy = [True]

    def record(*a, **k):
        if busy.pop() if busy else False:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)

    monkeypatch.setattr(app_module.lessons, "record", record)
    qtbot.keyClick(ctl.window, Qt.Key.Key_Y)
    assert ctl.window.waiting == "save" and not ctl.window.answered
    qtbot.keyClick(ctl.window, Qt.Key.Key_Return)          # the import has finished
    assert ctl.window.answered and ctl.window.result.property("grade") == "correct"
    assert ctl.conn.execute("SELECT result, grader_model FROM reviews").fetchone()[:] == (
        "correct", "self")


def test_dont_know_still_explains_after_retrying_a_save(ctl, qtbot, monkeypatch):
    import sqlite3

    from dateacher.gui import app as app_module

    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' LIMIT 1").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    explained = []
    monkeypatch.setattr(ctl, "_explain", lambda: explained.append(ctl.lesson.item_id))
    monkeypatch.setattr(app_module.roles, "available", lambda *args: True)

    def busy(*args, **kwargs):
        raise sqlite3.OperationalError("busy")

    with monkeypatch.context() as patch:
        patch.setattr(lessons, "record", busy)
        ctl.window.dont_know_button.click()
        assert ctl.window.waiting == "save" and not explained
    qtbot.keyClick(ctl.window, Qt.Key.Key_Return)
    assert ctl.window.answered and explained == [item]


def test_no_grader_configured_means_plain_wrong(ctl):
    ctl.cfg.ai.grader = ""
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' LIMIT 1").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    ctl.window.answer.setText("nonsense")
    ctl.window._enter()
    assert ctl.window.answered and ctl.window.result.property("grade") == "wrong"


def test_grammar_lesson_in_the_window(ctl, qtbot):
    from dateacher.grammar import syllabus
    syllabus.sync(ctl.conn, syllabus.load())
    item = ctl.conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                            "WHERE g.key='vowel_harmony'").fetchone()[0]
    payload = {"type": "cloze_suffix", "prompt_hu": "A ___ vagyok. (ház)",
               "prompt_en": "I'm in the house.", "full_sentence_hu": "A házban vagyok.",
               "base_form": "ház", "accepted_answers": ["házban"], "hint": "back vowels",
               "explanation": "ház has back vowels: -ban.", "content_words": ["ház"],
               "new_words": [], "register": "te"}
    ctl.conn.execute("DELETE FROM exercises")       # not the syllabus's own, made at start
    ctl.conn.execute("INSERT INTO exercises(item_id, type, payload, status, created_at) "
                     "VALUES(?, 'cloze_suffix', ?, 'ready', '2026-12-04T00:00:00+00:00')",
                     (item, json.dumps(payload)))
    lessons_done(ctl.conn)                      # its lesson done: it may open by itself
    ctl.cfg.learning.grammar_ratio = 1.0
    ctl.cfg.learning.new_words_per_day = 0
    for n in range(10):                         # a first point once ten words are known
        ctl.conn.execute("INSERT INTO vocab(key, hu, en, known, created_at, updated_at) "
                         "VALUES(?, ?, 'x', 1, 'x', 'x')", (f"szó{n}", f"szó{n}"))
    assert ctl.show_lesson()
    w = ctl.window
    assert ctl.lesson.mode == "grammar" and "___" in w.prompt.text()
    assert w.instruction.text().startswith("New: Endings match the word's vowels.\nPut ház")
    # The grammar course's pages for it before answering: what the card asks for is on show.
    assert ctl.lesson.rule_rest.startswith("Hungarian adds endings")
    assert w.rule_area.isVisible() and w.rule.text() == ctl.lesson.rule_rest
    assert ctl.lesson.rule_rest and ctl.lesson.rule_rest not in w.instruction.text()
    assert w.instruction.y() < w.rule_area.y() < w.answer.y()
    assert w.rule_area.verticalScrollBar().maximum() == 0 or \
        w.rule_area.height() == lesson_window.DEEP_HEIGHT    # whole, or scrolls at most height
    from PySide6.QtGui import QGuiApplication
    assert _on_screen(w, QGuiApplication.primaryScreen().availableGeometry())
    # The title is too long to go beside the instruction: whole, on a line of its own.
    assert w.tag_line.text() == "grammar · Endings match the word's vowels"
    assert not w.tag_line.isHidden() and w.tag.isHidden() and "…" not in w.tag_line.text()
    assert w.prompt.y() < w.tag_line.y() < w.instruction.y()
    assert not w.known_button.isVisible()
    qtbot.keyClick(w.answer, Qt.Key.Key_Tab)
    assert "back vowels" in w.instruction.text()
    qtbot.keyClicks(w.answer, "ban")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.result.property("grade") == "correct"
    assert w.prompt.text() == "A házban vagyok."
    assert w.rule_area.isVisible()                          # still there to read
    qtbot.keyClick(w, Qt.Key.Key_F)
    assert ctl.conn.execute("SELECT status FROM exercises").fetchone()[0] == "flagged"
    # The next lesson, not a new point's first card, has no rule box.
    qtbot.keyClick(w, Qt.Key.Key_Escape)
    ctl.conn.execute("UPDATE exercises SET status='ready'")
    ctl.lesson = None
    ctl._present(lessons.build(ctl.conn, item))
    assert not ctl.lesson.rule_rest and w.rule_area.isHidden()


def test_listening_always_leaves_a_chance_to_recall_the_rule(ctl):
    from dateacher import paths
    from dateacher.grammar import course

    paths.ensure_dir(paths.media_dir())
    (paths.media_dir() / "voice.wav").write_bytes(_silent_wav())
    ctl.cfg.tts.listening_share = 1.0
    ctl.cfg.learning.grammar_ratio = 1.0
    ctl.cfg.learning.new_grammar_per_day = 0
    ctl.cfg.learning.new_words_per_day = 0           # grammar only: no new word's turn
    item = course.item_for(ctl.conn, "vowel_harmony")
    ctl.conn.execute("UPDATE exercises SET audio_hash='voice.wav' WHERE item_id=?", (item,))
    first = lessons.build(ctl.conn, item)
    lessons.record(ctl.conn, first, first.answer_first, ctl.scheduler)
    recall = ctl._next_lesson()
    assert recall.mode == "grammar" and not recall.new_point
    lessons.record(ctl.conn, recall, recall.answer_first, ctl.scheduler)
    assert "vowel_harmony" in selector.recalled_points(ctl.conn)
    # The next exercise introduces the three-way choice, even at 100% listening.
    later = ctl._next_lesson()
    assert later.mode == "grammar" and "Mixed words" in later.rule_rest
    lessons.record(ctl.conn, later, later.answer_first, ctl.scheduler)
    # Even at 100% listening, offer each remaining question in writing. The one
    # that showed a new page also needs a turn without help.
    first_lesson = course.load()[0]
    remaining = course.missed(ctl.conn, first_lesson)
    assert (item, later.exercise_id) in remaining
    for _ in remaining:
        ctl.conn.execute("UPDATE items SET due_at=? WHERE id=?", (db.iso(db.now()), item))
        card = ctl._next_lesson()
        assert card.mode == "grammar" and not card.assisted
        assert (item, card.exercise_id) in course.missed(ctl.conn, first_lesson)
        lessons.record(ctl.conn, card, card.answer_first, ctl.scheduler)
    assert not course.missed(ctl.conn, first_lesson)
    ctl.conn.execute("UPDATE items SET due_at=? WHERE id=?", (db.iso(db.now()), item))
    assert ctl._next_lesson().mode == "listen"


def test_settings_ai_tab_saves_models(qapp):
    d = SettingsDialog(config.Config())
    d.validator.setCurrentText("nanogpt:anthropic/claude-opus-5.5")   # the writer's maker
    d._save()
    assert "another maker" in d.error.text()
    d.generator.setCurrentText("nanogpt:z-ai/glm-5.3")     # the same provider is fine
    d.validator.setCurrentText("nanogpt:google/gemini-3.1-pro-preview")
    d.grader.setCurrentText("")
    d._save()
    cfg = config.load()
    assert cfg.ai.generator == "nanogpt:z-ai/glm-5.3" and cfg.ai.grader == ""
    d = SettingsDialog(config.Config())
    d.validator.setCurrentText("gemini")          # not provider:model
    d._save()
    assert d.error.text().startswith("AI › Double-checks them: “gemini” isn't a model")


def test_listening_lesson_hides_the_word_until_answered(ctl, qtbot):
    from dateacher import paths

    paths.ensure_dir(paths.media_dir())
    (paths.media_dir() / "kutya.wav").write_bytes(_silent_wav())
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl.conn.execute("UPDATE vocab SET audio='[\"kutya.wav\"]' WHERE key='kutya'")
    lesson = lessons.build(ctl.conn, item, listen=True)
    ctl._present(lesson)
    w = ctl.window
    assert w.prompt.text() == "Listen" and "listening" in w.tag.text()
    assert icons.shown(w.play_button) == "speaker" and w.play_button.text() == ""
    assert w.play_button.accessibleName() and w.play_button.toolTip()
    w.answer.insert("kutya")
    w._enter()
    assert w.result.property("grade") == "correct" and w.prompt.text() == "kutya"


def test_missing_recording_gives_a_written_question_instead(ctl):
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl.conn.execute("UPDATE vocab SET audio='[\"missing.wav\"]' WHERE key='kutya'")
    ctl._present(lessons.build(ctl.conn, item, listen=True))
    assert ctl.lesson.mode == "hu_en" and ctl.window.prompt.text() == "kutya"
    assert "English" in ctl.window.instruction.text()
    ctl.window.answer.setText("dog")
    ctl.window._enter()
    assert ctl.window.result.property("grade") == "correct"


def test_a_missing_story_recording_never_grades_a_silent_dictation(ctl, tmp_path):
    from dateacher import paths
    from dateacher.courses import store
    from test_course_flow import course

    with ctl.conn:
        store.save(ctl.conn, course(tmp_path), paths.media_dir())
    item = ctl.conn.execute("SELECT id FROM items WHERE kind='sentence' "
                            "AND direction='listen' ORDER BY id LIMIT 1").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    assert ctl.window.answer.isHidden() and "Recording unavailable" in ctl.lesson.instruction
    assert "Az orvos" in ctl.window.prompt.text()
    ctl._finished()
    assert not ctl.conn.execute("SELECT 1 FROM reviews WHERE item_id=?", (item,)).fetchone()


@pytest.mark.parametrize("close", ["got_it", "next"])
def test_a_dictation_without_its_recording_waits_a_day(ctl, tmp_path, close):
    """Unscored, it was left due: the most overdue are chosen at random, so it came back
    lesson after lesson while its file was missing. It now waits a day, its learning
    state untouched, and is asked properly once the recording is back."""
    from datetime import UTC, datetime

    from dateacher import paths, selector
    from dateacher.courses import store
    from test_course_flow import course

    with ctl.conn:
        store.save(ctl.conn, course(tmp_path), paths.media_dir())
    item = ctl.conn.execute("SELECT id FROM items WHERE kind='sentence' "
                            "AND direction='listen' ORDER BY id LIMIT 1").fetchone()[0]
    past = db.iso(datetime.now(UTC) - timedelta(days=3))
    ctl.conn.execute("UPDATE items SET due_at=? WHERE id=?", (past, item))
    state = ctl.conn.execute("SELECT fsrs_state FROM items WHERE id=?", (item,)).fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    assert ctl.lesson.mode == "preview"
    ctl._finished() if close == "got_it" else ctl._next()
    due, after = ctl.conn.execute("SELECT due_at, fsrs_state FROM items WHERE id=?",
                                  (item,)).fetchone()
    assert datetime.fromisoformat(due) > datetime.now(UTC) + timedelta(hours=23)
    assert after == state
    assert not ctl.conn.execute("SELECT 1 FROM reviews WHERE item_id=?", (item,)).fetchone()
    import random
    only_course = selector.Mix(new_words_per_day=0, grammar_ratio=0.0, course_ratio=1.0)
    for seed in range(20):                          # not chosen again today
        choice = selector.next_item(ctl.conn, datetime.now(UTC), only_course,
                                    rng=random.Random(seed))
        assert choice is None or choice.item_id != item


def test_i_dont_know_explains_after_a_busy_save_is_retried(ctl, qtbot, monkeypatch):
    """The miss could only be saved on the second try (an import held the word list):
    the explanation came only from the first try's path, so it never came."""
    import sqlite3

    from dateacher import explain
    asked = []
    monkeypatch.setattr(explain, "ask", lambda model, prompt, timeout=0: (
        asked.append(prompt) or (dict(EXPLAINED), "anthropic:test-model")))
    record = lessons.record
    busy = [True]

    def first_busy(*a, **k):
        if busy.pop() if busy else False:
            raise sqlite3.OperationalError("database is locked")
        return record(*a, **k)

    w = ctl.window
    _recall_lesson(ctl, qtbot)
    monkeypatch.setattr(lessons, "record", first_busy)
    w.dont_know_button.click()
    assert w.waiting == "save" and not asked
    qtbot.keyClick(w, Qt.Key.Key_Return)            # Enter: try saving again
    assert w.answered
    qtbot.waitUntil(lambda: "How it's built" in w.deep.text(), timeout=3000)
    assert len(asked) == 1
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "a key")     # NanoGPT's voices need it
    d = SettingsDialog(config.Config())
    d.engine.setCurrentIndex(d.engine.findData("off"))
    d.voice_boxes["hu_HU-berta-medium"].setChecked(True)
    d.listening.setValue(35)
    d._save()
    t = config.load().tts
    assert t.engine == "off" and "hu_HU-berta-medium" in t.voices and t.listening_share == 0.35
    d = SettingsDialog(config.load())
    d.engine.setCurrentIndex(d.engine.findData("nanogpt"))
    d.nanogpt_boxes["hu-HU-Reka:MAI-Voice-2.1-Flash"].setChecked(True)
    d.nanogpt_boxes["hu-HU-Bence:MAI-Voice-2.1-Flash"].setChecked(False)
    d._save()
    t = config.load().tts
    assert t.engine == "nanogpt" and t.nanogpt_voices == [
        "hu-HU-Lilla:MAI-Voice-2.1-Flash", "hu-HU-Reka:MAI-Voice-2.1-Flash",
        "hu-HU-Reka:MAI-Voice-2.1"]


def test_settings_ai_tab_saves_the_new_roles(qapp):
    d = SettingsDialog(config.Config())
    assert d.explainer.currentText() == "" and d.conversation.currentText().startswith(
        "anthropic:claude-sonnet")
    d.explainer.setCurrentText("nanogpt:z-ai/glm-5.3")
    d.transcriber.setCurrentText("nanogpt:gpt-4o-mini-transcribe")
    d._save()
    ai = config.load().ai
    assert ai.explainer == "nanogpt:z-ai/glm-5.3"
    assert ai.transcriber == "nanogpt:gpt-4o-mini-transcribe"



def test_phrase_of_the_day_card(ctl, qtbot):
    from conftest import fsi
    from dateacher.anki import importer as imp
    imp.import_notes(ctl.conn, [fsi(90, "Jó étvágyat!", "Enjoy your meal!")], NoMedia(),
                     ctl.conn and __import__("dateacher.paths", fromlist=["x"]).media_dir())
    ctl.cfg.learning.phrase_of_the_day = True
    ctl.cfg.learning.morning = "00:00"
    assert ctl.show_lesson()
    w = ctl.window
    assert ctl.lesson.mode == "phrase" and w.prompt.text() == "Jó étvágyat!"
    assert not w.answer.isVisible() and w.result.text() == "Enjoy your meal!"
    qtbot.keyClick(w, Qt.Key.Key_Return)
    assert not w.isVisible()
    assert ctl.show_lesson() and ctl.lesson.mode != "phrase"     # once a day


def test_stats_window(ctl, qtbot):
    ctl.show_stats()
    sw = ctl.stats_window
    qtbot.addWidget(sw)
    assert sw.labels["streak"].text() == "0" and len(sw.forecast.days) == 7


@pytest.mark.parametrize("download", [False, True])
def test_speech_is_offered_once_never_downloaded_unasked(ctl, qtbot, monkeypatch, download):
    started = []
    monkeypatch.setattr(ctl.speech_setup, "start", started.append)
    ctl.show_welcome()
    w = ctl.welcome
    qtbot.waitExposed(w)
    assert not started
    if download:
        w.voice.click()
    w.done_button.click()
    assert db.get_state(ctl.conn, "welcome_seen") == "1"
    assert bool(started) == download


def test_grader_only_for_translations_when_asked(ctl, monkeypatch):
    from dateacher.gui import app as app_module
    asked = []
    monkeypatch.setattr(app_module.ai_grader, "grade", lambda *a, **k: asked.append(a))
    ctl.cfg.ai.grader, ctl.cfg.ai.grade = "anthropic:claude-opus-5-5", "translations"
    lesson = lessons.build(ctl.conn, ctl.conn.execute(
        "SELECT id FROM items WHERE direction='hu_en' LIMIT 1").fetchone()[0])
    lesson.translation = False                 # as a cloze would be
    ctl._present(lesson)
    ctl.window.answer.setText("nonsense")
    ctl.window._enter()
    assert ctl.window.answered and ctl.window.result.property("grade") == "wrong"
    assert not asked


def test_a_self_mark_can_be_answered_or_left_with_the_mouse(ctl, qtbot, monkeypatch):
    from PySide6.QtGui import QTextDocumentFragment

    from dateacher.ai.client import AIError
    from dateacher.gui import app as app_module

    def no_key(*a, **k):
        raise AIError("no API key for Anthropic (Settings › AI)")

    monkeypatch.setattr(app_module.ai_grader, "grade", no_key)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    lesson = lessons.build(ctl.conn, item)
    lesson.accepted = ["You're a dog"]
    ctl._present(lesson)
    w = ctl.window
    w.answer.setText("hound")
    w._enter()
    qtbot.waitUntil(lambda: w.waiting == "self_mark", timeout=5000)
    shown = QTextDocumentFragment.fromHtml(w.result.text()).toPlainText()
    assert "You're a dog" in shown and "&#x27;" not in shown
    assert w.mark_yes.isVisible() and w.close_button.isVisible()
    qtbot.mouseClick(w.mark_yes, Qt.MouseButton.LeftButton)
    assert w.answered and w.result.property("grade") == "correct" and not w.mark_yes.isVisible()
    qtbot.mouseClick(w.close_button, Qt.MouseButton.LeftButton)     # answered: done
    assert not w.isVisible()
    # Esc while marking: later, not lost.
    ctl._present(lessons.build(ctl.conn, item))
    w.answer.setText("hound")
    w._enter()
    qtbot.waitUntil(lambda: w.waiting == "self_mark", timeout=5000)
    qtbot.keyClick(w, Qt.Key.Key_Escape)
    assert not w.isVisible() and len(json.loads(db.get_state(ctl.conn, "debt", "[]"))) == 1
    # The close button before answering: later too.
    ctl._present(lessons.build(ctl.conn, item))
    qtbot.mouseClick(w.close_button, Qt.MouseButton.LeftButton)
    assert not w.isVisible()
    assert [d["item"] for d in json.loads(db.get_state(ctl.conn, "debt", "[]"))] == [item]


def test_a_new_sentence_is_read_and_heard_then_counts_as_met(ctl, qtbot, tmp_path):
    from dateacher import paths
    from dateacher.courses import progress, store
    from test_course_flow import course
    with ctl.conn:
        store.save(ctl.conn, course(tmp_path), paths.media_dir())
    ctl.conn.execute("UPDATE texts SET coverage=1")
    item = progress.next_new(ctl.conn)
    ctl._present(lessons.build(ctl.conn, item, new=True))
    w = ctl.window
    qtbot.waitExposed(w)
    assert w.answer.isHidden() and w.answered and "The doctor works" in w.result.text()
    assert "hospital-in" in w.explain.text() and w.prompt.property("long") is False
    qtbot.keyClick(w, Qt.Key.Key_Return)
    assert not w.isVisible()
    assert ctl.conn.execute("SELECT introduced_at FROM items WHERE id=?", (item,)).fetchone()[0]


def test_next_after_the_last_reading_records_it_once(ctl, tmp_path, monkeypatch):
    from dateacher import paths
    from dateacher.courses import store
    from test_course_flow import course
    with ctl.conn:
        store.save(ctl.conn, course(tmp_path), paths.media_dir())
    item = ctl.conn.execute("SELECT id FROM items WHERE kind='sentence' "
                            "AND direction='hu_en' LIMIT 1").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item, new=True))
    assert "listen" not in ctl.lesson.instruction   # no recording aligned yet
    monkeypatch.setattr(ctl, "_next_lesson", lambda: None)
    ctl._next()
    assert ctl.lesson is None
    reviews = ctl.conn.execute("SELECT count(*) FROM reviews WHERE item_id=?", (item,))
    assert reviews.fetchone()[0] == 1


def test_a_snoozed_sentence_comes_back_from_the_debt(ctl, tmp_path):
    from dateacher import paths
    from dateacher.courses import store
    from test_course_flow import course
    with ctl.conn:
        store.save(ctl.conn, course(tmp_path), paths.media_dir())
    item, sid = ctl.conn.execute("SELECT id, ref_id FROM items WHERE kind='sentence' AND "
                                 "direction='hu_en' ORDER BY ref_id LIMIT 1").fetchone()
    # A word with the sentence's number, Known: it was looked up instead, and dropped.
    ctl.conn.execute("UPDATE vocab SET known=1 WHERE id=?", (sid,))
    ctl.conn.execute("UPDATE items SET fsrs_state='{}', due_at='9999' WHERE id=?", (item,))
    ctl._owe(lessons.build(ctl.conn, item))
    lesson = ctl._next_lesson()
    assert (lesson.item_id, lesson.mode) == (item, "hu_en") and debt.count(ctl.conn) == 0


def test_hungarian_letters_can_be_clicked_into_the_answer(ctl, qtbot):
    en_hu = ctl.conn.execute("SELECT id FROM items WHERE direction='en_hu' AND ref_id="
                             "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, en_hu))
    w = ctl.window
    qtbot.waitExposed(w)
    assert w.letters.isVisible() and [b.text() for b in w.letter_buttons] == list("áéíóöőúüű")
    qtbot.keyClicks(w.answer, "kuty")
    qtbot.mouseClick(w.letter_buttons[0], Qt.MouseButton.LeftButton)                # á
    qtbot.mouseClick(w.letter_buttons[5], Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.ShiftModifier)                             # Ő
    assert w.answer.text() == "kutyáŐ" and w.focusWidget() is w.answer
    hu_en = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                             "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, hu_en))
    assert not w.letters.isVisible()                 # an English answer doesn't need them


def test_settings_say_which_keys_are_stored_without_waiting_for_the_keyring(qtbot, monkeypatch):
    from dateacher.ai import keys
    states = {"anthropic": keys.STORED, "nanogpt": keys.NONE, "openrouter": keys.LOCKED,
              "azure": keys.NONE}
    monkeypatch.setattr(keys, "state", lambda name: states.get(name, keys.NONE))
    d = SettingsDialog(config.Config())
    qtbot.addWidget(d)
    qtbot.waitUntil(lambda: "locked" in d.key_rows["openrouter"].state.text(), timeout=3000)
    assert "is stored" in d.key_rows["anthropic"].state.text()
    assert d.key_rows["anthropic"].remove_button.isEnabled()
    assert "No key" in d.key_rows["nanogpt"].state.text()
    assert not d.key_rows["nanogpt"].remove_button.isEnabled()
    assert "No key" in d.azure_key.state.text()
    d.course_ratio.setValue(40)
    d.new_sentences.setValue(3)
    d._save()
    saved = config.load()
    assert (saved.learning.course_ratio, saved.learning.new_sentences_per_day) == (0.4, 3)


def test_ctrl_r_records_in_a_lesson_and_hiding_it_lets_go(ctl, qtbot, fake_mic,
                                                          monkeypatch):
    monkeypatch.setattr(ctl.audio, "has_audio", lambda: True)    # something to compare to
    assert ctl.show_lesson()
    w = ctl.window
    stopped = []
    ctl.audio.stop = lambda: stopped.append(True)
    w.answer.setFocus()
    qtbot.keyClick(w.answer, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier)
    assert w.recorder.recording() and stopped and w.answer.text() == ""
    w.recorder._incoming += bytes(range(256)) * 50
    w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_R,
                              Qt.KeyboardModifier.ControlModifier))
    assert not w.recorder.recording() and w.recorder.has_recording()
    w.hide()
    assert not w.recorder.has_recording()


EXPLAINED = {"meaning": "A dog.", "structure": "kutya: a noun <stem>.",
             "examples": [{"hu": "A kutya ugat.", "en": "The dog barks."}],
             "watch_out": "Not to be confused with kutyus (doggy)."}


def _recall_lesson(ctl, qtbot):
    """Past the new-word lesson for kutya, to the EN -> HU recall."""
    ctl.show_lesson()
    qtbot.keyClicks(ctl.window.answer, "kutya")
    qtbot.keyClick(ctl.window.answer, Qt.Key.Key_Return)
    qtbot.keyClick(ctl.window, Qt.Key.Key_Return)
    assert ctl.show_lesson() and ctl.lesson.mode == "en_hu"


def test_i_dont_know_shows_the_answer_counts_it_missed_and_explains(ctl, qtbot, monkeypatch):
    from dateacher import explain
    asked = []

    def ask(model, prompt, timeout=explain.TIMEOUT):
        asked.append((model, prompt))
        return dict(EXPLAINED), "anthropic:test-model"

    monkeypatch.setattr(explain, "ask", ask)
    w = ctl.window
    ctl.show_lesson()
    assert ctl.lesson.mode == "new" and not w.dont_know_button.isVisible()  # answer on show
    qtbot.keyClicks(w.answer, "kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    qtbot.keyClick(w, Qt.Key.Key_Return)
    assert ctl.show_lesson() and w.dont_know_button.isVisible()
    assert "[Ctrl+D] don't know" in w.keys.text()
    item = ctl.lesson.item_id
    qtbot.keyClick(w.answer, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    shown = w.result.text()                          # the answer, after a light bulb
    assert w.answered and shown.endswith("&nbsp;kutya") and "icon-hint-" in shown
    assert w.result.accessibleName() == "The answer: kutya"     # what the bulb means
    assert tuple(ctl.conn.execute("SELECT result, rating, grader_model FROM reviews WHERE "
                                  "item_id=? ORDER BY id DESC", (item,)).fetchone()) == (
        "wrong", 1, "dont_know")
    qtbot.waitUntil(lambda: "How it's built" in w.deep.text(), timeout=3000)
    assert "&lt;stem&gt;" in w.deep.text() and w.deep_area.isVisible()
    assert asked[0][0] == ctl.cfg.ai.grader and "The answer: kutya" in asked[0][1]
    # Shown by itself after "I don't know": the button says so, and hides it (E too).
    assert w.explain_button.text() == "Hide explanation" and "[E] hide explanation" in \
        w.keys.text()
    qtbot.keyClick(w, Qt.Key.Key_E)
    assert not w.deep_area.isVisible() and w.explain_button.text() == "Show explanation"
    w.explain_button.click()
    assert w.deep_area.isVisible() and w.explain_button.text() == "Hide explanation"
    assert len(asked) == 1                           # shown again, not asked again
    # The same word another time: explained from what was kept, with no AI call.
    qtbot.keyClick(w, Qt.Key.Key_Return)
    ctl.lesson = None
    ctl._present(lessons.build(ctl.conn, item))
    w.answer.setText("?")                       # "?" and Enter: I don't know
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.answered and "How it's built" in w.deep.text() and len(asked) == 1


@pytest.mark.parametrize("late", [False, True], ids=["explained", "explained-late"])
def test_got_it_after_i_dont_know_keeps_the_word_missed(ctl, qtbot, monkeypatch, late):
    """I don't know, the explanation, then Got it to close: the miss stands. Got it
    records nothing more, whether the explanation came before it or only after, and a
    word that was known before is due again soon and no longer counts as known."""
    import threading
    from datetime import UTC, datetime

    from fsrs import Card, State

    from dateacher import explain, srs
    from dateacher.grammar import generator
    release = threading.Event()

    def ask(model, prompt, timeout=explain.TIMEOUT):
        release.wait(10)
        return dict(EXPLAINED), "anthropic:test-model"

    monkeypatch.setattr(explain, "ask", ask)
    if not late:
        release.set()
    w = ctl.window
    _recall_lesson(ctl, qtbot)
    item = ctl.lesson.item_id
    now = datetime.now(UTC)
    remembered = Card(state=State.Review, stability=30.0, difficulty=5.0, due=now,
                      last_review=now - timedelta(days=30), step=None)
    ctl.conn.execute("UPDATE items SET fsrs_state=?, due_at=? WHERE id=?",
                     (remembered.to_json(), db.iso(now), item))
    assert "kutya" in generator.known_words(ctl.conn)
    before = ctl.conn.execute("SELECT count(*) FROM reviews").fetchone()[0]

    w.dont_know_button.click()
    assert w.answered and w.got_it.isVisible()
    if not late:
        qtbot.waitUntil(lambda: "How it's built" in w.deep.text(), timeout=3000)
    qtbot.mouseClick(w.got_it, Qt.MouseButton.LeftButton)
    assert ctl.lesson is None and not w.isVisible()
    if late:
        release.set()                                 # the explanation comes after Got it
        key = explain.key_for(ctl.conn, lessons.build(ctl.conn, item))
        qtbot.waitUntil(lambda: explain.cached(ctl.conn, key) is not None, timeout=3000)

    rows = ctl.conn.execute("SELECT item_id, result, rating, grader_model FROM reviews "
                            "ORDER BY id").fetchall()[before:]
    assert [tuple(r) for r in rows] == [(item, "wrong", 1, "dont_know")]
    state = ctl.conn.execute("SELECT fsrs_state FROM items WHERE id=?", (item,)).fetchone()[0]
    card = Card.from_json(state)
    assert card.stability < ctl.cfg.learning.known_vocab_stability_days
    assert card.due - now < timedelta(days=1) and card.state == srs.State.Relearning
    assert "kutya" not in generator.known_words(ctl.conn)


def _on_screen(w, area) -> bool:
    """The lesson window, and its Got it button, inside the screen's free area."""
    from PySide6.QtCore import QRect
    button = QRect(w.got_it.mapToGlobal(w.got_it.rect().topLeft()), w.got_it.size())
    return area.contains(w.frameGeometry()) and (not w.got_it.isVisible()
                                                 or area.contains(button))


def test_the_explanation_keeps_the_lesson_window_on_the_screen(ctl, qtbot, monkeypatch):
    """The window grows when the explanation comes after "I don't know": it was placed
    from its size before the frame took the explanation in, and its buttons hung off
    the bottom of the screen (Windows, 1280x800)."""
    from PySide6.QtGui import QGuiApplication

    from dateacher import explain
    long = dict(EXPLAINED, meaning=EXPLAINED["meaning"] * 40)
    monkeypatch.setattr(explain, "ask", lambda model, prompt, timeout=0: (long, "x:y"))
    w = ctl.window
    area = QGuiApplication.primaryScreen().availableGeometry()
    _recall_lesson(ctl, qtbot)
    assert _on_screen(w, area)
    w.dont_know_button.click()
    qtbot.waitUntil(lambda: "How it's built" in w.deep.text(), timeout=3000)
    assert w.deep_area.isVisible() and _on_screen(w, area)
    w.more_button.click()                           # More opens below it, as tall again
    assert w.more_area.isVisible() and _on_screen(w, area)
    assert w.frameGeometry().bottom() == area.bottom() - lesson_window.MARGIN - 1


def test_a_short_screen_scrolls_the_explanation_in_less_room(ctl, qtbot, monkeypatch):
    """Taller than the screen (a laptop at 125%): the explanation and More scroll in
    less room, so Got it stays on the screen, and the top is never above it."""
    from PySide6.QtCore import QRect

    from dateacher import explain
    long = dict(EXPLAINED, meaning=EXPLAINED["meaning"] * 40)
    monkeypatch.setattr(explain, "ask", lambda model, prompt, timeout=0: (long, "x:y"))
    w = ctl.window
    area = QRect(0, 0, 1093, 480)
    monkeypatch.setattr(w, "_screen_area", lambda: area)
    _recall_lesson(ctl, qtbot)
    w.dont_know_button.click()
    qtbot.waitUntil(lambda: "How it's built" in w.deep.text(), timeout=3000)
    w.more_button.click()
    assert w.more_area.isVisible() and _on_screen(w, area)
    assert lesson_window.SCROLL_LEAST <= w.deep_area.height() < lesson_window.DEEP_HEIGHT
    # Still readable to the end: it scrolls.
    scroll = w.deep_area.verticalScrollBar()
    assert scroll.maximum() > 0
    qtbot.keyClick(w, Qt.Key.Key_M)                  # More closed: room for the explanation
    assert not w.more_area.isVisible() and _on_screen(w, area)


def test_explain_after_an_answer_and_when_the_ai_fails(ctl, qtbot, monkeypatch):
    from dateacher import explain
    from dateacher.ai.client import AIError
    calls = []

    def ask(model, prompt, timeout=explain.TIMEOUT):
        calls.append(model)
        if len(calls) == 1:
            raise AIError("no API key for Anthropic (Claude) (Settings › AI)")
        return dict(EXPLAINED), model

    monkeypatch.setattr(explain, "ask", ask)
    ctl.cfg.ai.explainer = "nanogpt:some/model"
    _recall_lesson(ctl, qtbot)
    w = ctl.window
    qtbot.keyClick(w, Qt.Key.Key_E)            # not answered yet: nothing
    assert not calls
    w.answer.setText("kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    qtbot.keyClick(w, Qt.Key.Key_E)
    qtbot.waitUntil(lambda: "No explanation" in w.deep.text(), timeout=3000)
    assert "Settings › AI" in w.deep.text() and w.explain_button.isEnabled()
    assert w.explain_button.text() == "Explain"          # it may work if tried again
    w.explain_button.click()                     # try again
    assert w.explain_button.text() == "Explaining…" and not w.explain_button.isEnabled()
    qtbot.waitUntil(lambda: "Meaning" in w.deep.text(), timeout=3000)
    assert w.explain_button.text() == "Hide explanation" and w.explain_button.isEnabled()
    assert calls == ["nanogpt:some/model"] * 2


def test_a_late_explanation_is_kept_but_not_shown_on_the_next_lesson(ctl, qtbot):
    from dateacher import explain
    _recall_lesson(ctl, qtbot)
    w = ctl.window
    w.answer.setText("kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    key = explain.key_for(ctl.conn, ctl.lesson)
    ctl.explain_serial = 5
    qtbot.keyClick(w, Qt.Key.Key_Return)         # the lesson is over
    ctl._explained(5, (key, dict(EXPLAINED), "anthropic:x"))
    assert explain.cached(ctl.conn, key)["meaning"] == "A dog."


def test_next_catches_up_first_then_keeps_going_and_the_timing_holds(ctl, qtbot):
    from datetime import timedelta

    from dateacher.gui.app import now_local
    w = ctl.window
    gap = timedelta(minutes=ctl.cfg.schedule.min_gap_minutes)
    assert ctl.show_lesson() and ctl.lesson.mode == "new"       # kutya, new
    qtbot.keyClicks(w.answer, "kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert "[N] next (1 due)" in w.keys.text()     # its other direction is due now
    first = ctl.lesson.item_id
    qtbot.keyClick(w, Qt.Key.Key_N)
    # What's owed comes first, though a new word (Mert) is waiting.
    assert w.isVisible() and ctl.lesson.mode == "en_hu" and ctl.lesson.item_id != first
    assert ctl.next_at >= now_local() + gap - timedelta(seconds=5)   # counted from now
    w.answer.insert("kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert "[N] next  " in w.keys.text() and "due)" not in w.keys.text()   # caught up
    qtbot.keyClick(w, Qt.Key.Key_N)                 # ...and Next keeps going: something new
    assert w.isVisible() and ctl.lesson.mode == "new" and ctl.lesson.hu == "Mert"
    qtbot.keyClicks(w.answer, "Mert")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    before = now_local()
    qtbot.keyClick(w, Qt.Key.Key_Return)            # Got it: the automatic one still comes,
    assert not w.isVisible()                        # at the usual gap after this lesson
    assert before + gap - timedelta(seconds=5) <= ctl.next_at


def test_next_takes_a_missed_lesson_first(ctl, qtbot):
    w = ctl.window
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='mert'").fetchone()[0]
    item = ctl.conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                            (vid,)).fetchone()[0]
    ctl._owe(lessons.build(ctl.conn, item, new=True))       # a snoozed lesson
    assert debt.count(ctl.conn) == 1
    ctl.cfg.learning.phrase_of_the_day = False
    vid_k = ctl.conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    kutya = ctl.conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                             (vid_k,)).fetchone()[0]
    ctl._present(lessons.build(ctl.conn, kutya, new=True))
    qtbot.keyClicks(w.answer, "kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert "(2 due)" in w.keys.text()              # the missed one, and kutya's other way
    qtbot.keyClick(w, Qt.Key.Key_N)
    assert ctl.lesson.item_id == item and debt.count(ctl.conn) == 0


def test_a_snoozed_word_flagged_since_waits_with_its_flag(ctl):
    item, vid = ctl.conn.execute("SELECT id, ref_id FROM items WHERE kind='vocab' AND "
                                 "direction='hu_en' ORDER BY id LIMIT 1").fetchone()
    ctl.conn.execute("UPDATE items SET fsrs_state='{}', due_at='9999' WHERE id=?", (item,))
    ctl._owe(lessons.build(ctl.conn, item))
    with ctl.conn:
        lessons.flag(ctl.conn, vid)
    lesson = ctl._next_lesson()
    assert lesson is None or lesson.vocab_id != vid
    assert debt.count(ctl.conn) == 0


def test_no_microphone_when_there_is_nothing_to_compare_with(ctl, fake_mic):
    """Recording yourself is for hearing yourself next to the recording: none, no mic,
    and Ctrl+R does nothing."""
    assert ctl.show_lesson()
    w = ctl.window
    assert not ctl.audio.has_audio()
    assert not w.recording.isVisibleTo(w) and not w.play_button.isVisibleTo(w)
    w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_R,
                              Qt.KeyboardModifier.ControlModifier))
    assert not w.recorder.recording()


def test_a_gap_fill_says_what_goes_in_the_blank(ctl):
    """"___ megyek. (Ödön)" read as if Ödön came after megyek."""
    from dateacher import lessons
    from dateacher.grammar import syllabus
    syllabus.sync(ctl.conn, syllabus.load())
    item = ctl.conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                            "WHERE g.key='vowel_harmony'").fetchone()[0]
    payload = {"type": "cloze_suffix", "prompt_hu": "___ megyek. (Ödön)",
               "prompt_en": "I'm going to Ödön's.", "full_sentence_hu": "Ödönhöz megyek.",
               "base_form": "Ödön", "accepted_answers": ["Ödönhöz"], "hint": "",
               "explanation": "", "content_words": ["megy"], "new_words": [],
               "register": "te"}
    ctl.conn.execute("DELETE FROM exercises")       # not the syllabus's own, made at start
    ctl.conn.execute("INSERT INTO exercises(item_id, type, payload, status, created_at) "
                     "VALUES(?, 'cloze_suffix', ?, 'ready', 'x')", (item, json.dumps(payload)))
    lesson = lessons.build(ctl.conn, item)
    assert lesson.prompt == "___ megyek."
    assert lesson.instruction.splitlines()[-2:] == [
        "Put Ödön (a name) in the blank, in the right form (the whole word, or all the "
        "letters you add to the word given).", "I'm going to Ödön's."]
    for typed in ("Ödönhöz", "höz", "Ödönhöz megyek", "ödönhöz megyek."):
        assert lessons.grade_answer(lesson, typed).result == "correct", typed
    assert lessons.grade_answer(lesson, "ödön megyek").result == "wrong"
    payload["base_gloss"] = "a man's name"
    ctl.conn.execute("UPDATE exercises SET payload=?", (json.dumps(payload),))
    assert "Put Ödön (a man's name) in" in lessons.build(ctl.conn, item).instruction


def test_on_a_recall_card_the_microphone_comes_with_play_after_answering(ctl, qtbot,
                                                                       monkeypatch):
    """EN -> HU: the recording would give the answer away, so it waits for the answer;
    the microphone with it (before, there's nothing to compare with)."""
    from dateacher import lessons
    monkeypatch.setattr(ctl.audio, "has_audio", lambda: True)
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='en_hu' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    w = ctl.window
    assert not w.play_button.isVisibleTo(w) and not w.recording.isVisibleTo(w)
    qtbot.keyClicks(w.answer, "kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.play_button.isVisibleTo(w) and w.recording.isVisibleTo(w)


def test_a_silent_reply_card_shows_what_was_said_without_counting_replays(ctl, qtbot):
    from dateacher import textnorm
    from dateacher.grammar import syllabus
    points = syllabus.load()
    syllabus.sync(ctl.conn, points)
    syllabus.sync_examples(ctl.conn, points)
    for hu in ("Köszönöm.", "Szívesen.", "Hogy hívnak?"):
        ctl.conn.execute("INSERT INTO vocab(key, hu, en, created_at, updated_at) "
                         "VALUES(?, ?, 'x', 'x', 'x')", (textnorm.normalize_answer(hu), hu))
        ctl.conn.execute("INSERT INTO items(kind, ref_id, direction, fsrs_state) VALUES("
                         "'vocab', last_insert_rowid(), 'hu_en', '{}')")
    item, first = ctl.conn.execute(
        "SELECT i.id, min(e.id) FROM items i JOIN grammar_points g ON g.id=i.ref_id "
        "JOIN exercises e ON e.item_id=i.id WHERE g.key='listen_and_answer'").fetchone()
    ctl._present(lessons.build(ctl.conn, item, exercise_id=first))
    w = ctl.window
    qtbot.waitExposed(w)
    assert ctl.lesson.mode == "reply"                 # no recording: read and answered
    w.replay.emit()
    w.replay.emit()                                  # no recording to play
    right = str(["1", "2"][ctl.lesson.instruction.index("Szívesen.")
                           > ctl.lesson.instruction.index("Hogy hívnak?")])
    w.answer.setText(right)
    w._enter()
    qtbot.waitUntil(lambda: w.answered, timeout=5000)
    w.replay.emit()                                  # after the answer: not counted
    assert w.result.property("grade") == "correct"
    assert w.prompt.accessibleName() == "Köszönöm."  # what was said, now shown
    assert "Köszönöm. (Thank you.)" in w.explain.text()
    qtbot.keyClick(w, Qt.Key.Key_Return)
    assert ctl.conn.execute("SELECT mode, result, replays FROM reviews").fetchone()[:] == (
        "reply", "correct", 0)


def test_a_reply_in_your_own_words_goes_to_the_grader_and_is_kept(ctl, qtbot, monkeypatch):
    from dateacher import textnorm
    from dateacher.grammar import syllabus
    from dateacher.grammar.grader import Verdict
    from dateacher.gui import app as app_module
    asked = []

    def grade(model, task, expected, answer, **k):
        asked.append((task, answer))
        return Verdict("variant", "It also answers thanks.", True, "m", 0.1)

    monkeypatch.setattr(app_module.ai_grader, "grade", grade)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    points = syllabus.load()
    syllabus.sync(ctl.conn, points)
    syllabus.sync_examples(ctl.conn, points)
    for hu in ("Köszönöm.", "Szívesen.", "Hogy hívnak?"):
        ctl.conn.execute("INSERT INTO vocab(key, hu, en, created_at, updated_at) "
                         "VALUES(?, ?, 'x', 'x', 'x')", (textnorm.normalize_answer(hu), hu))
        ctl.conn.execute("INSERT INTO items(kind, ref_id, direction, fsrs_state) VALUES("
                         "'vocab', last_insert_rowid(), 'hu_en', '{}')")
    item, first = ctl.conn.execute(
        "SELECT i.id, min(e.id) FROM items i JOIN grammar_points g ON g.id=i.ref_id "
        "JOIN exercises e ON e.item_id=i.id WHERE g.key='listen_and_answer'").fetchone()
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, item, exercise_id=first))
    w.answer.setText("Szóra sem érdemes.")
    w._enter()
    qtbot.waitUntil(lambda: w.answered, timeout=5000)
    assert "Accepted" in w.result.text()
    assert asked[0][1] == "Szóra sem érdemes." and "Köszönöm." in asked[0][0]
    syllabus.sync_examples(ctl.conn, syllabus.load())         # the next start keeps it
    lesson = lessons.build(ctl.conn, item, exercise_id=first)
    assert lessons.grade_answer(lesson, "Szóra sem érdemes.").result == "correct"
    ctl._present(lesson)
    w.answer.setText("Hogy hívnak?")                        # the other choice: no question
    w._enter()
    assert w.answered and w.result.property("grade") == "wrong" and len(asked) == 1


def _silent_wav() -> bytes:
    """A real tenth of a second of silence: the player opens what a test gives it, and a
    file FFmpeg can't read leaves its decoder busy when the test ends."""
    import struct
    pcm = b"\0\0" * 1600
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
            + b"data" + struct.pack("<I", len(pcm)) + pcm)


# -- another speaker ------------------------------------------------------------------------

def _heard(ctl, *files):
    from dateacher import paths
    paths.ensure_dir(paths.media_dir())
    for f in files:
        (paths.media_dir() / f).write_bytes(_silent_wav())
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    ctl.conn.execute("UPDATE vocab SET audio=? WHERE id=?", (json.dumps(list(files)), vid))
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id=?",
                            (vid,)).fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item, listen=True))   # heard, then typed
    assert ctl.lesson.mode == "listen"
    return ctl.window


def test_another_speaker_plays_the_next_recording_and_play_the_same(ctl, qtbot, monkeypatch):
    monkeypatch.setattr(ctl, "speech_engine", lambda: None)
    w = _heard(ctl, "kutya1.wav", "kutya2.wav")
    assert w.voice_button.isVisibleTo(w) and w.speaker.isHidden()
    assert ctl.audio.current() == "kutya1.wav"
    qtbot.keyClick(w.answer, Qt.Key.Key_Space,
                   Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert ctl.audio.current() == "kutya2.wav"
    assert w.speaker.text() == "Now: recording 2 of 2" and not w.speaker.isHidden()
    qtbot.keyClick(w.answer, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert ctl.audio.current() == "kutya2.wav"                 # Play: the same speaker
    w._another_speaker()
    assert ctl.audio.current() == "kutya1.wav"                 # no voices: round again
    assert ctl.lesson.replays == 3


def test_one_recording_and_no_voices_says_where_more_come_from(ctl, qtbot, monkeypatch):
    monkeypatch.setattr(ctl, "speech_engine", lambda: None)
    w = _heard(ctl, "kutya1.wav")
    w._another_speaker()
    assert ctl.audio.current() == "kutya1.wav" and "Settings › Audio" in w.speaker.text()


def test_another_speaker_makes_a_voice_not_heard_yet(ctl, qtbot, monkeypatch):
    from dateacher import db, paths
    from dateacher.gui import app as app_module
    tts = app_module.tts_cache
    engine = tts.Engine("piper", ["hu_HU-anna-medium", "hu_HU-imre-medium"])
    monkeypatch.setattr(ctl, "speech_engine", lambda: engine)
    monkeypatch.setattr(tts, "available_voices", lambda e: list(e.voices))
    made = []

    def speak_as(conn, text, e, voice):
        made.append((text, voice))
        name = f"tts/{voice}.wav"
        paths.ensure_dir(paths.media_dir() / "tts")
        (paths.media_dir() / name).write_bytes(_silent_wav())
        conn.execute("INSERT INTO audio_cache(hash, text, voice, path, created_at) "
                     "VALUES(?, ?, ?, ?, ?)", (tts.key(text, voice), text, voice, name,
                                               db.iso(db.now())))
        return name

    monkeypatch.setattr(tts, "speak_as", speak_as)
    w = _heard(ctl, "kutya1.wav")
    w._another_speaker()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Anna"), timeout=5000)
    assert made == [("kutya", "hu_HU-anna-medium")]
    assert w.speaker.text() == "Now: Anna, female (a computer voice)"
    assert ctl.audio.current() == "tts/hu_HU-anna-medium.wav" and w.voice_button.isEnabled()
    w._another_speaker()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Imre"), timeout=5000)
    assert w.speaker.text() == "Now: Imre, male (a computer voice)"
    w._another_speaker()                                    # every voice heard: round
    assert ctl.audio.current() == "kutya1.wav" and w.speaker.text() == "Now: recording 1 of 1"
    # The next time it's asked, the voices made are there at once.
    _heard(ctl, "kutya1.wav")
    w._another_speaker()
    assert ctl.audio.current() == "tts/hu_HU-anna-medium.wav" and len(made) == 2


def test_a_voice_that_fails_or_hangs_gives_the_button_back(ctl, qtbot, monkeypatch):
    from dateacher.gui import app as app_module
    tts = app_module.tts_cache
    engine = tts.Engine("piper", ["hu_HU-imre-medium"])
    monkeypatch.setattr(ctl, "speech_engine", lambda: engine)
    monkeypatch.setattr(tts, "available_voices", lambda e: list(e.voices))

    def broken(*a):
        raise tts.TTSError("Piper or the voice isn't installed")

    monkeypatch.setattr(tts, "speak_as", broken)
    w = _heard(ctl, "kutya1.wav")
    w._another_speaker()
    qtbot.waitUntil(lambda: "No other voice" in w.speaker.text(), timeout=5000)
    assert "isn't installed" in w.speaker.text() and w.voice_button.isEnabled()
    limits = []
    monkeypatch.setattr(app_module, "VOICE_SLACK", 0.05)
    monkeypatch.setattr(tts, "render_limit", lambda engine: limits.append(engine) or 0.0)
    release = __import__("threading").Event()
    monkeypatch.setattr(tts, "speak_as", lambda *a: release.wait(5) and None)
    w._another_speaker()
    assert not w.voice_button.isEnabled() and "Making another voice" in w.speaker.text()
    qtbot.waitUntil(lambda: w.voice_button.isEnabled(), timeout=5000)
    assert "took too long" in w.speaker.text() and limits == ["piper"]   # its own limit
    release.set()


def test_a_new_words_compare_word_comes_after_it_and_is_no_speaker(ctl, qtbot, monkeypatch):
    monkeypatch.setattr(ctl, "speech_engine", lambda: None)
    from dateacher import paths
    paths.ensure_dir(paths.media_dir())
    for f in ("sok.wav", "szia.wav"):
        (paths.media_dir() / f).write_bytes(_silent_wav())
    aside = []
    monkeypatch.setattr(ctl.audio, "play_aside", aside.append)
    lesson = lessons.build(ctl.conn, ctl.conn.execute(
        "SELECT i.id FROM items i JOIN vocab v ON v.id=i.ref_id WHERE v.key='kutya' AND "
        "i.direction='hu_en'").fetchone()[0])
    lesson.mode, lesson.audio, lesson.compare_audio = "new", ["sok.wav"], ["szia.wav"]
    ctl._present(lesson)
    w = ctl.window
    assert ctl.audio.current() == "sok.wav" and not aside       # heard as it opens
    w.replay.emit()
    assert aside == ["szia.wav"]                                # then the one it's mixed with
    w.replay.emit()
    assert aside == ["szia.wav"] and ctl.audio.current() == "sok.wav"   # the word again
    w._another_speaker()                                      # no other speaker of sok
    assert ctl.audio.files == ["sok.wav"] and "Settings › Audio" in w.speaker.text()


def test_k_on_a_grammar_question_marks_its_point_known(ctl, qtbot):
    from dateacher.grammar import course, syllabus
    points = syllabus.load()
    syllabus.sync(ctl.conn, points)
    syllabus.sync_examples(ctl.conn, points)
    course.finish(ctl.conn, "endings_and_vowels")
    item = course.item_for(ctl.conn, "vowel_harmony")
    ctl._present(lessons.build(ctl.conn, item))
    w = ctl.window
    w.answer.setText(ctl.lesson.accepted[0])
    w._enter()
    assert w.known_button.isVisible() and "[K] mark Known" in w.keys.text()
    assert "grammar point" in w.known_button.toolTip()
    assert not w.lesson_button.isVisible()                   # only on the lesson's card
    qtbot.keyClick(w, Qt.Key.Key_K)
    assert course.point_state(ctl.conn, "vowel_harmony") == "known"
    qtbot.keyClick(w, Qt.Key.Key_K)                          # undone
    assert course.point_state(ctl.conn, "vowel_harmony") == "learning"


def _ready_for_grammar(c, words=10):
    from dateacher.grammar import syllabus
    points = syllabus.load()
    syllabus.sync(c.conn, points)
    syllabus.sync_examples(c.conn, points)
    c.cfg.learning.new_words_per_day = 0
    for n in range(words):                      # a first point once ten words are known
        c.conn.execute("INSERT OR IGNORE INTO vocab(key, hu, en, known, created_at, "
                       "updated_at) VALUES(?, ?, 'x', 1, 'x', 'x')", (f"szó{n}", f"szó{n}"))


def test_a_card_says_when_the_next_grammar_lesson_is_due(ctl, qtbot):
    """New grammar used to open by itself in the lessons that pop up. It starts in the
    grammar lessons now, and a card among the usual lessons says when one is due: once a
    day, with a button that opens it."""
    from dateacher.grammar import course
    _ready_for_grammar(ctl)
    assert ctl.show_lesson()
    w = ctl.window
    assert ctl.lesson.mode == lessons.LESSON_CARD and ctl.lesson.display_only
    assert w.prompt.text() == "Grammar lesson 1: Endings, and the vowels they match"
    assert w.instruction.text() == "Time for your first grammar lesson"
    assert "a few pages to read, then questions" in w.result.text()
    assert "tray menu: Grammar lessons" in w.explain.text()
    assert not w.answer.isVisible() and w.answered
    assert w.lesson_button.isVisible() and w.keys.text().startswith("[L] open the lesson")
    assert not w.explain_button.isVisible() and not w.ask_button.isVisible()
    assert "explain" not in w.keys.text() and "[Q]" not in w.keys.text()
    assert not w.flag_button.isEnabled() and not w.known_button.isVisible()
    assert db.get_state(ctl.conn, course.CARD_DAY)
    qtbot.keyClick(w, Qt.Key.Key_L)
    assert not w.isVisible() and ctl.lesson is None
    g = ctl.grammar_window
    assert g.isVisible() and g.list.currentRow() == 0 and g.lesson.number == 1
    g.close()
    # Said for today: the usual lessons carry on, words and all.
    assert ctl._next_lesson() is None or ctl._next_lesson().mode != lessons.LESSON_CARD
    ctl.conn.execute("DELETE FROM state WHERE key=?", (course.CARD_DAY,))
    card = ctl._next_lesson()
    assert card.mode == lessons.LESSON_CARD
    # Snoozed, it isn't owed: tomorrow's card says it again.
    ctl._present(card)
    ctl._snooze()
    assert debt.count(ctl.conn) == 0 and not w.isVisible()


def test_no_lesson_card_without_words_or_with_grammar_turned_off(ctl):
    from dateacher.grammar import course
    _ready_for_grammar(ctl, words=3)
    card = ctl._next_lesson()
    assert card is None or card.mode != lessons.LESSON_CARD      # words come first
    assert not db.get_state(ctl.conn, course.CARD_DAY)
    _ready_for_grammar(ctl)
    ctl.cfg.learning.grammar_ratio = 0.0
    card = ctl._next_lesson()
    assert card is None or card.mode != lessons.LESSON_CARD
    ctl.cfg.learning.grammar_ratio = 0.3
    assert ctl._next_lesson().mode == lessons.LESSON_CARD


def test_the_lesson_card_says_what_is_left_of_a_lesson_taken():
    first = lessons.build_lesson_card(1, "Endings", first=True)
    assert first.prompt == "Grammar lesson 1: Endings" and not first.accepted
    assert first.instruction == "Time for your first grammar lesson"
    later = lessons.build_lesson_card(2, "Verbs")
    assert later.instruction == "Time for your next grammar lesson"
    assert "New grammar comes with the next one" in later.en
    left = lessons.build_lesson_card(2, "Verbs", left=3, total=23)
    assert left.instruction == "A grammar lesson to finish"
    assert left.en.startswith("You have 3 of 23 questions left. Answer them correctly without help")
    assert "choose Remaining questions" in left.en
    assert "For points you've started" in left.en
    one = lessons.build_lesson_card(2, "Verbs", left=1, total=23)
    assert one.en.startswith("You have 1 of 23 questions left. Answer it correctly without help")


def test_words_come_more_often_than_grammar(qapp, tmp_path):
    """Grammar's share of the lessons was 70% by default. It's 30% now, and a profile
    still at the old default is moved, once, and told."""
    from dateacher.gui import app as app_module
    assert config.Config().learning.grammar_ratio == 0.3 == selector.Mix().grammar_ratio
    conn = db.connect()
    cfg = config.Config()
    cfg.learning.grammar_ratio = 0.7
    config.save(cfg)
    c = Controller(qapp, cfg, conn, desktop=Desktop(start_service=False), start_factory=False)
    try:
        assert not db.get_state(conn, app_module.GRAMMAR_SHARE)
        c._grammar_share_note()
        assert c.cfg.learning.grammar_ratio == 0.3
        assert config.load().learning.grammar_ratio == 0.3      # saved
        assert "from 70% to 30%" in c.last_notice and "Settings › Learning" in c.last_notice
        assert db.get_state(conn, app_module.GRAMMAR_SHARE)
    finally:
        close_controller(c)
    # A share someone chose, and a new profile, are left alone and never asked again.
    cfg = config.Config()
    cfg.learning.grammar_ratio = 0.5
    conn = db.connect()
    conn.execute("DELETE FROM state WHERE key=?", (app_module.GRAMMAR_SHARE,))
    c = Controller(qapp, cfg, conn, desktop=Desktop(start_service=False), start_factory=False)
    try:
        assert db.get_state(conn, app_module.GRAMMAR_SHARE)
        assert c.cfg.learning.grammar_ratio == 0.5
    finally:
        close_controller(c)


def test_failed_grammar_share_save_is_retried_on_restart(qapp, monkeypatch):
    from dateacher.gui.app import GRAMMAR_SHARE
    old = config.Config()
    old.learning.grammar_ratio = 0.7
    config.save(old)

    def failed(cfg, **kwargs):
        assert cfg.learning.grammar_ratio == 0.3
        raise OSError("disk full")

    c = Controller(qapp, config.load(), db.connect(), desktop=Desktop(start_service=False),
                   start_factory=False)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(config, "save", failed)
            c._grammar_share_note()
        assert c.cfg.learning.grammar_ratio == config.load().learning.grammar_ratio == 0.7
        assert not db.get_state(c.conn, GRAMMAR_SHARE)
        assert "Couldn't save" in c.last_notice and "try again" in c.last_notice
    finally:
        close_controller(c)
    c = Controller(qapp, config.load(), db.connect(), desktop=Desktop(start_service=False),
                   start_factory=False)
    try:
        c._grammar_share_note()
        assert c.cfg.learning.grammar_ratio == config.load().learning.grammar_ratio == 0.3
        assert db.get_state(c.conn, GRAMMAR_SHARE)
    finally:
        close_controller(c)


@pytest.mark.parametrize("chosen", [45, 70, None])
def test_startup_grammar_share_waits_for_settings(qapp, chosen):
    from dateacher.gui.app import GRAMMAR_SHARE
    old = config.Config()
    old.learning.grammar_ratio = 0.7
    config.save(old)
    c = Controller(qapp, old, db.connect(), desktop=Desktop(start_service=False),
                   start_factory=False)
    try:
        c.show_settings()
        c._grammar_share_note()
        assert not db.get_state(c.conn, GRAMMAR_SHARE)
        assert c.cfg.learning.grammar_ratio == config.load().learning.grammar_ratio == 0.7
        if chosen is None:
            c.settings_dialog.reject()
            assert c.cfg.learning.grammar_ratio == config.load().learning.grammar_ratio == 0.3
            assert "from 70% to 30%" in c.last_notice
        else:
            c.settings_dialog.grammar_ratio.setValue(chosen)
            c.settings_dialog._save()
            c._grammar_share_note()                      # a delayed callback is harmless
            assert c.cfg.learning.grammar_ratio == chosen / 100
            assert config.load().learning.grammar_ratio == chosen / 100
            assert "from 70%" not in c.last_notice
        assert db.get_state(c.conn, GRAMMAR_SHARE)
    finally:
        close_controller(c)


def test_after_switching_to_mai_another_speaker_still_reaches_imre(ctl, qtbot, monkeypatch):
    from dateacher import db, paths
    from dateacher.gui import app as app_module
    tts = app_module.tts_cache
    mai = tts.Engine("nanogpt", ["hu-HU-Bence:MAI-Voice-2.1-Flash"])
    monkeypatch.setattr(ctl, "speech_engine", lambda: mai)
    monkeypatch.setattr(tts.piper, "binary", lambda: paths.media_dir())
    monkeypatch.setattr(tts.piper, "installed_voices", lambda: ["hu_HU-imre-medium"])
    makers = []

    def speak_as(conn, text, e, voice):
        makers.append((e.engine, voice))
        name = f"tts/{voice}.wav"
        paths.ensure_dir(paths.media_dir() / "tts")
        (paths.media_dir() / name).write_bytes(_silent_wav())
        conn.execute("INSERT INTO audio_cache(hash, text, voice, path, created_at) "
                     "VALUES(?, ?, ?, ?, ?)", (tts.key(text, voice), text, voice, name,
                                               db.iso(db.now())))
        return name

    monkeypatch.setattr(tts, "speak_as", speak_as)
    w = _heard(ctl, "kutya1.wav")
    w._another_speaker()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Bence"), timeout=5000)
    w._another_speaker()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Imre"), timeout=5000)
    assert makers == [("nanogpt", "hu-HU-Bence:MAI-Voice-2.1-Flash"),
                      ("piper", "hu_HU-imre-medium")]


def _imre_and_a_key(ctl, monkeypatch, key=True):
    """Piper reads the sentences with Imre alone, and there is (or isn't) a NanoGPT key:
    the voices made are listed in the list returned."""
    from dateacher import db, paths
    from dateacher.gui import app as app_module
    tts = app_module.tts_cache
    imre = tts.Engine("piper", ["hu_HU-imre-medium"])
    monkeypatch.setattr(ctl, "speech_engine", lambda: imre)
    monkeypatch.setattr(app_module.ai_keys, "peek", lambda provider: key)
    monkeypatch.setattr(tts, "available_voices", lambda e: list(e.voices))
    ctl.cfg.tts.nanogpt_voices = ["hu-HU-Lilla:MAI-Voice-2.1-Flash",
                                  "hu-HU-Bence:MAI-Voice-2.1-Flash"]
    made = []

    def speak_as(conn, text, e, voice):
        made.append((e.engine, voice))
        name = f"tts/{voice}.wav"
        paths.ensure_dir(paths.media_dir() / "tts")
        (paths.media_dir() / name).write_bytes(_silent_wav())
        conn.execute("INSERT INTO audio_cache(hash, text, voice, path, created_at) "
                     "VALUES(?, ?, ?, ?, ?)", (tts.key(text, voice), text, voice, name,
                                               db.iso(db.now())))
        return name

    monkeypatch.setattr(tts, "speak_as", speak_as)
    return made


def test_with_a_key_another_speaker_asks_before_making_a_nanogpt_voice(ctl, qtbot,
                                                                         monkeypatch):
    """Imre is the only voice Piper has for it: the next speaker would be one of
    NanoGPT's, paid for with the learner's key, so the lesson asks first."""
    made = _imre_and_a_key(ctl, monkeypatch)
    w = _heard(ctl, "kutya1.wav")
    w._another_speaker()                                     # Piper's own: made at once
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Imre"), timeout=5000)
    w._another_speaker()
    assert w.voice_offer.isVisibleTo(w) and "Lilla" in w.voice_question.text()
    assert "tenth of a cent" in w.voice_question.text() and len(made) == 1  # not yet
    w.voice_yes.click()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Lilla"), timeout=5000)
    assert made[-1] == ("nanogpt", "hu-HU-Lilla:MAI-Voice-2.1-Flash")
    assert w.voice_offer.isHidden()
    w._another_speaker()                                     # Bence next: asked again
    assert w.voice_offer.isVisibleTo(w) and "Bence" in w.voice_question.text()
    w.voice_no.click()                                       # free voices only: round
    assert w.voice_offer.isHidden() and len(made) == 2
    assert ctl.audio.current() == "kutya1.wav"
    w._another_speaker()
    w._another_speaker()
    w._another_speaker()                                     # not asked again on this card
    assert w.voice_offer.isHidden() and len(made) == 2
    assert ctl.cfg.tts.another_voice == "ask"
    # The next card asks again (the voices made already play at once), and a new card
    # puts the question away.
    _heard(ctl, "kutya1.wav")
    w._another_speaker()
    w._another_speaker()
    assert ctl.audio.current() == "tts/hu-HU-Lilla:MAI-Voice-2.1-Flash.wav"
    w._another_speaker()
    assert w.voice_offer.isVisibleTo(w) and "Bence" in w.voice_question.text()
    _heard(ctl, "kutya1.wav")
    assert w.voice_offer.isHidden()


def test_always_makes_nanogpt_voices_without_asking_from_then_on(ctl, qtbot, monkeypatch):
    from dateacher import paths
    made = _imre_and_a_key(ctl, monkeypatch)
    paths.ensure_dir(paths.media_dir() / "tts")
    w = _heard(ctl, "kutya1.wav", "tts/hu_HU-imre-medium.wav")
    ctl.conn.execute("INSERT INTO audio_cache(hash, text, voice, path, created_at) VALUES(?, "
                     "?, ?, ?, '')", ("h", "kutya", "hu_HU-imre-medium",
                                      "tts/hu_HU-imre-medium.wav"))
    w._another_speaker()                                     # Imre's, made already
    w._another_speaker()
    assert w.voice_offer.isVisibleTo(w) and not made
    w.voice_always.click()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Lilla"), timeout=5000)
    assert ctl.cfg.tts.another_voice == "make" == config.load().tts.another_voice
    w._another_speaker()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Bence"), timeout=5000)
    assert w.voice_offer.isHidden() and [v for _, v in made] == [
        "hu-HU-Lilla:MAI-Voice-2.1-Flash", "hu-HU-Bence:MAI-Voice-2.1-Flash"]


@pytest.mark.parametrize("key, choice", [(False, "ask"), (None, "ask"), (True, "free")])
def test_no_key_or_free_voices_only_never_offers_nanogpts(ctl, qtbot, monkeypatch, key,
                                                          choice):
    made = _imre_and_a_key(ctl, monkeypatch, key=key)
    ctl.cfg.tts.another_voice = choice
    w = _heard(ctl, "kutya1.wav")
    w._another_speaker()
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Imre"), timeout=5000)
    w._another_speaker()
    assert w.voice_offer.isHidden() and made == [("piper", "hu_HU-imre-medium")]
    assert ctl.audio.current() == "kutya1.wav"               # round again
    assert not any("NanoGPT" in what for what, _k, _p in ctl._speakers())


def test_the_speaker_menu_says_which_voices_the_key_pays_for(ctl, qtbot, monkeypatch):
    """Chosen from the menu, which says it's paid for, a NanoGPT voice is made at once."""
    made = _imre_and_a_key(ctl, monkeypatch)
    w = _heard(ctl, "kutya1.wav")
    menu = {what: key for what, key, _playing in ctl._speakers()}
    assert "Imre, male (a computer voice), made when chosen" in menu
    lilla = ("Lilla, female (a computer voice), made with your NanoGPT key when chosen "
             "(about a tenth of a cent)")
    assert menu[lilla] == "voice:hu-HU-Lilla:MAI-Voice-2.1-Flash"
    ctl._choose_speaker(menu[lilla])
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Lilla"), timeout=5000)
    assert made == [("nanogpt", "hu-HU-Lilla:MAI-Voice-2.1-Flash")]
    assert w.voice_offer.isHidden()


def test_a_saved_piper_becomes_automatic_once_and_says_so(qapp):
    """Every profile from before saved Piper, chosen or not. Moved to Automatic once
    (NanoGPT's voices with a key), and told where to set Piper back."""
    from dateacher.gui import app as app_module
    old = config.Config()
    old.tts.engine = "piper"
    config.save(old)
    conn = db.connect()
    c = Controller(qapp, config.load(), conn, desktop=Desktop(start_service=False),
                   start_factory=False)
    try:
        assert not db.get_state(conn, app_module.SPEECH_AUTO)
        c._speech_auto_note()
        assert c.cfg.tts.engine == "auto" == config.load().tts.engine
        assert "Automatic" in c.last_notice and "Settings › Audio" in c.last_notice
        assert db.get_state(conn, app_module.SPEECH_AUTO)
        c.last_notice = ""
        c._speech_auto_note()                               # once
        assert c.last_notice == ""
    finally:
        close_controller(c)
    # Chosen again since, Piper stays; another engine is never touched.
    for engine in ("piper", "nanogpt"):
        cfg = config.Config()
        cfg.tts.engine = engine
        config.save(cfg)
        if engine == "nanogpt":
            db.connect().execute("DELETE FROM state WHERE key=?", (app_module.SPEECH_AUTO,))
        c = Controller(qapp, config.load(), db.connect(),
                       desktop=Desktop(start_service=False), start_factory=False)
        try:
            assert db.get_state(c.conn, app_module.SPEECH_AUTO)
            c._speech_auto_note()
            assert c.cfg.tts.engine == engine == config.load().tts.engine
        finally:
            close_controller(c)


def test_speech_switch_waits_for_settings_and_a_failed_save_tries_again(qapp, monkeypatch):
    from dateacher.gui.app import SPEECH_AUTO
    old = config.Config()
    old.tts.engine = "piper"
    config.save(old)
    c = Controller(qapp, config.load(), db.connect(), desktop=Desktop(start_service=False),
                   start_factory=False)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(config, "save", lambda cfg, **kw: (_ for _ in ()).throw(
                OSError("disk full")))
            c._speech_auto_note()
        assert c.cfg.tts.engine == "piper" and not db.get_state(c.conn, SPEECH_AUTO)
        c.show_settings()
        c._speech_auto_note()
        assert c.cfg.tts.engine == "piper"                  # the learner is editing
        c.settings_dialog._save()                           # saved as shown: Piper chosen
        c._speech_auto_note()
        assert c.cfg.tts.engine == "piper" == config.load().tts.engine
        assert db.get_state(c.conn, SPEECH_AUTO)
    finally:
        close_controller(c)


def test_q_asks_about_the_card_with_what_was_typed(ctl, qtbot, monkeypatch):
    from dateacher import ask
    told = []
    monkeypatch.setattr(ask, "ask", lambda model, chat, timeout=0: (
        told.append(chat.context) or "Because.", "m"))
    ctl.cfg.ai.explainer = "nanogpt:some/model"
    _recall_lesson(ctl, qtbot)
    w = ctl.window
    w.answer.setText("kutya")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.ask_button.isVisible() and "[Q] ask" in w.keys.text()
    qtbot.keyClick(w, Qt.Key.Key_Q)
    a = ctl.ask_window
    assert a is not None and a.isVisible() and "kutya" in a.about.text()
    a.input.setText("Why?")
    a.send()
    qtbot.waitUntil(lambda: "Because." in a.talk.toPlainText(), timeout=3000)
    assert "The learner typed: kutya" in told[0] and "The answer: kutya" in told[0]
    a.close()


def test_text_can_be_selected_and_typing_still_answers(ctl, qtbot):
    _recall_lesson(ctl, qtbot)
    w = ctl.window
    qtbot.waitExposed(w)
    for label in (w.prompt, w.instruction, w.result, w.explain, w.deep):
        assert label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    w.prompt.setFocus()                              # clicked to select the prompt
    qtbot.keyClicks(w.prompt, "ku")
    assert w.answer.text() == "ku"                  # typed into the answer, not lost


def test_a_lists_rows_copy_as_plain_text(qapp, qtbot):
    from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem

    from dateacher.gui.course_window import BLOCK
    view = QListWidget()
    qtbot.addWidget(view)
    view.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
    for html_, text in (("<b>Teacher</b>: Szia!", ""), ("", "plain row")):
        item = QListWidgetItem(text)
        if html_:
            item.setData(BLOCK, html_)
        view.addItem(item)
    view.show()
    view.selectAll()
    from PySide6.QtGui import QKeySequence
    copy = next(a for a in view.actions() if a.text() == "Copy")   # its menu, and Ctrl+C
    assert copy.shortcut() == QKeySequence(QKeySequence.StandardKey.Copy)
    copy.trigger()
    assert QApplication.clipboard().text() == "Teacher: Szia!\nplain row"


def test_any_speaker_can_be_chosen_and_play_repeats_it(ctl, qtbot, monkeypatch):
    from dateacher import db, paths
    from dateacher.gui import app as app_module
    tts = app_module.tts_cache
    engine = tts.Engine("piper", ["hu_HU-imre-medium", "hu_HU-anna-medium"])
    monkeypatch.setattr(ctl, "speech_engine", lambda: engine)
    monkeypatch.setattr(tts, "available_voices", lambda e: list(e.voices))
    # Observe the file sent for playback on each click, including a replay that
    # leaves the selected name unchanged. No native decoder is needed for the menu.
    played = []
    monkeypatch.setattr(ctl.audio, "_start", played.append)
    made = []

    def speak_as(conn, text, e, voice):
        made.append(voice)
        name = f"tts/{voice}.wav"
        paths.ensure_dir(paths.media_dir() / "tts")
        (paths.media_dir() / name).write_bytes(_silent_wav())
        conn.execute("INSERT INTO audio_cache(hash, text, voice, path, created_at) "
                     "VALUES(?, ?, ?, ?, ?)", (tts.key(text, voice), text, voice, name,
                                               db.iso(db.now())))
        return name

    monkeypatch.setattr(tts, "speak_as", speak_as)
    speak_as(ctl.conn, "kutya", engine, "hu_HU-imre-medium")      # made on an earlier day
    made.clear()
    w = _heard(ctl, "kutya1.wav", "kutya2.wav")
    assert ctl._speakers() == [
        ("Recording 1", "kutya1.wav", True), ("Recording 2", "kutya2.wav", False),
        ("Imre, male (a computer voice)", "tts/hu_HU-imre-medium.wav", False),
        ("Anna, female (a computer voice), made when chosen", "voice:hu_HU-anna-medium",
         False)]
    w._fill_speakers()                                     # the menu, as it opens
    texts = [a.text() for a in w.voice_menu.actions() if a.text()]
    assert texts[0].startswith("Next speaker") and "Recording 2" in texts
    next(a for a in w.voice_menu.actions() if a.text() == "Recording 2").trigger()
    assert ctl.audio.current() == "kutya2.wav" and w.speaker.text() == "Now: recording 2 of 2"
    w.speaker_chosen.emit("tts/hu_HU-imre-medium.wav")      # one made before: at once
    assert ctl.audio.current() == "tts/hu_HU-imre-medium.wav" and not made
    qtbot.keyClick(w.answer, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert ctl.audio.current() == "tts/hu_HU-imre-medium.wav"   # Play: the one chosen
    w.speaker_chosen.emit("kutya1.wav")                     # back to the first
    assert ctl.audio.current() == "kutya1.wav"
    w.speaker_chosen.emit("voice:hu_HU-anna-medium")        # made when chosen
    qtbot.waitUntil(lambda: w.speaker.text().startswith("Now: Anna"), timeout=5000)
    assert made == ["hu_HU-anna-medium"]
    assert played == ["kutya1.wav", "kutya2.wav", "tts/hu_HU-imre-medium.wav",
                      "tts/hu_HU-imre-medium.wav", "kutya1.wav", "tts/hu_HU-anna-medium.wav"]
    assert ("Anna, female (a computer voice)", "tts/hu_HU-anna-medium.wav", True) in \
        ctl._speakers()


def test_a_new_word_is_heard_as_its_card_opens(ctl, qtbot, monkeypatch):
    """Like a new sentence: heard before it's typed, without pressing Play."""
    monkeypatch.setattr(ctl, "speech_engine", lambda: None)
    from dateacher import paths
    paths.ensure_dir(paths.media_dir())
    (paths.media_dir() / "kutya.wav").write_bytes(_silent_wav())
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    ctl.conn.execute("UPDATE vocab SET audio=? WHERE id=?", (json.dumps(["kutya.wav"]), vid))
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id=?",
                            (vid,)).fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item, new=True))
    assert ctl.lesson.mode == "new" and ctl.audio.current() == "kutya.wav"
    assert ctl.audio.index == 0                             # played, not just loaded


def test_the_upgrade_says_once_what_it_took_off(ctl):
    from dateacher import db
    db.set_state(ctl.conn, db.UPGRADE_NOTE, json.dumps({"recordings": 2, "pictures": 185}))
    ctl._upgrade_note()
    assert "2 recordings and 185 pictures" in ctl.last_notice
    assert "Import from this folder" in ctl.last_notice
    ctl.last_notice = ""
    ctl._upgrade_note()
    assert ctl.last_notice == ""                       # once


def test_a_fresh_start_says_once_where_the_old_word_list_is(ctl):
    from dateacher import db
    db.set_state(ctl.conn, db.FRESH_NOTE, "/home/you/backups/before-separate-decks/old.db")
    ctl._fresh_note()
    assert "tracks each source deck separately" in ctl.last_notice
    assert "/home/you/backups/before-separate-decks/old.db" in ctl.last_notice
    ctl.last_notice = ""
    ctl._fresh_note()
    assert ctl.last_notice == ""                       # once


def test_an_understandable_answer_is_yellow_and_comes_back_sooner(ctl, qtbot, monkeypatch):
    from dateacher.grammar.grader import Verdict
    from dateacher.gui import app as app_module
    monkeypatch.setattr(app_module.ai_grader, "grade", lambda *a, **k: Verdict(
        "understood", "kutyát, with the -t: Látom a kutyát.", False, "m", 0.1))
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='en_hu' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    ctl.window.answer.setText("kutyaa")
    ctl.window._enter()
    qtbot.waitUntil(lambda: ctl.window.answered, timeout=5000)
    w = ctl.window
    assert w.result.text().count("Understandable — better: kutya") == 1
    assert w.result.property("grade") == "accent"                  # yellow, not red
    assert "Látom a kutyát" in w.explain.text()
    assert ctl.conn.execute("SELECT result, rating FROM reviews").fetchone()[:] == (
        "understood", 2)                                           # Hard
    assert "kutyaa" not in lessons.build(ctl.conn, item).accepted  # never kept as right


def test_the_menu_offers_only_what_has_something_in_it(ctl):
    """No course imported, no phrase: Stories and dialogues and Learn a useful phrase
    aren't in the menu. They come as soon as there is something, when the menu opens."""
    menu = ctl.tray.contextMenu()
    menu.aboutToShow.emit()
    assert not ctl.courses_action.isVisible() and not ctl.phrase_action.isVisible()
    assert ctl.courses_action in menu.actions()          # hidden, not gone
    ctl.conn.execute("INSERT INTO texts(key, course, kind, title, ord, imported_at) "
                     "VALUES ('c/1', 'A course', 'story', 'One', 1, '2026-01-01')")
    ctl.conn.execute("UPDATE vocab SET kind='phrase' WHERE key='mert'")
    menu.aboutToShow.emit()
    assert ctl.courses_action.isVisible() and ctl.phrase_action.isVisible()
    ctl.conn.execute("UPDATE vocab SET known=1 WHERE kind='phrase'")      # all known
    menu.aboutToShow.emit()
    assert ctl.courses_action.isVisible() and not ctl.phrase_action.isVisible()


def test_a_long_import_result_is_in_sight(qapp, qtbot):
    """The form scrolls (a small screen at a large size); a result that makes it longer
    grows the window where the screen has room, and is scrolled into sight."""
    d = ImportDialog(config.Config())
    qtbot.addWidget(d)
    d.show()
    qtbot.waitExposed(d)
    before = d.height()
    d._say("Imported. " + "A long line about what was imported and what wasn't. " * 30,
           "correct")
    qtbot.waitUntil(lambda: not d.result.visibleRegion().isEmpty(), timeout=3000)
    assert d.height() >= before
    assert d.height() <= d.screen().availableGeometry().height()


def test_welcome_explains_both_tray_clicks_and_what_works_without_a_key(ctl):
    from PySide6.QtWidgets import QLabel
    ctl.show_welcome()
    w = ctl.welcome
    left, right, offline = w.overview.text().splitlines()
    assert "Left-click the tray icon to start a lesson" in left
    assert "Right-click it for targeted practice (grammar, verb endings" in right
    assert "Settings" in right
    assert "without AI" in offline
    assert "grammar lessons" in offline and "café conversation" in offline
    assert any("API key" in label.text() and "charges" in label.text()
               for label in w.findChildren(QLabel))
    w.close()


def test_welcome_on_a_narrow_screen_without_a_tray(ctl, qtbot):
    ctl.show_main_window()
    ctl.show_welcome()
    w = ctl.welcome
    w.resize(450, 435)
    qtbot.waitExposed(w)
    overview = w.overview.text()
    assert "Lesson now" in overview and "main window" in overview
    assert "menu" in overview and "Settings" in overview
    assert "tray icon" not in overview and "-click" not in overview
    area = w.pages.currentWidget()
    qtbot.waitUntil(lambda: w.key.width() >= w.key.fontMetrics().horizontalAdvance(
        w.key.placeholderText()) + 24)
    assert area.horizontalScrollBar().maximum() == 0
    assert area.verticalScrollBar().maximum() > 0
    assert w.done_button.isVisible() and w.lesson.isVisible()
    w.close()
    ctl.main_window.hide()


def test_sound_underlining_skips_letters_that_belong_to_another_sound(ctl):
    w = ctl.window
    w._set_prompt("Szívesen!", ["s"])
    assert w.prompt.text() == "Szíve<u>s</u>en!"
    w._set_prompt("Szívesen! <&>", ["sz", "s"])
    assert w.prompt.text() == "<u>Sz</u>íve<u>s</u>en! &lt;&amp;&gt;"
    w._set_prompt("busszal", ["sz"])
    assert w.prompt.text() == "bu<u>ssz</u>al"


def test_the_app_says_once_what_retiring_add_ons_took_out(ctl):
    import json

    from dateacher import db, decks
    db.set_state(ctl.conn, decks.RETIRED_NOTE, json.dumps({
        "addons": ["MagyarOK A1+ & A2+ (with audio)"], "words": 9, "lost": 4, "texts": 0,
        "backup": "/b/x.db"}))
    ctl._retired_note()
    assert ctl.last_notice.startswith("MagyarOK A1+ & A2+ (with audio) is no longer used")
    assert "its own, more detailed cards" in ctl.last_notice
    assert "4 words only they had" in ctl.last_notice and "/b/x.db" in ctl.last_notice
    ctl.last_notice = ""
    ctl._retired_note()
    assert ctl.last_notice == ""


def test_shared_words_notice_is_shown_once(ctl):
    from dateacher import db, shared
    db.set_state(ctl.conn, shared.NOTICE, "7")
    ctl._shared_note()
    assert "7 repeated entries" in ctl.last_notice and "backups" in ctl.last_notice
    ctl.last_notice = ""
    ctl._shared_note()
    assert ctl.last_notice == ""
    db.set_state(ctl.conn, shared.NOTICE, "1")
    ctl._shared_note()
    assert "1 repeated entry now shares a card" in ctl.last_notice


def test_grammar_lessons_from_the_menu_opens_the_next_lesson_not_the_one_done(ctl):
    """It reopened on the lesson last looked at: the finished one, "Take it again"."""
    from dateacher.grammar import course
    _ready_for_grammar(ctl)
    ctl.show_grammar()
    g = ctl.grammar_window
    assert g.list.currentRow() == 0
    first = course.load()[0]
    for item, eid in course.practice(ctl.conn, first):
        lesson = lessons.build(ctl.conn, item, exercise_id=eid)
        lesson.shown_at, lesson.rule_rest, lesson.reminder = db.now(), "", ""
        lessons.record(ctl.conn, lesson, lesson.accepted[0], ctl.scheduler)
    ctl.show_grammar()                               # still open: it stays put
    assert g.list.currentRow() == 0
    g.close()
    ctl.show_grammar()
    assert g.isVisible() and g.list.currentRow() == 1 and g.lesson.number == 2
    g.close()


def test_a_lot_of_reviews_waiting_is_said_once_a_day_with_what_to_do(ctl, tmp_path):
    """More than a day's worth of reviews due: a line under the lesson says so, and that
    Next catches up. Once a day, and not at all while the learner keeps up."""
    notes = [easy(100 + n, f"szó{n}", f"word {n}") for n in range(30)]
    importer.import_notes(ctl.conn, notes, NoMedia(), tmp_path / "data" / "dateacher" / "media")
    ctl.cfg.learning.phrase_of_the_day = False
    ctl.cfg.learning.grammar_ratio = 0.0                 # words only: no grammar lesson's card
    state = srs.introduce(db.now()).to_json()
    items = [r[0] for r in ctl.conn.execute(
        "SELECT id FROM items WHERE kind='vocab' AND direction='hu_en' ORDER BY id")]

    def due(n):
        ctl.conn.execute("UPDATE items SET fsrs_state=NULL, due_at=NULL")
        ctl.conn.executemany("UPDATE items SET fsrs_state=?, due_at=? WHERE id=?",
                             [(state, "2020-01-01T00:00:00+00:00", i) for i in items[:n]])

    def answer_one():
        assert ctl.show_lesson()
        ctl.window.answer.setText(ctl.lesson.answer_first)
        ctl.window._enter()
        assert ctl.window.answered

    due(10)
    answer_one()
    assert not ctl.window.catch_up.isVisible() and ctl.window.catch_up.text() == ""
    ctl._close_lesson()
    due(25)
    answer_one()
    said = ctl.window.catch_up.text()
    assert ctl.window.catch_up.isVisible() and ctl.window.catch_up.wordWrap()
    waiting = selector.reviews_waiting(ctl.conn, db.now())
    assert waiting > 20
    assert said.startswith(f"You have {waiting} reviews waiting, more than a day's worth.")
    assert "Press Next (N) a few times to catch up" in said and "New words slow down" in said
    ctl.window._next()                                   # said for today: the next card is plain
    assert ctl.window.isVisible() and not ctl.window.catch_up.isVisible()
    ctl.window.answer.setText(ctl.lesson.answer_first)
    ctl.window._enter()
    assert not ctl.window.catch_up.isVisible()
    ctl.conn.execute("DELETE FROM state WHERE key='reviews_waiting_day'")     # another day
    ctl.window._next()
    ctl.window.answer.setText(ctl.lesson.answer_first)
    ctl.window._enter()
    assert ctl.window.catch_up.isVisible()


def test_next_says_when_only_practice_of_cards_met_is_left(ctl):
    ctl.cfg.learning.grammar_ratio = 0.0                 # words only: no grammar lesson's card
    ctl.cfg.learning.new_words_per_day = 1
    line = ctl.window.catch_up

    def answer():
        ctl.window.answer.setText(ctl.lesson.answer_first)
        ctl.window._enter()
        assert ctl.window.answered

    assert ctl.show_lesson() and ctl.lesson.mode == "new"
    answer()
    assert not line.isVisible()                          # its recall is due straight away
    ctl.window._next()
    assert ctl.lesson.mode != "new"
    answer()
    said = line.text()
    assert line.isVisible() and line.wordWrap()
    assert said.startswith("You've met today's new word, and nothing is due now: Next "
                           "brings back cards you've already met, ahead of their time")
    assert "The next review is due at " in said or "due tomorrow" in said
    assert said.endswith("raise New words in Settings › Learning.")
    ctl.window._next()                                   # said for today
    answer()
    assert not line.isVisible()
    ctl.conn.execute("DELETE FROM state WHERE key='practice_only_day'")   # another day
    ctl.cfg.learning.new_words_per_day = 5                # new words left: nothing to say
    ctl.window._next()
    answer()
    assert not line.isVisible()


def test_practice_only_needs_nothing_due_and_no_new_words_left(conn, tmp_path):
    importer.import_notes(conn, [core100(1, "kutya", "dog")], NoMedia(), tmp_path / "media")
    now = db.now()
    mix = selector.Mix(new_words_per_day=1)
    assert not selector.practice_only(conn, now, mix) and selector.next_due(conn) is None
    item = conn.execute("SELECT id FROM items WHERE kind='vocab' AND direction='hu_en'"
                        ).fetchone()[0]
    lesson = lessons.build(conn, item, new=True)
    lesson.shown_at = now
    lessons.record(conn, lesson, lesson.answer_first, srs.make_scheduler(fuzz=False), now)
    assert not selector.practice_only(conn, now, mix)    # the other way round is due now
    conn.execute("UPDATE items SET due_at=? WHERE kind='vocab'",
                 (db.iso(now + timedelta(hours=2)),))
    assert selector.practice_only(conn, now, mix)
    assert selector.next_due(conn) == (now + timedelta(hours=2)).replace(microsecond=0)
    assert not selector.practice_only(conn, now, selector.Mix(new_words_per_day=2))


def test_practice_message_waits_for_new_material_and_an_actual_review(ctl, tmp_path):
    from dateacher import paths
    from dateacher.courses import store
    from dateacher.grammar import course as grammar
    from test_course_flow import course

    _ready_for_grammar(ctl)
    now = db.now()
    mix = ctl._mix()
    assert not selector.practice_only(ctl.conn, now, mix)  # zero new words, no cards met
    ctl.conn.execute("UPDATE items SET fsrs_state=?, due_at=? WHERE kind='vocab'",
                     (srs.introduce(now).to_json(), db.iso(now + timedelta(hours=2))))
    assert not ctl._practice_only()                       # lesson 1's card is next
    assert not db.get_state(ctl.conn, grammar.CARD_DAY)
    assert ctl._next_lesson().mode == lessons.LESSON_CARD
    assert selector.practice_only(ctl.conn, now, mix)

    store.save(ctl.conn, course(tmp_path), paths.media_dir())
    ctl.conn.execute("UPDATE texts SET coverage=1")
    assert not ctl._practice_only()                       # new sentences still available
    sentence = ctl._next_lesson()
    assert sentence.mode == "read"
    ctl.cfg.learning.new_sentences_per_day = 0
    ctl._present(sentence)
    assert not ctl.window.catch_up.isVisible()           # still to record on Next
    assert ctl._practice_only()                          # the daily notice wasn't spent


def test_a_new_grammar_question_can_follow_the_last_new_word(ctl):
    _ready_for_grammar(ctl, words=0)
    now = db.now()
    ctl.conn.execute("UPDATE items SET fsrs_state=?, due_at=? WHERE kind='vocab'",
                     (srs.introduce(now).to_json(), db.iso(now + timedelta(hours=2))))
    for greeting in ("szia", "jó napot"):
        ctl.conn.execute("INSERT INTO vocab(key, hu, en, known, created_at, updated_at) "
                         "VALUES(?, ?, 'hello', 1, 'x', 'x')", (greeting, greeting))
    assert not ctl._practice_only()
    assert ctl._next_lesson().point == "polite_or_informal"


def test_muting_the_letter_names_is_remembered(ctl):
    ctl.show_alphabet()
    w = ctl.alphabet_window
    assert not w.muted
    w.mute_button.click()
    assert db.get_state(ctl.conn, "alphabet_muted") == "1"
    w.close()
    ctl.alphabet_window = None                        # as on the next start
    ctl.show_alphabet()
    assert ctl.alphabet_window.muted
    ctl.alphabet_window.mute_button.click()
    assert db.get_state(ctl.conn, "alphabet_muted") == "0"
    ctl.alphabet_window.close()


def test_the_welcome_fits_its_window_without_scrolling(ctl, qtbot):
    """A longer line about the menu pushed its last sentence under the window's edge."""
    ctl.show_welcome()
    w = ctl.welcome
    qtbot.waitExposed(w)
    qtbot.wait(50)
    assert not w.pages.currentWidget().verticalScrollBar().isVisible()
    w.close()
