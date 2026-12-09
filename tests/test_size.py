# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Lesson window › Size: everything bigger, for a large screen without the
desktop's scaling (gui/size.py)."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from conftest import close_controller
from dateacher import config, db
from dateacher.gui import size
from dateacher.gui.app import Controller
from dateacher.gui.desktop import Desktop


@pytest.fixture
def started_at_100(monkeypatch):
    """This run is on screen at the normal size, whatever a test prepares."""
    monkeypatch.setattr(size, "_current", 100)


# -- what Qt is asked for ---------------------------------------------------------------

def test_the_normal_size_leaves_qt_alone(started_at_100):
    env: dict[str, str] = {}
    assert size.prepare(100, env) == 1
    assert "QT_SCALE_FACTOR" not in env and size.current() == 100


def test_a_larger_size_asks_qt_to_scale_everything(started_at_100):
    env: dict[str, str] = {}
    assert size.prepare(150, env) == 1.5
    assert env["QT_SCALE_FACTOR"] == "1.5" and size.current() == 150


def test_the_user_s_own_scale_is_kept_and_not_multiplied_twice_by_a_restart(started_at_100):
    env = {"QT_SCALE_FACTOR": "2"}
    size.prepare(130, env)
    assert env["QT_SCALE_FACTOR"] == "2.6"
    # A restart inherits this environment: the factor is worked out from the user's again.
    size.prepare(130, env)
    assert env["QT_SCALE_FACTOR"] == "2.6"
    size.prepare(100, env)
    assert env["QT_SCALE_FACTOR"] == "2"           # theirs, as they set it


@pytest.mark.parametrize("given", ["", "nonsense", "-1", "0"])
def test_an_unusable_scale_of_the_user_s_counts_as_none(started_at_100, given):
    env = {"QT_SCALE_FACTOR": given}
    assert size.prepare(170, env) == 1.7


def test_an_unknown_size_is_the_normal_one(started_at_100):
    env: dict[str, str] = {}
    assert size.prepare(135, env) == 1 and size.current() == 100


