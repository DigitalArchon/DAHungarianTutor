# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The windows' looks and manners, driven offscreen: text shown as text, Settings,
the keyboard, the wording."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from conftest import close_controller, core100, easy, magyarok
from dateacher import config, db, lessons
from dateacher.anki import importer
from dateacher.gui import theme
from dateacher.gui.app import Controller
from dateacher.gui.desktop import Desktop


class NoMedia:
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
    cfg.learning.phrase_of_the_day = False
    c = Controller(qapp, cfg, conn, desktop=Desktop(start_service=False),
                   start_factory=False)
    yield c
    close_controller(c)


def _item(conn, key: str, direction: str) -> int:
    return conn.execute("SELECT id FROM items WHERE direction=? AND ref_id="
                        "(SELECT id FROM vocab WHERE key=?)", (direction, key)).fetchone()[0]


# -- text from decks, models and files is text ------------------------------------

def test_a_deck_s_markup_is_shown_as_text_not_drawn(ctl, qtbot):
    ctl.conn.execute("UPDATE vocab SET en='<img height=100000> <b>dog</b>' WHERE key='kutya'")
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "en_hu")))
    w = ctl.window
    qtbot.waitExposed(w)
    assert w.prompt.text() == "<img height=100000> <b>dog</b>"
    assert w.prompt.textFormat() == Qt.TextFormat.PlainText
    assert w.height() < 1000                      # the picture tag wasn't drawn
    w.tag.setToolTip("<b>not bold</b>")
    assert "&lt;b&gt;" in w.tag.toolTip()          # a tooltip shows the characters too


def test_a_label_made_rich_on_purpose_stays_rich(qapp, qtbot):
    label = QLabel("<b>bold</b>")
    label.setTextFormat(Qt.TextFormat.RichText)
    plain = QLabel("<b>shown as it is</b>")
    for w in (label, plain):
        qtbot.addWidget(w)
        w.show()
    assert label.textFormat() == Qt.TextFormat.RichText
    assert plain.textFormat() == Qt.TextFormat.PlainText


# -- controls that look like what they are; contrast ------------------------

