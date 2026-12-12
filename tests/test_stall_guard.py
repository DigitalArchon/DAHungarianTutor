# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A profile on a share that stopped answering: said at startup, and later, the learner
asked to wait or quit instead of a freeze (gui/stall_guard.py)."""
import os
import threading
import time

import pytest

from dateacher import paths
from dateacher.gui import stall_guard, stalled


@pytest.fixture
def dead_settings():
    """The settings file as a FIFO nobody writes to: reading it waits, like a file on a
    share whose server has gone. Ends the wait afterwards."""
    path = paths.config_file()
    paths.ensure_dir(path.parent)
    os.mkfifo(path)
    yield path
    fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)   # a reader waits: it gets an end
    os.close(fd)


def test_within_gives_the_result_or_what_was_raised():
    assert stall_guard.within(5, lambda: 42) == 42
    with pytest.raises(KeyError):
        stall_guard.within(5, lambda: {}["x"])


def test_within_lets_go_of_work_that_doesnt_end():
    release = threading.Event()
    started = time.monotonic()
    with pytest.raises(stall_guard.NotAnswering):
        stall_guard.within(0.2, release.wait)
    assert time.monotonic() - started < 2
    release.set()


def test_a_profile_that_doesnt_answer_at_startup_is_said(dead_settings):
    told = threading.Event()
    started = time.monotonic()
    stall_guard.check_profile_answers(limit_s=0.5, tell=told.set)
    assert told.is_set() and time.monotonic() - started < 3


def test_a_profile_lock_that_doesnt_answer_at_startup_is_said(monkeypatch):
    """The lock is asked of the share itself (a read may come from the system's cache):
    one that doesn't answer is said too."""
    paths.ensure_dir(paths.profile_root())
    release = threading.Event()
    from dateacher import locking
    monkeypatch.setattr(locking, "acquire", lambda *_, **kw: release.wait())
    told = threading.Event()
    try:
        stall_guard.check_profile_answers(limit_s=0.5, tell=told.set)
        assert told.is_set()
    finally:
        release.set()


def test_a_profile_that_answers_starts_as_usual():
    told = []
    stall_guard.check_profile_answers(tell=lambda: told.append(1))
    assert told == []


def _guard(qapp, tmp_path, script: str, quit=None):
    """A guard whose question is a stand-in script speaking its protocol (gui/stalled.py):
    a line each on its input ("ask", "hide"), its answers on its output."""
    question = tmp_path / "question.sh"
    question.write_text("#!/bin/sh\n" + script)
    question.chmod(0o700)
    guard = stall_guard.StallGuard(limit_s=0.5, ask=[str(question)],
                                   on_quit=quit or (lambda: pytest.fail("quit")))
    guard.start()
    return guard


def _stall_until(condition, limit_s: float = 5) -> None:
    """The windows' thread busy (as on a read that doesn't end) until `condition`."""
    deadline = time.monotonic() + limit_s
    while not condition():
        assert time.monotonic() < deadline, "the guard didn't act"
        time.sleep(0.05)


def test_the_question_is_started_with_the_app(qapp, tmp_path):
    """Once a share has stopped answering, a process can't be started (it closes the
    app's files, and closing one waits for the share): it's there from the start."""
    guard = _guard(qapp, tmp_path, "sleep 30\n")
    try:
        assert guard.question is not None and guard.question.poll() is None
        assert guard.asked == 0
    finally:
        guard.stop()


def test_windows_that_stop_answering_ask_and_quit_ends_the_app(qapp, tmp_path):
    quit_asked = threading.Event()
    guard = _guard(qapp, tmp_path, "read line\n[ \"$line\" = ask ] && echo quit\nsleep 30\n",
                   quit=quit_asked.set)
    try:
        _stall_until(quit_asked.is_set)
        assert guard.asked == 1
    finally:
        guard.stop()


def test_the_question_goes_away_when_the_windows_answer_again(qapp, qtbot, tmp_path):
    said = tmp_path / "said"
    guard = _guard(qapp, tmp_path, f'while read line; do echo "$line" >> {said}; done\n')
    try:
        _stall_until(lambda: guard.asking)
        qtbot.waitUntil(lambda: not guard.asking, timeout=5000)        # beats again
        qtbot.waitUntil(lambda: said.exists() and said.read_text() == "ask\nhide\n",
                        timeout=5000)
        assert guard.asked == 1
    finally:
        guard.stop()


def test_wait_asks_again_only_after_another_while(qapp, qtbot, tmp_path):
    guard = _guard(qapp, tmp_path,
                   'while read line; do [ "$line" = ask ] && echo wait; done\n')
    try:
        _stall_until(lambda: guard.asked == 1)
        started = time.monotonic()
        _stall_until(lambda: guard.asked == 2)
        assert time.monotonic() - started >= guard.limit_s * 0.9
    finally:
        guard.stop()


def test_a_question_that_ended_is_started_again_while_all_is_well(qapp, qtbot, tmp_path):
    guard = _guard(qapp, tmp_path, "exit 0\n")
    try:
        first = guard.question
        qtbot.waitUntil(lambda: guard.question is not first, timeout=5000)
    finally:
        guard.stop()


def test_the_real_question_waits_unseen_and_ends_with_the_app(tmp_path):
    """gui/stalled.py itself: idle until asked, shown on "ask", ended by the end of its
    input (the app gone)."""
    import subprocess
    import sys
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    question = subprocess.Popen([sys.executable, "-m", "dateacher.gui.stalled"], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        question.stdin.write(b"ask\nhide\nask\n")
        question.stdin.flush()
        question.stdin.close()
        assert question.wait(20) == 0
        assert question.stdout.read() == b""            # hidden by the app: no answer
    finally:
        question.kill()


def test_the_questions_answers(qapp, qtbot):
    said = []
    q = stalled.Question(said.append)
    q.act(["ask"])
    assert q.box.isVisible()
    q.act(["hide"])                                   # the windows answer again
    assert not q.box.isVisible() and said == []
    q.act(["ask"])
    q.box.defaultButton().click()
    assert said == ["wait"] and not q.box.isVisible()
    q.ending_after_ms = 50
    q.act(["ask"])
    q.quit_button.click()
    assert said == ["wait", "quit"]
    # Still there a moment later (the system doesn't let it end yet): it says so.
    qtbot.waitUntil(q.ending.isVisible, timeout=2000)
    q.gone()
    assert not q.ending.isVisible() and said == ["wait", "quit"]


def test_the_question_offers_quit_and_waits_by_default(qapp):
    question, quit_button = stalled.box()
    assert quit_button.text() == "Quit DAHungarianTutor"
    assert question.defaultButton().text() == "Wait"
    assert question.escapeButton() is question.defaultButton()


def test_the_question_reads_nothing_of_the_learners_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "share"))
    env = stall_guard._prompt_env()
    assert not env["HOME"].startswith(str(tmp_path / "share"))
    assert env["XDG_CONFIG_HOME"] == env["HOME"] == env["XDG_CACHE_HOME"]


def test_the_questions_home_is_one_private_folder_in_the_runtime_folder(tmp_path, monkeypatch):
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    first, second = stall_guard._prompt_home(), stall_guard._prompt_home()
    assert first == second == str(runtime / "dahungariantutor-ask")
    assert os.stat(first).st_mode & 0o777 == 0o700


def test_a_link_where_the_questions_home_goes_is_not_followed(tmp_path, monkeypatch):
    runtime, elsewhere = tmp_path / "run", tmp_path / "elsewhere"
    runtime.mkdir(mode=0o700)
    elsewhere.mkdir()
    (runtime / "dahungariantutor-ask").symlink_to(elsewhere)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    home = stall_guard._prompt_home()
    assert not home.startswith(str(runtime)) and os.path.isdir(home)
    os.rmdir(home)
