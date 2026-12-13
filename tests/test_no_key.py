# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Without an AI key, nothing that needs one is asked for, and the app says where AI is
set up instead of failing at every miss."""
import pytest

from dateacher import lessons
from test_gui import ctl  # noqa: F401 - the lesson controller fixture


@pytest.fixture
def no_keys(monkeypatch):
    from dateacher.ai import roles
    from dateacher.gui import app as app_module
    monkeypatch.setattr(app_module.ai_keys, "peek", lambda provider: False)
    monkeypatch.setattr(roles, "key_state", lambda provider: False)


def _kutya(ctl):  # noqa: F811
    item = ctl.conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                            "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    return lessons.build(ctl.conn, item)


def test_a_miss_is_simply_a_miss_with_no_grader_key(ctl, no_keys, monkeypatch):  # noqa: F811
    from dateacher.gui import app as app_module
    asked = []
    monkeypatch.setattr(app_module.ai_grader, "grade", lambda *a, **k: asked.append(1))
    ctl._present(_kutya(ctl))
    ctl.window.answer.setText("hound")
    ctl.window._enter()
    assert ctl.window.answered and ctl.window.result.property("grade") == "wrong"
    assert ctl.window.waiting != "self_mark" and not asked


def test_a_story_without_an_answer_key_can_be_checked_offline(ctl, no_keys, tmp_path):  # noqa: F811
    from dateacher import paths
    from dateacher.courses import store
    from test_course_flow import course
    with ctl.conn:
        store.save(ctl.conn, course(tmp_path), paths.media_dir())
    ctl.conn.execute("UPDATE questions SET answer_hu=''")
    item = ctl.conn.execute("SELECT id FROM items WHERE kind='question'").fetchone()[0]
    ctl._present(lessons.build(ctl.conn, item))
    w = ctl.window
    assert w.rule_area.isHidden() and "[Tab]" not in w.keys.text()
    w.answer.setText("A kórházban.")
    w._enter()
    assert w.waiting == "self_mark" and w.result.isVisible() and "Expected" not in w.result.text()
    assert w.rule_area.isVisible() and "Az orvos a kórházban dolgozik." in w.rule.text()
    assert not ctl.conn.execute("SELECT 1 FROM reviews").fetchone()
    w.mark_yes.click()
    assert ctl.conn.execute("SELECT result, grader_model FROM reviews").fetchone()[:] == (
        "correct", "self")


def test_i_dont_know_shows_the_answer_without_asking_the_ai(ctl, no_keys,  # noqa: F811
                                                            monkeypatch):
    from dateacher import explain
    asked = []
    monkeypatch.setattr(explain, "ask", lambda *a, **k: asked.append(1))
    ctl._present(_kutya(ctl))
    ctl._dont_know()
    assert ctl.window.answered and not asked
    ctl._explain()                                  # asked for: says what it needs
    assert not asked and "need an AI key" in ctl.window.deep.text()


def test_a_grader_without_a_key_after_all_finishes_as_typed(ctl, monkeypatch):  # noqa: F811
    from dateacher.ai.client import NoKey
    from dateacher.gui import app as app_module

    def no_key(*a, **k):
        raise NoKey("no API key for Anthropic (Settings › AI)")
    monkeypatch.setattr(app_module.ai_grader, "grade", no_key)
    ctl._present(_kutya(ctl))
    ctl.window.answer.setText("hound")
    ctl.window._enter()
    ctl._graded(ctl.grade_serial, NoKey("no API key"))
    assert ctl.window.answered and ctl.window.result.property("grade") == "wrong"


def test_the_tray_menu_says_what_holds_grammar_back(ctl, no_keys):  # noqa: F811
    ctl._update_tooltip()
    assert ctl.ai_action.isVisible() and "needs an AI key" in ctl.ai_action.text()
    import types
    ctl.factory = types.SimpleNamespace(stopped=lambda: True)
    try:
        ctl._update_tooltip()
        assert "paused until tomorrow" in ctl.ai_action.text()
    finally:
        ctl.factory = None


def test_conversation_practice_says_up_front_that_it_needs_a_key(conn, qtbot, no_keys,
                                                                 monkeypatch):
    from dateacher import config, conversation
    from dateacher.gui import conversation_window as cw
    monkeypatch.setattr(cw.ai_keys, "peek", lambda provider: False)
    monkeypatch.setattr(cw.Recorder, "available", staticmethod(lambda: True))
    turns = []
    monkeypatch.setattr(conversation, "take_turn", lambda *a, **k: turns.append(1))
    w = cw.ConversationWindow(conn, lambda: config.Config(), lambda: None)
    qtbot.addWidget(w)
    w.show()
    assert w.start_button.isEnabled()               # the scripted scene needs no key
    w.scenarios.setCurrentRow(len(cw.SCRIPTS))      # one the AI plays
    assert w.needs_key.isVisible() and not w.start_button.isEnabled()
    w.start()
    assert w.pages.currentIndex() == 0 and not turns
    w._update_mics()                                # as the talk page does
    assert not w.speak_button.isEnabled() and "NanoGPT key" in w.speak_button.toolTip()