def _contrast(a: str, b: str) -> float:
    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    def lum(h: str) -> float:
        r, g, b_ = (linear(int(h[i:i + 2], 16) / 255) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("name", sorted(theme.THEMES))
def test_every_theme_reads_well(name):
    t = theme.THEMES[name]
    assert t.keys() == theme.DARK.keys()
    for ground in ("window", "panel", "field"):
        for text in ("text", "text_dim", "text_hint", "text_placeholder"):
            assert _contrast(t[text], t[ground]) >= 4.5, (text, ground)
        for outline in ("control_border", "button_border", "indicator_border"):
            assert _contrast(t[outline], t[ground]) >= 3, (outline, ground)
    assert _contrast(t["text_disabled"], t["button_disabled"]) >= 4.5
    assert _contrast(t["text_dim"], t["button"]) >= 4.5             # "I don't know"
    assert _contrast(t["primary_text"], t["primary"]) >= 4.5
    assert _contrast(t["badge_few_text"], t["badge_few"]) >= 4.5
    assert _contrast(t["badge_many_text"], t["badge_many"]) >= 4.5


@pytest.mark.parametrize("name", sorted(theme.THEMES))
def test_ticks_and_arrows_are_drawn_in_the_theme_s_colours(name):
    sheet = theme.stylesheet(name)
    assert "@" not in sheet
    tick = theme.mark_url("check", theme.colour("primary_text", name))
    assert f"image: {tick}" in sheet
    path = tick[len('url("'):-len('")')]
    assert theme.colour("primary_text", name) in Path(path).read_text(encoding="utf-8")
    assert "QSpinBox::up-arrow" in sheet and "QPushButton#primary:disabled" in sheet


# -- Settings ----------------------------------------------------------

def test_settings_is_one_window_and_a_lesson_works_while_it_is_open(ctl, qtbot):
    from PySide6.QtWidgets import QApplication
    ctl.show_settings()
    d = ctl.settings_dialog
    qtbot.waitExposed(d)
    assert not d.isModal() and QApplication.activeModalWidget() is None
    ctl.show_addons()                                  # the open one, on its Add-ons tab
    assert ctl.settings_dialog is d and d.tab_names[d.tabs.currentIndex()] == "Add-ons"
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    qtbot.keyClicks(ctl.window.answer, "dog")
    qtbot.keyClick(ctl.window.answer, Qt.Key.Key_Return)
    assert ctl.window.answered                         # not frozen behind Settings
    gone = []
    d.destroyed.connect(lambda: gone.append(True))
    d.close()
    qtbot.waitUntil(lambda: bool(gone), timeout=2000)  # closed, it goes
    assert ctl.settings_dialog is None
    ctl.speech_setup.progress.emit("Downloading…")    # nothing of it is left to reach
    ctl.speech_setup.finished.emit(True, "Installed")
    ctl.show_settings(tab="Audio")
    assert ctl.settings_dialog.tab_names[ctl.settings_dialog.tabs.currentIndex()] == "Audio"
    ctl.settings_dialog.close()


@pytest.fixture
def back_to_dark(qapp):
    """The theme is the application's: whatever a test chose, the next one starts dark."""
    yield
    theme.apply(qapp, "dark")


def test_saved_settings_take_effect_and_a_refused_shortcut_is_said_at_once(ctl, qtbot,
                                                                          back_to_dark):
    ctl.show_settings()
    d = ctl.settings_dialog
    d.hotkey.setText("Ctrl+Alt+L")
    d.new_words.setValue(15)
    d.theme.setCurrentIndex(d.theme.findData("high_contrast"))
    d._save()
    assert not d.isVisible() and ctl.cfg.learning.new_words_per_day == 15
    # Offscreen there's no way to set one: said now, not when Settings is next opened.
    assert "Ctrl+Alt+L couldn't be set" in ctl.last_notice
    assert theme.current() == "high_contrast"
    assert theme.colour("window") in ctl.app.styleSheet()


def test_a_settings_error_names_the_tab_and_field_and_goes_there(qapp, qtbot):
    from dateacher.gui.settings_dialog import SettingsDialog
    d = SettingsDialog(config.Config())
    qtbot.addWidget(d)
    d.show()
    d.validator.setCurrentText("gemini")
    d._save()
    assert d.error.text().startswith("AI › Double-checks them: “gemini” isn't a model")
    assert d.error.objectName() == "error" and d.error.isVisible()      # red
    assert d.tab_names[d.tabs.currentIndex()] == "AI"
    assert d.validator.property("invalid") is True
    d.validator.setCurrentText("nanogpt:z-ai/glm-5.3")
    d.min_gap.setValue(90)
    d._save()
    assert d.error.text().startswith("Schedule › Shortest gap between lessons:")
    assert d.tab_names[d.tabs.currentIndex()] == "Schedule"
    assert d.validator.property("invalid") is False and d.min_gap.property("invalid")
    d.min_gap.setValue(12)
    d.engine.setCurrentIndex(d.engine.findData("azure"))
    d._save()
    assert d.error.text().startswith("Audio › Azure region:")


def test_closing_settings_with_changes_asks_first(qapp, qtbot):
    from dateacher.gui.settings_dialog import SettingsDialog
    d = SettingsDialog(config.Config())
    qtbot.addWidget(d)
    d.show()
    d.reject()                                   # nothing changed: just closes
    assert not d.isVisible()
    d = SettingsDialog(config.Config())
    qtbot.addWidget(d)
    d.show()
    d.new_words.setValue(40)
    qtbot.keyClick(d, Qt.Key.Key_Escape)
    assert d.isVisible() and d.discard_box is not None
    d.discard_box.escapeButton().click()         # Keep editing
    assert d.isVisible() and d.new_words.value() == 40
    d.reject()
    discard = next(b for b in d.discard_box.buttons() if "Discard" in b.text())
    discard.click()
    assert not d.isVisible()
    assert config.load().learning.new_words_per_day == 10          # nothing saved


def test_settings_show_plain_names_and_the_missing_controls(qapp, monkeypatch):
    from dateacher.gui.settings_dialog import SettingsDialog
    monkeypatch.setenv("DATEACHER_AZURE_API_KEY", "a key")
    d = SettingsDialog(config.Config())
    assert d.engine.currentText().startswith("Automatic") and d.position.currentText() == \
        "Bottom right"
    assert d.another_voice.currentData() == "ask"
    d.known_days.setValue(14)
    d.anki_deck.setText("Magyar::Új szavak")
    d.engine.setCurrentIndex(d.engine.findData("azure"))
    d.azure_region.setText("westeurope")
    d.azure_boxes["hu-HU-TamasNeural"].setChecked(False)
    d.position.setCurrentIndex(d.position.findData("top-left"))
    d._save()
    cfg = config.load()
    assert cfg.learning.known_vocab_stability_days == 14
    assert cfg.anki.new_words_deck == "Magyar::Új szavak"
    assert cfg.tts.engine == "azure" and cfg.tts.azure_voices == ["hu-HU-NoemiNeural"]
    assert cfg.ui.position == "top-left"


# -- a lesson that pops up by itself; Known can be undone ------------------------------

def test_a_lesson_that_pops_up_by_itself_ignores_keys_for_a_moment(ctl, qtbot):
    w = ctl.window
    now = [1000.0]
    w.clock = lambda: now[0]
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")), unbidden=True)
    qtbot.keyClicks(w.answer, "kx")                # typed for another window
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.answer.text() == "" and not w.answered
    now[0] += w.key_guard                          # half a second later: yours
    qtbot.keyClicks(w.answer, "dog")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.answered
    qtbot.keyClick(w, Qt.Key.Key_Return)
    ctl.lesson_now()                               # asked for: keys count at once
    qtbot.keyClicks(w.answer, "x")
    assert w.answer.text() == "x"


def test_a_phrase_that_pops_up_can_t_be_marked_known_by_a_stray_k(ctl, qtbot):
    w = ctl.window
    now = [1000.0]
    w.clock = lambda: now[0]
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='mert'").fetchone()[0]
    ctl._present(lessons.build_phrase(ctl.conn, vid), unbidden=True)
    qtbot.keyClick(w, Qt.Key.Key_K)
    qtbot.keyClick(w, Qt.Key.Key_E)                # nor ask the AI
    assert ctl.conn.execute("SELECT known FROM vocab WHERE id=?", (vid,)).fetchone()[0] == 0
    assert w.deep_area.isHidden() and w.isVisible()


def test_marking_known_says_so_and_can_be_undone(ctl, qtbot):
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    vid = ctl.lesson.vocab_id
    qtbot.keyClicks(w.answer, "dog")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert w.known_button.text() == "Mark Known" and "[K] mark Known" in w.keys.text()
    qtbot.keyClick(w, Qt.Key.Key_K)
    known = "SELECT known FROM vocab WHERE id=?"
    assert ctl.conn.execute(known, (vid,)).fetchone()[0] == 1
    assert w.isVisible() and w.known_button.text() == "Undo Known"
    assert "[K] undo Known" in w.keys.text()
    w.known_button.click()                         # Undo
    assert ctl.conn.execute(known, (vid,)).fetchone()[0] == 0
    assert w.known_button.text() == "Mark Known"


# -- the keyboard ---------------------------------------------------------------------

def test_alt_and_a_vowel_type_its_accented_forms(ctl, qtbot):
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "en_hu")))
    alt, shift = Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.ShiftModifier
    qtbot.keyClicks(w.answer, "k")
    for expected in ("kó", "kö", "kő", "kó"):
        qtbot.keyClick(w.answer, Qt.Key.Key_O, alt)
        assert w.answer.text() == expected
    qtbot.keyClick(w.answer, Qt.Key.Key_O, alt)    # after a cycle back to ó: ö again
    qtbot.keyClicks(w.answer, "r")
    qtbot.keyClick(w.answer, Qt.Key.Key_E, alt)    # a new letter starts afresh
    qtbot.keyClick(w.answer, Qt.Key.Key_U, alt | shift)
    assert w.answer.text() == "köréÚ"
    assert "Alt+O 3 times" in w.letter_buttons[HU.index("ő")].toolTip()


