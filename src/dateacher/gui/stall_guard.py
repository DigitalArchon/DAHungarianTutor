# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Giving the learner control back when the windows stop answering.

The word list is read and written on the thread that runs the windows. On a drive or a
network share that stopped answering, a read there doesn't end, and neither the windows
nor the tray (nor its Quit) answer. Two things keep that from being a freeze:

- at startup, the settings and the word list are first read on a thread of their own,
  for PROFILE_LIMIT_S at most (within()): past that, the learner is told and the app ends;
- after it, StallGuard: a timer on the windows' thread beats; a thread of its own watches
  it, and when it hasn't beaten for `limit_s`, asks the learner (in a process of its own,
  gui/stalled.py, started with the app, as the app's windows can't show anything then) to
  wait or quit. Quit ends the app, whatever its windows' thread is waiting for, as soon as
  the system lets it: a process waiting on a "hard" NFS mount can't end, even killed,
  until the share answers. When the windows answer again, the question goes away.
"""

from __future__ import annotations

import atexit
import logging
import os
import queue
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from . import workers

log = logging.getLogger(__name__)

PROFILE_LIMIT_S = 10.0    # a share that hasn't answered in this long is gone
BEAT_MS = 1000           # at most: a tenth of the limit (an all-day process idles)


class NotAnswering(Exception):
    pass


def within[T](limit_s: float, work: Callable[[], T]) -> T:
    """work() on a thread of its own: its result (or what it raised), or NotAnswering if
    it hasn't ended in `limit_s`. A thread that hasn't is let go of (it can't be ended:
    it's waiting for the drive), and what it returns later is not used."""
    done = threading.Event()
    result: list = []

    def run() -> None:
        try:
            result.append((True, work()))
        except BaseException as exc:                # handed to the caller
            result.append((False, exc))
        finally:
            done.set()
    threading.Thread(target=run, daemon=True, name="profile-check").start()
    if not done.wait(limit_s):
        raise NotAnswering
    ok, value = result[0]
    if not ok:
        raise value
    return value


def _read_profile() -> None:
    """What starting reads first: the profile's lock, the pointer to the profile in use,
    the settings, the start of the word list. What goes wrong here (but not answering)
    is left to the start itself, which says so as it always has."""
    from .. import config, locking, paths
    try:
        root = paths.profile_root()
        if root.exists():
            # The profile's lock first, as starting takes it next: a share answers it
            # itself, where a file read just before may come from the system's cache.
            with locking.profile_guard(root) as guard:
                try:
                    locking.acquire(guard, exclusive=False)
                    locking.release(guard)
                except BlockingIOError:
                    pass                            # a restore holds it: starting says so
            paths.data_dir()
        config.load()
        database = paths.database_file()
        if database.exists():
            with database.open("rb") as source:
                source.read(4096)
    except Exception:                               # noqa: BLE001 - see above
        pass


def check_profile_answers(limit_s: float = PROFILE_LIMIT_S,
                          tell: Callable[[], None] | None = None) -> None:
    """Before anything else reads the profile on this thread: if it doesn't answer in
    `limit_s`, the learner is told (tell(), cant_start() if none) and the app ends."""
    try:
        within(limit_s, _read_profile)
    except NotAnswering:
        (tell or cant_start)()


def cant_start() -> None:
    """The profile didn't answer at startup: say so, and end."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .. import APP_NAME, paths
    folder = paths.profile_root()
    text = (f"{APP_NAME} can't start: its files in {folder} haven't answered for "
            f"{PROFILE_LIMIT_S:.0f} seconds. They may be on a drive or a network share that "
            f"stopped answering. Start {APP_NAME} again once it answers.")
    print(text, file=sys.stderr, flush=True)
    # Qt reads its settings and fonts from the home and config folders, which may be on
    # the share that stopped answering: a local one for this last message.
    os.environ.update(_prompt_env())
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from . import plain_text
    plain_text.install(app)
    QMessageBox.critical(None, APP_NAME, text)
    _quit_now()


def _prompt_env() -> dict[str, str]:
    """The question's process gets a home of its own, on the local temporary folder: the
    learner's may be on the share that stopped answering, and Qt reads its settings and
    fonts from there."""
    from .. import no_telemetry
    home = _prompt_home()
    env = no_telemetry.child_environment(dict(
        os.environ, HOME=home, XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home, XDG_DATA_HOME=home,
        XDG_STATE_HOME=home))
    if "XAUTHORITY" not in env and os.environ.get("HOME"):
        env["XAUTHORITY"] = os.path.join(os.environ["HOME"], ".Xauthority")
    return env


def _prompt_home() -> str:
    """One folder, made once: in the session's own runtime folder (local, and no one else's)
    when there is one, else a new temporary folder removed when the app ends normally."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if os.name != "nt" and os.path.isabs(runtime):
        home = os.path.join(runtime, "dahungariantutor-ask")
        try:
            os.mkdir(home, 0o700)
        except FileExistsError:
            pass
        except OSError:
            home = ""
        try:
            info = os.lstat(home) if home else None
        except OSError:
            info = None
        # Ours, a real folder (not a link someone left there), private.
        if info and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
            if stat.S_IMODE(info.st_mode) != 0o700:
                os.chmod(home, 0o700)
            return home
    home = tempfile.mkdtemp(prefix="dahungariantutor-ask-")
    atexit.register(shutil.rmtree, home, True)
    return home


