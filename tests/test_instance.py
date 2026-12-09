# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One DATeacher at a time: where its socket lives, who gets to be it, and what a second
start does when the first one answers, doesn't, or is still starting."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

import pytest

from dateacher import paths
from dateacher.gui import app


@pytest.fixture
def runtime(tmp_path_factory, monkeypatch):
    # Short paths: a socket's must fit in 108 bytes, and tmp_path can be longer.
    folder = tmp_path_factory.mktemp("run")
    folder.chmod(0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(folder))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("data")))
    # Both short folders sit beside this test's own, not in it: the temporary folder the
    # data folder must be in (conftest makes it the test's own) is the run's.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path_factory.getbasetemp()))
    return folder


def test_the_socket_lives_in_the_users_own_runtime_folder(runtime):
    assert app._instance_dir() == runtime


def test_a_runtime_folder_others_can_write_to_is_not_used(runtime):
    runtime.chmod(0o777)                         # never a shared folder like /tmp
    assert app._instance_dir() == paths.data_dir()
    runtime.chmod(0o700)


def test_without_a_runtime_folder_the_data_folder_is_used(runtime, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert app._instance_dir() == paths.data_dir()


def test_a_path_too_long_for_a_socket_is_not_used(runtime, monkeypatch):
    deep = runtime / ("x" * 100)
    deep.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(deep))
    assert app._instance_dir() == paths.data_dir()


def test_two_starts_at_once_make_one_instance(runtime):
    first = app._claim_instance(runtime)
    assert first is not None
    assert app._claim_instance(runtime) is None          # the other start hands over
    os.close(first)                                       # the first one ended
    again = app._claim_instance(runtime)
    assert again is not None
    os.close(again)


def test_fallback_socket_folder_is_private(runtime, monkeypatch):
    fallback = runtime.parent / "fallback"
    monkeypatch.setattr(app, "INSTANCE_FALLBACK", fallback)
    monkeypatch.setattr(paths, "data_dir", lambda: runtime)
    runtime.chmod(0o777)
    try:
        assert app._instance_dir() == fallback
        assert fallback.stat().st_mode & 0o777 == 0o700
        fallback.chmod(0o777)
        assert app._instance_dir() is None
    finally:
        runtime.chmod(0o700)


# A running DATeacher's socket, in a process of its own (a thread would need the GIL,
# which the second start's blocking wait keeps): it answers "ok", says nothing (hung),
# or closes without a word (an older version).
INSTANCE = """
import socket, sys
how, path = sys.argv[1], sys.argv[2]
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(path)
server.listen(1)
print("listening", flush=True)
conn, _ = server.accept()
print(conn.recv(100).decode().strip(), flush=True)
if how == "answers":
    conn.sendall(b"ok\\n")
if how != "hung":
    conn.close()
sys.stdin.read()
"""


class Instance:
    def __init__(self, path, how):
        self.proc = subprocess.Popen([sys.executable, "-c", INSTANCE, how, str(path)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout.readline().strip() == "listening"

    def got(self) -> str:
        return self.proc.stdout.readline().strip()

    def end(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(timeout=5)


@pytest.mark.parametrize("how,result", [("answers", "ok"), ("older", "ok"),
                                        ("hung", "silent")])
def test_a_second_start_hears_whether_the_running_one_took_it(qapp, runtime, how, result):
    name = runtime / app.INSTANCE_NAME
    instance = Instance(name, how)
    assert app._send_to_running(str(name), "lesson-now", 300) == result
    assert instance.got() == "lesson-now"
    instance.end()


def test_nothing_listening(qapp, runtime):
    assert app._send_to_running(str(runtime / app.INSTANCE_NAME), "show", 300) == "none"


def test_lesson_now_to_a_hung_instance_is_an_error(qapp, runtime, capsys):
    name = runtime / app.INSTANCE_NAME
    instance = Instance(name, "hung")
    assert app._hand_over(str(name), "lesson-now", limit=0.3) == 1
    assert "isn't answering" in capsys.readouterr().err
    instance.end()
    other = Instance(runtime / "other", "answers")
    assert app._hand_over(str(runtime / "other"), "lesson-now", limit=5) == 0
    other.end()


def test_a_crash_writes_no_core_and_isnt_handed_to_a_crash_collector():
    import subprocess
    import sys
    # A limit of 1: the kernel hands a crash to a collector (systemd-coredump) at 0.
    out = subprocess.run(
        [sys.executable, "-c", "import resource; from dateacher.__main__ import _no_core_dumps;"
         " _no_core_dumps(); print(resource.getrlimit(resource.RLIMIT_CORE))"],
        capture_output=True, text=True, timeout=60, check=True)
    assert out.stdout.strip() == "(1, 1)"
