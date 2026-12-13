# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import threading

import pytest
from PySide6.QtCore import Qt

from dateacher import config, db
from dateacher.grammar.verb_practice import Progress
from dateacher.grammar.verbs import NONE, PEOPLE
from dateacher.gui import verb_audio
from dateacher.gui.verb_window import DRILL, HOME, SUMMARY, VerbWindow
from dateacher.tts.cache import Engine
from test_gui import _silent_wav


@pytest.fixture
def window(conn, qtbot):
    w = VerbWindow(conn, config.Config, lambda: None,
                   lambda key, value: db.set_state(conn, key, value), lambda *_: None)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    return w


def test_a_whole_round_and_back(window, qtbot, conn):
    w = window
    assert "tanul" in w.preview.text()
    w.start_button.click()
    assert w.stack.currentIndex() == DRILL
    for _ in range(10):
        q = w.q
        if q.choices:
            next(b for b in w.choices if b.isVisible() and q.correct(b.text())).click()
        else:
            w.answer.setText(q.form.word)
            qtbot.keyClick(w.answer, Qt.Key.Key_Return)
        assert w.answered and "Correct" in w.result.text()
        qtbot.keyClick(w.next, Qt.Key.Key_Return)
    assert w.stack.currentIndex() == SUMMARY
    assert w.score.text().startswith("10 of 10")
    assert Progress.load(conn).done == [1]
    w.back.click()
    assert w.stack.currentIndex() == HOME
    assert "You and he/she" in w.title.text()


def test_no_ending_and_help(window, conn):
    w = window
    w.mode.setCurrentIndex(w.mode.findData("stage"))
    w.stage.setCurrentIndex(1)
    w.person.setCurrentIndex(3)
    w.exercise.setCurrentIndex(w.exercise.findData("type"))
    w.start()
    assert w.none.isVisible() and w.q.form.ending == NONE
    w.hint.click()
    assert w.help_table.isVisible()
    w.hint.click()
    w.none.click()
    assert "Correct with help" in w.result.text()
    assert Progress.load(conn).weak()
    w.stop_button.click()
    assert w.review.isVisible()
    w.review.click()
    assert "No new" in w.review_note.text()


def test_mode_switches_and_clock(window):
    w = window
    w.mode.setCurrentIndex(w.mode.findData("weak"))
    assert not w.start_button.isEnabled()
    w.mode.setCurrentIndex(w.mode.findData("verb"))
    w.verb.setCurrentText("wrong")
    assert not w.start_button.isEnabled()
    w.verb.setCurrentText("ül")
    w.length.setCurrentIndex(w.length.findData(-1))
    w.start_button.click()
    assert w.clock.isActive() and w.q.form.base == "ül"
    w.check("<b>abc</b>")
    assert "&lt;b&gt;" in w.result.text()
    w.clock.timeout.emit()
    assert not w.clock.isActive() and w.stack.currentIndex() == SUMMARY
    w.back.click()
    w.mode.setCurrentIndex(w.mode.findData("test"))
    w.start_button.click()
    assert w.hint.isHidden() and w.q.typed
    w.close()
    assert not w.clock.isActive()


def test_listening_without_speech_shows_word(window):
    w = window
    w.mode.setCurrentIndex(w.mode.findData("stage"))
    w.exercise.setCurrentIndex(w.exercise.findData("listen"))
    w.start()
    assert "Audio" in w.status.text()
    assert w.q.form.word in w.prompt.text()
    w.check(PEOPLE[w.q.form.person])
    assert w.session.right == 1


def test_speech_cache_and_cancellation(window, qtbot, monkeypatch):
    w = window
    w.audio.engine = lambda: Engine("piper", ["voice"])
    started = threading.Event()
    release = threading.Event()

    def render(text, engine):
        if text == "ül":
            started.set()
            assert release.wait(5)
        return _silent_wav()

    monkeypatch.setattr(verb_audio, "render", render)
    w.audio.say("ül")
    qtbot.waitUntil(started.is_set)
    w.audio.cancel()
    with qtbot.waitSignal(w.audio.ready):
        release.set()
    assert not w.audio.sounds
    w.audio.say("ülök")
    qtbot.waitUntil(lambda: bool(w.audio.sounds))
    assert w.audio.buffer.isOpen()
    w.audio.say("ülök")
    assert w.audio.waiting is None
    w.close()
    assert not w.audio.buffer.isOpen()


def test_ai_sentence_can_be_cancelled_and_never_changes_the_answer(window, qtbot, monkeypatch):
    from dateacher.ai import keys
    from dateacher.grammar import verb_sentences

    w = window
    monkeypatch.setattr(keys, "peek", lambda provider: True)
    release = threading.Event()

    def writer(path, cfg, f, trouble, stop):
        assert release.wait(5)
        return verb_sentences.Sentence("Most ___.", "Now.", f"Most {f.word}.", True)

    monkeypatch.setattr(verb_sentences, "write", writer)
    w.mode.setCurrentIndex(w.mode.findData("stage"))
    w.exercise.setCurrentIndex(w.exercise.findData("type"))
    w.start()
    original = w.prompt.text()
    w.fresh.click()
    assert w.request is not None
    w.fresh.click()
    with qtbot.waitSignal(w.sentence_ready):
        release.set()
    assert w.prompt.text() == original and w.request is None
    with qtbot.waitSignal(w.sentence_ready):
        w.fresh.click()
    assert w.prompt.text().startswith("Most ")
    w.check(w.q.form.word)
    assert w.session.right == 1 and "Most" in w.result.text()


def test_long_reports_are_paged_and_switching_modes_resets_the_page(window):
    w = window
    w.mode.setCurrentIndex(w.mode.findData("stage"))
    w.stage.setCurrentIndex(16)
    assert w.next_page.isVisible() and not w.previous_page.isEnabled()
    first = w.progress_label.text()
    w.next_page.click()
    assert w.progress_label.text() != first
    w.previous_page.click()
    assert w.progress_label.text() == first
    w.stage.setCurrentIndex(0)
    assert w.next_page.isHidden()