class StallGuard(QObject):
    """Watches the windows' thread; see the module's notes. `limit_s` and `ask` (the
    question's command) and `on_quit` belong to each guard."""

    def __init__(self, parent: QObject | None = None, limit_s: float = PROFILE_LIMIT_S,
                 ask: list[str] | None = None, on_quit: Callable[[], None] | None = None):
        super().__init__(parent)
        self.limit_s = limit_s
        # A tenth of the limit, at most a second: a stall is still seen within a second of
        # the limit, and an app left in the tray all day isn't woken four times a second.
        self.beat_ms = max(10, min(BEAT_MS, int(limit_s * 100)))
        self.ask = ask or workers.command(sys.executable, ["-I", "-m", "dateacher.gui.stalled"])
        self.on_quit = on_quit or _quit_now
        self.beat = time.monotonic()
        self.question: subprocess.Popen | None = None
        self.asking = False                         # the question is on the screen
        self.asked = 0                              # how many times it asked
        self._answers: queue.Queue[str] = queue.Queue()
        self._quiet_until = 0.0                     # "Wait": not asked again before then
        self._next_start = 0.0                      # a question that ended: not at once again
        self._env: dict[str, str] | None = None
        self._stop = threading.Event()
        self.timer = QTimer(self)
        self.timer.setInterval(self.beat_ms)
        self.timer.timeout.connect(self._beat)
        self.thread = threading.Thread(target=self._watch, daemon=True, name="stall-guard")

    def start(self) -> None:
        """Started while the profile answers: the question's process too (gui/stalled.py
        says why it can't wait until it's needed)."""
        self._env = _prompt_env()
        self._start_question()
        self._beat()
        self.timer.start()
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.timer.stop()
        question = self.question
        if question is not None and question.poll() is None:
            question.kill()

    def _beat(self) -> None:
        self.beat = time.monotonic()

    def _start_question(self) -> None:
        self._next_start = time.monotonic() + self.limit_s
        try:
            question = subprocess.Popen(
                self.ask, env=self._env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            log.error("can't start the question asked if the windows stop answering: %s", exc)
            return
        self.question = question
        threading.Thread(target=self._read_answers, args=(question,), daemon=True,
                         name="stall-guard-answers").start()

    def _read_answers(self, question: subprocess.Popen) -> None:
        for line in question.stdout:
            self._answers.put(line.decode(errors="replace").strip())

    def _tell(self, command: str) -> bool:
        """A line to the question's process (a pipe: it doesn't wait for a share)."""
        question = self.question
        try:
            question.stdin.write(command.encode() + b"\n")
            question.stdin.flush()
            return True
        except (OSError, AttributeError, ValueError):
            return False

    def _watch(self) -> None:
        while not self._stop.wait(self.beat_ms / 1000):
            now = time.monotonic()
            stalled_for = now - self.beat
            while not self._answers.empty():
                answer = self._answers.get()
                if answer == "quit":
                    log.warning("the windows didn't answer for %.0f s: quit, as asked",
                                stalled_for)
                    self.on_quit()
                    return
                self.asking = False                 # wait (or closed)
                self._quiet_until = now + self.limit_s
            alive = self.question is not None and self.question.poll() is None
            if stalled_for < self.limit_s:
                if self.asking:                     # the windows answer again
                    self._tell("hide")
                    self.asking = False
                if not alive and now >= self._next_start:
                    self._start_question()          # gone: another, while all is well
            elif (not self.asking and alive and now >= self._quiet_until
                  and self._tell("ask")):
                self.asking = True
                self.asked += 1


def _quit_now() -> None:
    """Quit without waiting for anything (not even a log's flush): the windows' thread
    may never answer again."""
    os._exit(1)