HU = "áéíóöőúüű"


def test_esc_while_the_grader_is_asked_snoozes_and_drops_its_verdict(ctl, qtbot,
                                                                   monkeypatch):
    import threading

    from dateacher.gui import app as app_module
    release = threading.Event()
    monkeypatch.setattr(app_module.ai_grader, "grade",
                        lambda *a, **k: release.wait(5) and None)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    w.answer.setText("hound")
    w._enter()
    assert w.waiting == "checking" and "[Esc] snooze" in w.keys.text()
    qtbot.keyClick(w.answer, Qt.Key.Key_Escape)
    assert not w.isVisible() and ctl.lesson is None
    release.set()


def test_the_ai_explanation_scrolls_from_the_keyboard(ctl, qtbot):
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    qtbot.keyClicks(w.answer, "dog")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    w.show_explanation("<p>" + "<br>".join(f"line {n}" for n in range(60)) + "</p>")
    bar = w.deep_area.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0, timeout=2000)
    qtbot.keyClick(w, Qt.Key.Key_PageDown)
    assert bar.value() > 0
    qtbot.keyClick(w, Qt.Key.Key_End)
    assert bar.value() == bar.maximum()
    qtbot.keyClick(w, Qt.Key.Key_Home)
    assert bar.value() == 0


def test_no_on_the_self_mark_is_x_not_the_next_key(ctl, qtbot, monkeypatch):
    from dateacher.ai.client import AITimeout
    from dateacher.gui import app as app_module

    def fail(*a, **k):
        raise AITimeout("no answer in 5 s")

    monkeypatch.setattr(app_module.ai_grader, "grade", fail)
    ctl.cfg.ai.grader = "anthropic:claude-opus-5-5"
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    w.answer.setText("hound")
    w._enter()
    qtbot.waitUntil(lambda: w.waiting == "self_mark", timeout=5000)
    assert "[X] no" in w.keys.text()
    qtbot.keyClick(w, Qt.Key.Key_N)                 # not "no"
    assert w.waiting == "self_mark"
    qtbot.keyClick(w, Qt.Key.Key_X)
    assert w.answered and w.result.property("grade") == "wrong"


