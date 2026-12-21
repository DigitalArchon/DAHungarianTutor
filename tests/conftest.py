# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import atexit
import ipaddress
import os
import shutil
import socket
import sys
import tempfile

# Before Qt loads: tests never open windows on the desktop of whoever runs them.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Nor do they reach the real session bus: no notifications on the user's desktop,
# no shortcuts or KWin scripts registered there. Tests that need a bus start
# a private one (see test_desktop_bus.py).
os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent/dateacher-test-bus"
# Nor the session's sound server or input method. Each test process gets a runtime
# folder of its own, empty, where PipeWire and PulseAudio find no server (Qt then
# plays into nothing), and Qt's plain compose input instead of IBus or fcitx, which
# have buses of their own. The folder goes when the process ends.
RUNTIME_DIR = tempfile.mkdtemp(prefix="dateacher-test-")
atexit.register(shutil.rmtree, RUNTIME_DIR, True)
for _name in ("XDG_RUNTIME_DIR", "PIPEWIRE_RUNTIME_DIR", "PULSE_RUNTIME_PATH"):
    os.environ[_name] = RUNTIME_DIR
os.environ["PULSE_SERVER"] = f"unix:{RUNTIME_DIR}/no-pulseaudio"
os.environ["PIPEWIRE_REMOTE"] = f"{RUNTIME_DIR}/no-pipewire"
os.environ["QT_IM_MODULE"] = os.environ["QT_IM_MODULES"] = "compose"
os.environ["IBUS_ADDRESS"] = "unix:path=/nonexistent/dateacher-test-ibus"
# And never spend money: no API keys from the environment reach a test.
for _name in [n for n in os.environ if n.startswith("DATEACHER_") and n.endswith("_API_KEY")]:
    del os.environ[_name]

import pytest  # noqa: E402

from dateacher import db  # noqa: E402
from dateacher.anki.model import Card, Note, Review  # noqa: E402

# -- no network ------------------------------------------------------------------------
# Tests talk only to loopback stubs and Unix sockets. Anything else (a name to look
# up, an address beyond this machine, a Qt request to one) is refused, and the test
# that tried fails even if the code under test took the refusal for a network error.

_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
_reached_out: list[str] = []


class NetworkBlocked(OSError):
    pass