def test_qt_really_draws_at_the_size_asked_for(tmp_path):
    """In a fresh process, as at a start: the app is made after prepare, offscreen."""
    script = ("import sys\n"
              "from PySide6.QtWidgets import QApplication\n"
              "from dateacher.gui import size\n"
              "size.prepare(150)\n"
              "app = QApplication(sys.argv)\n"
              "print(app.devicePixelRatio())\n")
    env = {k: v for k, v in os.environ.items()
           if k not in ("QT_SCALE_FACTOR", size.BASE_VAR)}
    env["QT_QPA_PLATFORM"] = "offscreen"
    out = subprocess.run([sys.executable, "-c", script], env=env, cwd=tmp_path,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert float(out.stdout.split()[-1]) == 1.5


# -- the setting ------------------------------------------------------------------------

def test_a_size_that_isn_t_offered_is_reset():
    cfg = config.Config()
    cfg.ui.size = 250
    problems = cfg.validate()
    assert any("ui.size" in p for p in problems) and cfg.ui.size == 100


@pytest.mark.parametrize(("before", "now"), [(125, 130), (175, 180), (101, 110)])
def test_a_size_from_before_the_10_percent_steps_is_the_next_one_up(before, now):
    cfg = config.Config()
    cfg.ui.size = before
    assert cfg.validate() == [] and cfg.ui.size == now


def test_sizes_come_in_10_percent_steps():
    assert config.SIZES == (100, 110, 120, 130, 140, 150, 160, 170, 180, 190, 200)


def test_every_offered_size_has_a_plain_name():
    assert set(size.LABELS) == set(config.SIZES)
    assert all(f"{n}%" in label for n, label in size.LABELS.items())


@pytest.fixture
def ctl(qapp):
    c = Controller(qapp, config.Config(), db.connect(), desktop=Desktop(start_service=False),
                   start_factory=False)
    yield c
    close_controller(c)


def _choose_size(ctl, qtbot, percent: int):
    ctl.show_settings()
    d = ctl.settings_dialog
    d.text_size.setCurrentIndex(d.text_size.findData(percent))
    return d


def test_settings_says_when_a_new_size_shows_and_nothing_moves(ctl, qtbot, started_at_100):
    """The hint says a new size needs a restart whatever is chosen: a sentence added on a
    change made the tab below it jump."""
    d = _choose_size(ctl, qtbot, 100)
    qtbot.waitExposed(d)
    assert "restarts" in d.size_hint.text()
    below = d.autoplay.mapTo(d, d.autoplay.rect().topLeft())
    hint = d.size_hint.text()
    for percent in (150, 110, 200, 100):
        d.text_size.setCurrentIndex(d.text_size.findData(percent))
        qtbot.wait(0)
        assert d.size_hint.text() == hint
        assert d.autoplay.mapTo(d, d.autoplay.rect().topLeft()) == below


def test_a_new_size_is_saved_and_restart_now_restarts(ctl, qtbot, started_at_100, monkeypatch):
    quits = []
    monkeypatch.setattr(ctl, "quit", lambda: quits.append(True))
    _choose_size(ctl, qtbot, 150)._save()
    assert ctl.cfg.ui.size == 150
    assert config.load().ui.size == 150
    qtbot.waitUntil(lambda: ctl.restart_box is not None and ctl.restart_box.isVisible())
    box = ctl.restart_box
    assert "150%" in box.text()
    restart = next(b for b in box.buttons()
                   if box.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole)
    restart.click()
    qtbot.waitUntil(lambda: quits == [True])
    assert ctl.restart_after


def test_later_keeps_the_app_running(ctl, qtbot, started_at_100, monkeypatch):
    quits = []
    monkeypatch.setattr(ctl, "quit", lambda: quits.append(True))
    _choose_size(ctl, qtbot, 200)._save()
    qtbot.waitUntil(lambda: ctl.restart_box is not None and ctl.restart_box.isVisible())
    box = ctl.restart_box
    later = next(b for b in box.buttons()
                 if box.buttonRole(b) == QMessageBox.ButtonRole.RejectRole)
    later.click()
    qtbot.waitUntil(lambda: ctl.restart_box is None)
    assert not quits and not ctl.restart_after


def test_saving_other_settings_doesn_t_offer_a_restart(ctl, qtbot, started_at_100):
    ctl.show_settings()
    d = ctl.settings_dialog
    d.new_words.setValue(12)
    d._save()
    # The offer would come on the next turn of the event loop: let one go by.
    qtbot.wait(1)
    assert ctl.restart_box is None


# -- windows fit their screen -----------------------------------------------------------

def test_a_window_larger_than_its_screen_is_made_to_fit(qapp, qtbot):
    keeper = size.install(qapp)
    try:
        w = QWidget()
        qtbot.addWidget(w)
        area = w.screen().availableGeometry()
        w.resize(area.width() + 500, area.height() + 500)
        w.show()
        qtbot.waitUntil(lambda: w.width() <= area.width()
                        and w.height() <= area.height() - size.FitToScreen.FRAME)
        small = QWidget()
        qtbot.addWidget(small)
        small.resize(300, 200)
        small.show()
        qtbot.waitExposed(small)
        assert (small.width(), small.height()) == (300, 200)   # one that fits is left alone
    finally:
        qapp.removeEventFilter(keeper)
        keeper.deleteLater()


def test_the_import_dialog_and_its_buttons_fit_a_small_screen_at_200(tmp_path):
    """At 200% on a small screen (800 pixels offscreen: 400 to Qt), the import dialog
    fits the screen and its Import button can be seen and clicked; the form scrolls."""
    script = ("import sys\n"
              "from PySide6.QtWidgets import QApplication\n"
              "from dateacher import config\n"
              "from dateacher.gui import size\n"
              "size.prepare(200)\n"
              "app = QApplication(sys.argv)\n"
              "keeper = size.install(app)\n"
              "from dateacher.gui.import_dialog import ImportDialog\n"
              "d = ImportDialog(config.Config())\n"
              "d.show()\n"
              "for _ in range(20):\n"
              "    app.processEvents()\n"
              "area = d.screen().availableGeometry()\n"
              "b = d.start\n"
              "bottom = b.mapTo(d, b.rect().bottomLeft()).y()\n"
              "print(area.width(), area.height(), d.width(), d.height(), bottom,\n"
              "      int(b.isVisible()), int(b.visibleRegion().isEmpty()))\n")
    env = {k: v for k, v in os.environ.items()
           if k not in ("QT_SCALE_FACTOR", size.BASE_VAR)}
    env["QT_QPA_PLATFORM"] = "offscreen"
    out = subprocess.run([sys.executable, "-c", script], env=env, cwd=tmp_path,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    width, height, d_width, d_height, bottom, shown, hidden = map(
        int, out.stdout.split()[-7:])
    assert width == 400 and height <= 400          # 800 pixels wide, at 200%
    assert d_width <= width and d_height <= height - size.FitToScreen.FRAME
    assert bottom <= d_height and shown and not hidden