# -- the lesson window, small things -------------------------------------

def test_lesson_window_small_things(ctl, qtbot):
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    qtbot.waitExposed(w)
    assert w.tag.y() > w.prompt.y()                 # its own row: the prompt has the width
    assert not w.tag.isHidden() and w.tag_line.isHidden()       # short: beside the line
    qtbot.keyClick(w.answer, Qt.Key.Key_Tab)
    assert "hint:" in w.instruction.text()
    qtbot.keyClicks(w.answer, "dog")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    assert "hint:" not in w.instruction.text()      # the hint has done its job


def test_a_listened_sentence_isn_t_shown_again_in_the_big_type(ctl, qtbot):
    from dateacher import paths
    from test_gui import _silent_wav

    paths.ensure_dir(paths.media_dir())
    (paths.media_dir() / "sentence.wav").write_bytes(_silent_wav())
    long_hu = "Tegnap este a barátommal elmentünk a belvárosi étterembe vacsorázni"
    ctl.conn.execute("UPDATE vocab SET hu=?, audio='[\"sentence.wav\"]' WHERE key='kutya'",
                     (long_hu,))
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en"), listen=True))
    w.answer.setText(long_hu)
    w._enter()
    assert w.answered and w.prompt.text() == "Listen" and not w.prompt.property("long")


def test_a_lesson_window_you_dragged_stays_where_you_put_it(ctl, qtbot):
    from PySide6.QtCore import QPoint
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    qtbot.waitExposed(w)
    corner = w.pos()
    w._dragging = True                              # as a press on it starts a move
    w.move(QPoint(40, 40))
    qtbot.waitUntil(lambda: w.user_pos == QPoint(40, 40), timeout=2000)
    qtbot.keyClicks(w.answer, "dog")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)     # a step: it used to snap back
    assert w.pos() == QPoint(40, 40) != corner
    w.position = "top-left"                         # a new corner in Settings: it goes
    assert w.user_pos is None