def _is_local(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    host = str(host).strip("[]").split("%")[0].lower()
    if host in _LOCAL_NAMES or host == "":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _refuse(what: str):
    _reached_out.append(what)
    raise NetworkBlocked(f"tests don't reach the network: {what}")


def _check_address(sock, address) -> None:
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        host = address[0] if isinstance(address, tuple) else address
        if not _is_local(host):
            _refuse(f"connect to {address!r}")


def _guard(original, check):
    def guarded(*args, **kwargs):
        check(*args, **kwargs)
        return original(*args, **kwargs)
    guarded.__wrapped__ = original
    return guarded


def _check_lookup(host, *args, **kwargs) -> None:
    if not _is_local(host):
        _refuse(f"look up {host!r}")


socket.socket.connect = _guard(socket.socket.connect, _check_address)
socket.socket.connect_ex = _guard(socket.socket.connect_ex, _check_address)
socket.socket.sendto = _guard(
    socket.socket.sendto, lambda sock, data, *rest: _check_address(sock, rest[-1]))
socket.getaddrinfo = _guard(socket.getaddrinfo, _check_lookup)
socket.gethostbyname = _guard(socket.gethostbyname, _check_lookup)
socket.gethostbyname_ex = _guard(socket.gethostbyname_ex, _check_lookup)


def _guard_qt_network() -> None:
    """Qt's requests go through its own sockets: check each one's address as it's made."""
    from PySide6.QtNetwork import QNetworkAccessManager

    def check(manager, request, *rest) -> None:
        url = request.url()
        if url.scheme() in ("http", "https") and not _is_local(url.host()):
            _refuse(f"Qt request to {url.toString()}")

    for name in ("get", "head", "post", "put", "deleteResource", "sendCustomRequest"):
        setattr(QNetworkAccessManager, name,
                _guard(getattr(QNetworkAccessManager, name), check))


_guard_qt_network()


@pytest.fixture(autouse=True)
def _no_network():
    _reached_out.clear()
    yield
    if _reached_out:
        pytest.fail("the test tried to reach the network: " + "; ".join(_reached_out),
                    pytrace=False)


@pytest.fixture(scope="session")
def qapp_cls():
    """The tests' application, made as the app makes its own (app.run): labels are plain
    text unless made rich on purpose, and tooltips show what they're given."""
    from PySide6.QtWidgets import QApplication

    from dateacher.gui import plain_text

    class App(QApplication):
        def __init__(self, args):
            super().__init__(args)
            plain_text.install(self)

    return App


@pytest.fixture(autouse=True)
def _users_environment_is_this_tests(monkeypatch):
    """What the app opens for the learner gets the environment as it was before the package
    sealed its own (no_telemetry.user_environment): in a test, the environment as the test
    sets it. A test of the kept copy itself sets one of its own."""
    from dateacher import no_telemetry
    monkeypatch.setattr(no_telemetry, "_BEFORE", None)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """No test ever reads or writes the real config or word list."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    # Temporary files and folders the code makes go in the test's own folder, which
    # pytest clears, never loose in /tmp (a test can end before the code tidies up).
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    if os.name == "nt":
        # A Windows login entry lives in the registry, outside the test profile.
        from dateacher.desktop import windows
        login = {}
        monkeypatch.setattr(windows, "login_entry", lambda: login.get("command", ""))
        monkeypatch.setattr(windows, "set_login", lambda on: login.update(
            command=windows.login_command() if on else ""))
    # Nor the real keyring (the settings dialog asks it which keys are stored).
    import keyring
    from keyring.backends import null
    monkeypatch.setattr(keyring, "get_keyring", lambda: null.Keyring())
    keyring.set_keyring(null.Keyring())


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()


def lessons_done(conn) -> None:
    """As for a learner who has done every grammar lesson. The course's grammar starts in
    its lessons, so a point opens by itself only when its lesson is done (one added to a
    lesson since, say): the tests of how a point opens start from here."""
    from dateacher.grammar import course
    db.set_state(conn, course.DONE, db.dumps([lesson.key for lesson in course.load()]))


def in_trouble(conn, key: str = "vowel_harmony") -> int:
    """The learner has met the grammar point and missed a question on it just now: the
    exercise writer writes only for such points (factory.troubled_points). Returns its
    item."""
    item = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE i.kind='grammar' AND g.key=?", (key,)).fetchone()[0]
    from dateacher import srs
    stamp = db.iso(db.now())
    conn.execute("UPDATE items SET fsrs_state=coalesce(fsrs_state, ?), "
                 "introduced_at=coalesce(introduced_at, ?) WHERE id=?",
                 (srs.introduce().to_json(), stamp, item))
    conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, user_answer, result, "
                 "mode) VALUES(?, ?, ?, 'x', 'wrong', 'grammar')", (item, stamp, stamp))
    return item


def close_controller(c) -> None:
    """A test's Controller, finished with: deleted before its database closes, so its
    timers and connections go with it and nothing of it runs in a later test (a desktop
    check answering late, a retry timer), as a serial run would show."""
    import shiboken6

    from dateacher import lessons
    c.timer.stop()
    lessons.question_open(c, None)      # its open question no longer keeps the dictionary
    # As quit() does: no decoder thread may still be working on a file when the player
    # is deleted (one playing a voice just made crashed the worker now and then).
    c.audio.release()
    c.window.recorder.release()
    for name in ("alphabet_window", "course_window"):
        if (window := getattr(c, name, None)) is not None:
            window.audio.release()
    if (window := getattr(c, "course_window", None)) is not None:
        window.recorder.release()
    if (window := getattr(c, "conversation_window", None)) is not None:
        window.release()
    c.window.hide()
    c.tray.hide()
    conn = c.conn
    shiboken6.delete(c)
    conn.close()


def note(nid, notetype, deck, fields, reviews=(), ivl=0, ord_=0, ctype=None):
    ctype = (2 if reviews or ivl else 0) if ctype is None else ctype
    return Note(note_id=nid, notetype=notetype, fields=dict(fields), tags=[],
                cards=[Card(nid * 10, ord_, deck, ctype, ivl, len(reviews), 0,
                            [Review(*r) for r in reviews])])


# Shapes copied from real shared decks (field names and HTML as Anki stores them).
def magyarok(nid, word, forms, en, sentence="", pos="fn", audio="hypertts-abc.mp3",
             deck="MagyarOK+::MagyarOK A1+::MagyarOK A1+: 1. Lecke", **kw):
    return note(nid, "MagyarOK+", deck, {
        "Szó": word, "Toldalékok": forms, "Forditás": en, "Mondat": sentence,
        "Szófaj": pos, "Audio": f"[sound:{audio}]" if audio else ""}, **kw)


def top2000(nid, en, hu, pos="n", examples="<br><br>", deck="Hungarian top 2000", **kw):
    front = f"{en} <i>({pos})</i><br><img src='https://example.org/thumb/{nid}_192square.jpg'>"
    return note(nid, "Basic + Note", deck, {"Front": front, "Back": hu, "Note": examples}, **kw)


def fsi(nid, hu, en, deck="Hungarian FSI I Vocab and Basic Sentences", **kw):
    return note(nid, "Basic Audio", deck, {
        "Expression": hu, "Audio": f"[sound:Hungarian_FSI_1_{nid}.mp3]", "Meaning": en}, **kw)


def core100(nid, hu, en, swapped=False, deck="Hungarian Core 100", **kw):
    hu_side = f"{hu}[sound:{nid}.mp3]"
    en_side = f"<img src='{nid}_96square.jpg'><br><br>{en}"
    front, back = (en_side, hu_side) if swapped else (hu_side, en_side)
    return note(nid, "Basic-2e165", deck, {"Front": front, "Back": back}, **kw)


def easy(nid, hu, en, deck="Hungarian easy", **kw):
    return note(nid, "Basic-90d1b", deck, {"Front": hu, "Back": en}, **kw)


@pytest.fixture
def fake_mic(monkeypatch):
    """A microphone that 'records' whatever the test puts in."""
    from PySide6 import QtMultimedia

    from dateacher.gui import recorder

    def start(self):
        self.format = QtMultimedia.QAudioFormat()
        self.format.setSampleRate(16000)
        self.format.setChannelCount(1)
        self.format.setSampleFormat(QtMultimedia.QAudioFormat.SampleFormat.Int16)
        self._incoming = bytearray()
        self.source = object()
        self.started.emit()

    monkeypatch.setattr(recorder.Recorder, "start", start)
    monkeypatch.setattr(recorder.Recorder, "available", staticmethod(lambda: True))
    monkeypatch.setattr(recorder.Recorder, "_drop_source",
                        lambda self: setattr(self, "source", None))
    played = []
    monkeypatch.setattr(recorder.Recorder, "play", lambda self: played.append(self.seconds()))
    return played


@pytest.fixture
def stuck_import(tmp_path, monkeypatch):
    """A read that never finishes. Windows has no filesystem FIFOs, so block
    the first worker on its input pipe there. Later imports run as usual."""
    from dateacher.gui import workers
    path = tmp_path / "stuck.colpkg"
    if os.name == "nt":
        path.touch()
        original = workers.command

        def blocked(executable, args):
            monkeypatch.setattr(workers, "command", original)
            return [sys._base_executable, "-I", "-c", "import sys; sys.stdin.buffer.read()"]

        monkeypatch.setattr(workers, "command", blocked)
    else:
        os.mkfifo(path)
    return path


FAKE_PIPER = """
import os, sys, threading, wave
sys.stdin.buffer.read()
if "SLEEP" in os.environ:
    threading.Event().wait(float(os.environ["SLEEP"]))
with wave.open(sys.argv[sys.argv.index("--output_file") + 1], "wb") as out:
    out.setparams((1, 2, 16000, 0, "NONE", ""))
    out.writeframes(bytes(2000))
"""


@pytest.fixture
def fake_piper(monkeypatch):
    from types import SimpleNamespace

    from dateacher import proc
    from dateacher.tts import piper

    def invoke(args, **kwargs):
        return proc.run([sys._base_executable, "-I", *args], **kwargs)

    monkeypatch.setattr(piper, "proc", SimpleNamespace(run=invoke, TimedOut=proc.TimedOut))
    exe = piper.binary()
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(FAKE_PIPER)
    for name in ("hu_HU-anna-medium", "hu_HU-imre-medium"):
        piper.voice_file(name).parent.mkdir(parents=True, exist_ok=True)
        piper.voice_file(name).write_bytes(b"model")
        piper.voice_file(name).with_suffix(".onnx.json").write_text("{}")
    return exe


@pytest.fixture(autouse=True)
def _no_shipped_deck(monkeypatch, tmp_path):
    """The shipped deck (resources/deck.jsonl) stays out of tests, which make their own:
    the factory would otherwise install its hundreds of cards into every test profile."""
    from dateacher import deck, fsi
    monkeypatch.setattr(deck, "cards_file", lambda: tmp_path / "no-deck.jsonl")
    monkeypatch.setattr(fsi, "data_file", lambda: tmp_path / "no-fsi.jsonl")


@pytest.fixture(autouse=True)
def _no_dialog_left_open():
    """A question a test left open (the first start's add-ons or AI note, shown a few
    seconds later) would sit over the next tests in a serial run: hidden after each."""
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtWidgets import QApplication, QDialog
    app = QApplication.instance()
    if app is None:
        return
    for widget in app.topLevelWidgets():
        if isinstance(widget, QDialog) and widget.isVisible():
            widget.hide()                     # no answer given: nothing it would do runs
            widget.deleteLater()