def test_a_flag_can_carry_a_note(ctl, qtbot):
    w = ctl.window
    ctl._present(lessons.build(ctl.conn, _item(ctl.conn, "kutya", "hu_en")))
    qtbot.keyClicks(w.answer, "dog")
    qtbot.keyClick(w.answer, Qt.Key.Key_Return)
    qtbot.keyClick(w, Qt.Key.Key_F)
    assert w.note.isVisible()
    qtbot.keyClicks(w.note, "the plural is wrong")
    qtbot.keyClick(w.note, Qt.Key.Key_Return)
    assert ctl.conn.execute("SELECT note FROM flags").fetchone()[0] == "the plural is wrong"
    qtbot.keyClick(w, Qt.Key.Key_Return)            # back to the window's keys: Got it
    assert not w.isVisible()


# -- the menu, without a tray too; About; window titles ---------------

def _menu_texts(menu) -> list[str]:
    return [a.text().replace("&", "") for a in menu.actions() if a.text()]


def test_the_menu_s_names_say_what_they_open(ctl):
    texts = _menu_texts(ctl.tray.contextMenu())
    for name in ("Alphabet practice…", "Grammar lessons…", "Verb endings…",
                 "Stories and dialogues…", "Conversation practice…", "Flagged items…",
                 "Import decks and courses…", "About DAHungarianTutor…"):
        assert name in texts
    assert not any("Review list" in t or "Import other" in t for t in texts)
    letters = [a.text().split("&")[1][0].lower() for a in ctl.tray.contextMenu().actions()
               if "&" in a.text()]
    assert len(letters) == len(set(letters)) >= 12       # every item has its own Alt key


def test_without_a_tray_a_small_window_carries_the_menu_and_closing_it_quits(ctl, qtbot,
                                                                           monkeypatch):
    quit_called = []
    monkeypatch.setattr(ctl, "quit", lambda: quit_called.append(True))
    ctl.show_main_window()
    mw = ctl.main_window
    qtbot.addWidget(mw)
    assert mw.menuBar().actions()[0].menu() is ctl.tray.contextMenu()
    assert "learning" in mw.status.text()                # what the tray's tooltip says
    ctl.notice("Nothing to study right now.")
    assert mw.notice.text() == "Nothing to study right now." and mw.notice.isVisible()
    mw.hide()
    ctl.handle_message("show")                           # started again: it comes back
    assert mw.isVisible()
    mw.close()
    assert quit_called


def test_without_a_tray_an_upgrades_notes_add_up_instead_of_replacing(ctl, qtbot,
                                                                     monkeypatch):
    import json

    from dateacher import decks, shared
    monkeypatch.setattr(ctl, "quit", lambda: None)
    ctl.show_main_window()
    mw = ctl.main_window
    qtbot.addWidget(mw)
    db.set_state(ctl.conn, shared.NOTICE, "7")
    db.set_state(ctl.conn, decks.RETIRED_NOTE, json.dumps({
        "addons": ["MagyarOK A1+ & A2+ (with audio)"], "words": 9, "lost": 0, "texts": 0,
        "backup": "/b/x.db"}))
    ctl._shared_note()                       # both at startup: each said, once
    ctl._retired_note()
    said = mw.notice.text()
    assert "7 repeated entries" in said and "is no longer used" in said
    ctl.notice("Nothing to study right now.")            # an ordinary one replaces them
    assert mw.notice.text() == "Nothing to study right now."
    mw.close()


def test_about_names_the_version_licence_and_credits(ctl, qtbot):
    from dateacher.gui.about import version
    ctl.show_about()
    about = ctl.about_window
    qtbot.addWidget(about)
    labels = " ".join(label.text() for label in about.findChildren(QLabel))
    assert f"DAHungarianTutor {version()}" in labels and "GNU General Public License" in labels
    pages = about.pages
    qtbot.waitUntil(lambda: "Reading" not in pages["FSI course"].toPlainText(), timeout=5000)
    assert "Foreign Service Institute" in pages["FSI course"].toPlainText()
    assert "tatoeba.org" in pages["Example sentences"].toPlainText()
    assert "commons.wikimedia.org" in pages["Recordings"].toPlainText()
    assert "MAI-Voice 2.1" in pages["Computer voices"].toPlainText()
    assert "CC BY-SA 4.0" in pages["Computer voices"].toPlainText()
    ctl.show_about()
    assert ctl.about_window is about                     # one, brought forward


def test_window_titles_are_in_one_style(ctl, qtbot):
    from dateacher.gui.import_dialog import ImportDialog
    from dateacher.gui.review_window import ReviewWindow
    from dateacher.gui.settings_dialog import SettingsDialog
    ctl.show_words()
    ctl.show_stats()
    ctl.show_courses()
    windows = [ctl.word_list, ctl.stats_window, ctl.course_window, ctl.window,
               ImportDialog(config.Config()), ReviewWindow(ctl.conn),
               SettingsDialog(config.Config())]
    for w in windows:
        qtbot.addWidget(w)
        assert w.windowTitle().startswith("DAHungarianTutor: "), w.windowTitle()


# -- directions that lead somewhere ---------------------------------------------------

def test_the_empty_stories_window_points_to_a_menu_item_that_exists(ctl, qtbot):
    ctl.show_courses()
    qtbot.addWidget(ctl.course_window)
    empty = ctl.course_window.empty.text()
    assert "Settings › Add-ons" in empty and "Import…" not in empty
    assert "Add-ons…" in _menu_texts(ctl.tray.contextMenu())


# -- the import dialog -----------------------------------------------------------

def test_typing_a_path_chooses_its_source_and_the_dialog_grows_for_its_result(qapp, qtbot):
    from dateacher.gui.import_dialog import ImportDialog
    d = ImportDialog(config.Config())
    qtbot.addWidget(d)
    d.show()
    qtbot.waitExposed(d)
    assert d.use_connect.isChecked()
    qtbot.keyClicks(d.path, "/somewhere/deck.apkg")
    assert d.use_file.isChecked()
    qtbot.keyClicks(d.course_path, "/somewhere/course.zip")
    assert d.use_course.isChecked()
    field = d.path.height()
    height = d.height()
    d._say("A long result that wraps over several lines. " * 8)
    qtbot.waitUntil(lambda: d.height() > height, timeout=2000)
    assert d.path.height() == field                     # the fields aren't squeezed


def test_closing_the_import_while_it_runs_says_it_carries_on(qapp, qtbot, stuck_import):
    from dateacher.gui.import_dialog import ImportDialog
    d = ImportDialog(config.Config())
    qtbot.addWidget(d)
    said = []
    d.notice.connect(said.append)
    d.show()
    d.use_file.setChecked(True)
    d.path.setText(str(stuck_import))
    d._start()
    qtbot.waitUntil(lambda: d.running, timeout=5000)
    d.close()
    assert not d.isVisible() and d.running and "carries on" in said[0]
    d.stop()
    qtbot.waitUntil(lambda: not d.running, timeout=5000)
    assert said[-1].startswith("Import: ")               # how it ended, said too


# -- the tray icon ------------------------------------------------------------------------

def test_the_tray_icon_is_drawn_for_small_panels_and_paused_isn_t_a_grey_square(qapp):
    from PySide6.QtCore import QSize

    from dateacher.gui import tray_icon
    small = tray_icon.icon(3).pixmap(QSize(22, 22))
    assert small.width() == 22
    paused = tray_icon.draw(22, 0, paused=True).toImage()
    assert paused.pixelColor(21, 0).alpha() == 0         # a corner the logo doesn't reach
    few, lots = tray_icon.badge_colour(2), tray_icon.badge_colour(7)
    assert _contrast(few, lots) >= 2.5                   # more than hue tells them apart


def test_silenced_the_tray_icon_has_its_own_mark_and_the_logo_doesn_t_fade(qapp):
    from dateacher.gui import tray_icon
    for size in tray_icon.SIZES:
        plain = tray_icon.draw(size).toImage()
        silenced = tray_icon.draw(size, silenced=True).toImage()
        paused = tray_icon.draw(size, paused=True).toImage()
        corner = [(x, y) for x in range(size // 2) for y in range(size // 2)]
        # The mark: top left, where the pause mark goes, and not the same as it.
        assert any(silenced.pixel(x, y) != plain.pixel(x, y) for x, y in corner)
        assert any(silenced.pixel(x, y) != paused.pixel(x, y) for x, y in corner)
        # Lessons still fall due: the rest of the logo is as it always is.
        far = (size * 3 // 4, size // 3)
        assert silenced.pixel(*far) == plain.pixel(*far)
    # Paused (or studying) comes first: no lesson falls due then.
    both = tray_icon.draw(22, paused=True, silenced=True).toImage()
    assert both == tray_icon.draw(22, paused=True).toImage()


def test_the_badge_counts_past_ninety_nine(qapp):
    from dateacher.gui import tray_icon
    assert tray_icon.draw(64, 150).toImage() != tray_icon.draw(64, 99).toImage()
    assert tray_icon.draw(22, 150).toImage() == tray_icon.draw(22, 12).toImage()  # 9+


# -- words, stats ------------------------------------------------------------------------

def test_word_list_says_what_it_does_in_plain_words(ctl, qtbot):
    from dateacher import corrections
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)
    assert wl.unmark.text().replace("&", "") != "Not known"
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    corrections.set_fields(ctl.conn, vid, {"en": "hound"}, "user")
    wl.refresh()
    wl.detail.show_word(vid)
    body = wl.detail.body.text()
    assert "Corrected by you: the English shown" in body and "Meaning from:" in body
    assert "Chosen:" not in body and "definition:" not in body


def test_word_search_hint_fits_with_the_filters_and_selection_commands(ctl, qtbot):
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)
    wl.resize(1024, 640)
    qtbot.waitExposed(wl)
    hint = wl.search.fontMetrics().horizontalAdvance(wl.search.placeholderText())
    assert wl.search.contentsRect().width() >= hint + 8
    assert wl.mark.y() > wl.table.y() and wl.unmark.y() == wl.mark.y()


def test_a_long_meaning_wraps_in_the_word_list_instead_of_being_cut_off(ctl, qtbot):
    from dateacher import corrections
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    long = "dog, hound, or any four-legged friend that barks at the postman every morning"
    corrections.set_fields(ctl.conn, vid, {"en": long}, "user")
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)
    qtbot.waitExposed(wl)
    rows = {wl.proxy.index(r, 2).data(): r for r in range(wl.proxy.rowCount())}
    row = rows[long]                                   # the card corrected (kutya is in two)
    short = next(r for r in range(wl.proxy.rowCount()) if wl.proxy.index(r, 1).data() == "Mert")
    assert wl.table.wordWrap()
    qtbot.waitUntil(lambda: wl.table.rowHeight(row) > wl.table.rowHeight(short))
    width = wl.table.columnWidth(2) - 8
    needed = wl.table.fontMetrics().boundingRect(
        0, 0, width, 10_000, int(Qt.TextFlag.TextWordWrap), long).height()
    assert wl.table.rowHeight(row) >= needed


def test_the_built_in_deck_is_shown_under_the_apps_name(ctl, qtbot):
    import json

    from dateacher import APP_NAME, deck
    vid = ctl.conn.execute("SELECT id FROM vocab WHERE key='kutya'").fetchone()[0]
    choice = {"definition": f"Some deck (Basic), preferred over {deck.DECK}, Other",
              "spelling": deck.DECK}
    ctl.conn.execute("UPDATE vocab SET choice=? WHERE id=?", (json.dumps(choice), vid))
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)
    wl.detail.show_word(vid)
    body = wl.detail.body.text()
    assert deck.DECK not in body
    assert f"preferred over {APP_NAME}, Other" in body and f"Spelling from: {APP_NAME}" in body


def test_a_known_tick_the_database_is_too_busy_for_is_said(ctl, qtbot, monkeypatch):
    import sqlite3
    ctl.show_words()
    wl = ctl.word_list
    qtbot.addWidget(wl)

    def busy(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(lessons, "set_known", busy)
    box = wl.proxy.index(0, 0)
    assert not wl.proxy.setData(box, Qt.CheckState.Checked.value,
                                Qt.ItemDataRole.CheckStateRole)
    assert "busy" in wl.counter.text()


def test_stats_buttons_say_which_words_they_act_on(ctl, qtbot, monkeypatch):
    from dateacher import stats
    monkeypatch.setattr(stats, "new_words", lambda conn: [("fő", "person"), ("kés", "knife")])
    ctl.show_stats()
    sw = ctl.stats_window
    qtbot.addWidget(sw)
    assert sw.add_button.text().replace("&", "") == "Add all to my words"
    sw.new_words.item(1).setSelected(True)
    assert sw.add_button.text().replace("&", "") == "Add the 1 selected to my words"
    assert "selected" in sw.anki_button.text()


# -- the built-in add-on ------------------------------------------------------------------

def test_the_built_in_course_isn_t_asked_for_in_the_folder(ctl, qtbot):
    from dateacher.gui.addons_panel import AddonImport, AddonsPanel
    panel = AddonsPanel(ctl.conn, AddonImport())
    qtbot.addWidget(panel)
    fsi = next(label.text() for label in panel.findChildren(QLabel)
               if label.objectName() == "addon" and "FSI" in label.text())
    assert "Put in the folder" not in fsi and "comes with DAHungarianTutor" in fsi
    assert panel.cancel.text() == "Cancel"


def test_settings_opened_and_tabs_looked_at_asks_nothing_on_cancel(ctl, qtbot):
    ctl.show_settings()
    d = ctl.settings_dialog
    qtbot.waitExposed(d)
    for tab in range(d.tabs.count()):                    # Qt lists its widgets anew
        d.tabs.setCurrentIndex(tab)
    d.reject()
    assert d.discard_box is None and not d.isVisible()


def test_quitting_with_settings_changed_asks_nothing_and_ends(ctl, qtbot, monkeypatch):
    exits = []
    monkeypatch.setattr(ctl.app, "exit", lambda code=0: exits.append(code))
    ctl.show_settings()
    d = ctl.settings_dialog
    qtbot.waitExposed(d)
    d.new_words.setValue(d.new_words.value() + 1)        # a change not saved
    ctl.quit()
    assert exits == [0] and d.discard_box is None and not d.isVisible()


def test_the_key_line_wraps_between_keys_never_inside_one(ctl, qtbot):
    w = ctl.window
    w.keys.setText("[Enter] got it  [N] next  [K] mark Known")
    assert "[K]\u00a0mark\u00a0Known" in QLabel.text(w.keys)   # drawn kept together
    assert w.keys.text() == "[Enter] got it  [N] next  [K] mark Known"  # read as written


def test_phrasebook_update_note_is_shown_after_a_single_file_import(qapp, qtbot):
    from PySide6.QtCore import QProcess

    from dateacher.gui.import_dialog import ImportDialog
    dialog = ImportDialog(config.Config())
    qtbot.addWidget(dialog)
    dialog.proc = QProcess(dialog)
    dialog.summary = {"imported": {"notes": 7, "words_new": 4, "words_updated": 3,
                                   "media_copied": 0, "seeded": 0, "update_note": "Cards updated."}}
    dialog._finished(0, QProcess.ExitStatus.NormalExit)
    assert "Cards updated." in dialog.result.text()


def test_the_tray_icon_is_drawn_again_only_when_it_changes(ctl, monkeypatch):
    from dateacher.gui import tray_icon
    drawn = []
    real = tray_icon.icon
    monkeypatch.setattr(tray_icon, "icon", lambda *a: drawn.append(a) or real(*a))
    ctl._update_tooltip()
    ctl._update_tooltip()                     # each menu opening, window shown or hidden
    assert drawn == []
    ctl.tray_look = None                      # as after a change it shows
    ctl._update_tooltip()
    assert len(drawn) == 1


def test_a_study_window_deleted_since_isnt_kept_for_its_last_use(ctl, qtbot):
    import gc

    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QWidget
    w = QWidget()
    w.installEventFilter(ctl)
    w.show()
    qtbot.waitUntil(lambda: len(ctl.study_seen) == 1)
    w.close()
    w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del w
    gc.collect()
    assert len(ctl.study_seen) == 0


def test_the_app_starts_without_its_sound_backend(ctl):
    assert ctl.audio._player is None


def test_verb_window_suppresses_popups_and_reopens_once(ctl, qtbot):
    ctl.show_verbs()
    w = ctl.verb_window
    qtbot.addWidget(w)
    qtbot.waitExposed(w)
    assert ctl._occupied()
    w.start()
    ctl.show_verbs()
    assert ctl.verb_window is w
    w.check(w.q.form.word)
    w.ask.click()
    qtbot.addWidget(ctl.ask_window)
    assert w.q.form.word in ctl.ask_window.chat.context
    ctl.ask_window.close()
    w.close()
    assert not ctl._occupied()
