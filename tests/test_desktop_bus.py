# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The D-Bus service against a private bus, with fake desktop services on it."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time

import pytest
from jeepney import (
    DBusAddress,
    MessageFlag,
    MessageType,
    new_error,
    new_method_call,
    new_method_return,
)
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection

import conftest
from dateacher.desktop import dbus as dbus_util
from dateacher.desktop import probe
from dateacher.desktop.service import APP_ID, OBJECT_PATH, Listener, Service

pytestmark = pytest.mark.skipif(not shutil.which("dbus-daemon"), reason="needs dbus-daemon")


BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir={folder}</listen>
<policy context="default"><allow send_destination="*" eavesdrop="true"/>
<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
"""


@pytest.fixture
def bus(monkeypatch, tmp_path):
    """A private bus with no service folders: a call can't start a real desktop service
    on it (this computer's screensaver, say). Its socket goes in a folder of its own,
    removed after, in the runtime folder conftest made: a path short enough for a Unix
    socket, and nothing loose in /tmp if the daemon is killed."""
    folder = tempfile.mkdtemp(prefix="bus-", dir=conftest.RUNTIME_DIR)
    conf = tmp_path / "bus.conf"
    conf.write_text(BUS_CONFIG.format(folder=folder))
    proc = subprocess.Popen(["dbus-daemon", f"--config-file={conf}", "--nofork",
                             "--print-address"], stdout=subprocess.PIPE, text=True)
    address = proc.stdout.readline().strip()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
    yield address
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    proc.stdout.close()
    shutil.rmtree(folder, ignore_errors=True)


class FakeNotifications(threading.Thread):
    """org.freedesktop.Notifications, for its Inhibited property (Do Not Disturb)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.conn = open_dbus_connection()
        self.conn.send_and_get_reply(message_bus.RequestName("org.freedesktop.Notifications"))
        self.calls = []
        self.stop = threading.Event()
        self.inhibited = False

    def run(self):
        while not self.stop.is_set():
            try:
                msg = self.conn.receive(timeout=0.05)
            except TimeoutError:
                continue
            except OSError:
                return              # the test's bus has gone
            if msg.header.message_type != MessageType.method_call:
                continue
            member = msg.header.fields.get(3)
            self.calls.append((member, msg.body))
            if member == "Get":
                self.conn.send(new_method_return(msg, "v", (("b", self.inhibited),)))
            else:
                self.conn.send(new_method_return(msg))


class Recorder(Listener):
    def __init__(self):
        self.events = []

    def hotkey_status(self, text):
        self.events.append(("hotkey", text))


def wait_for(cond, limit=5.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_kwin_style_fullscreen_report_reaches_the_service(bus):
    service = Service(Recorder())
    service.start()
    assert service.ready.wait(5)
    caller = open_dbus_connection()
    addr = DBusAddress(OBJECT_PATH, bus_name=APP_ID, interface=APP_ID)
    reply = caller.send_and_get_reply(new_method_call(addr, "ReportFullscreen", "b", (True,)),
                                      timeout=2)
    assert reply.header.message_type == MessageType.error
    assert service.fullscreen is None
    caller.send_and_get_reply(message_bus.RequestName("org.kde.KWin"))
    reply = caller.send_and_get_reply(new_method_call(addr, "ReportFullscreen", "b", (True,)),
                                      timeout=2)
    assert reply.header.message_type == MessageType.method_return
    assert service.fullscreen is True
    caller.send_and_get_reply(new_method_call(addr, "ReportFullscreen", "b", (False,)),
                              timeout=2)
    assert service.fullscreen is False
    service.stop()


def test_probe_reads_dnd_and_survives_missing_services(bus, monkeypatch):
    fake = FakeNotifications()
    fake.inhibited = True
    fake.start()
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    a = probe.probe_dbus("kde", wayland=False)
    assert a.dnd is True
    # Nothing answers for the screensaver or inhibitors: unknown, never an error.
    assert a.locked is None and a.inhibited is None and a.notes
    assert probe.decide(a, 5) == "queue"
    fake.stop.set()


def test_no_bus_at_all_is_not_an_error(monkeypatch):
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/bus")
    a = probe.probe_dbus("kde", wayland=True)
    assert probe.decide(a, 5) == "show" and a.notes
    service = Service(Recorder())
    service.start()
    assert service.ready.wait(5) and not service.owns_name


def test_calls_time_out(bus):
    # A service that never answers: the call gives up within its limit.
    silent = open_dbus_connection()
    silent.send_and_get_reply(message_bus.RequestName("org.example.Silent"))
    conn = dbus_util.connect()
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        dbus_util.call(conn, "org.example.Silent", "/", "org.example.Silent", "Hang",
                       timeout=0.3)
    assert time.monotonic() - started < 2
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] == bus


def test_the_d_bus_thread_is_started_again_when_it_ends(bus, qapp):
    from dateacher.gui.desktop import Desktop
    desktop = Desktop()
    assert desktop.service.ready.wait(5) and desktop.service.connected
    first = desktop.service
    first.conn.sock.shutdown(2)                 # the connection is lost
    assert wait_for(lambda: not first.is_alive())
    assert desktop._service_alive() and desktop.service is not first
    assert desktop.service.ready.wait(5) and desktop.service.connected
    desktop.quit()


class FakeService(threading.Thread):
    """One method on one object, answering with a fixed value."""

    def __init__(self, name, member, signature, value):
        super().__init__(daemon=True)
        self.conn = open_dbus_connection()
        self.conn.send_and_get_reply(message_bus.RequestName(name))
        self.member, self.signature, self.value = member, signature, value
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            try:
                msg = self.conn.receive(timeout=0.05)
            except TimeoutError:
                continue
            except OSError:
                return
            if msg.header.message_type == MessageType.method_call:
                if msg.header.fields.get(3) == self.member:
                    value = self.value(msg) if callable(self.value) else self.value
                    if value is None:
                        self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.UnknownProperty"))
                    else:
                        self.conn.send(new_method_return(msg, self.signature, (value,)))
                else:
                    self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod"))


@pytest.mark.parametrize("kind", ["gnome", "cinnamon", "other"])
def test_wayland_player_fullscreen_and_idle(bus, monkeypatch, kind):
    monkeypatch.setattr(probe, "_gsetting", lambda schema, key: "true")
    inhibitor = FakeService("org.gnome.SessionManager", "IsInhibited", "b", True)
    inhibitor.start()
    calls = []
    properties = {(probe.MPRIS + ".Player", "PlaybackStatus"): ("s", "Playing")}

    def get(msg):
        calls.append((msg.header.fields[1], msg.header.flags, msg.body))
        return properties.get(msg.body)

    player = FakeService(probe.MPRIS + ".Example", "Get", "v", get)
    player.start()
    try:
        def check():
            a = probe.probe_dbus(kind, wayland=True)
            assert a.inhibited
            a.idle_ms = 9 * 60_000
            return a

        a = check()                 # the player doesn't say: watching, and shown
        assert a.playing and a.fullscreen is None and probe.decide(a, 5) == "show"
        properties[probe.MPRIS, "Fullscreen"] = ("b", True)
        a = check()
        assert a.fullscreen is True and probe.decide(a, 5) == "wait"
        properties[probe.MPRIS, "Fullscreen"] = ("b", False)
        a = check()
        assert a.fullscreen is False and probe.decide(a, 5) == "show"
        properties[probe.MPRIS + ".Player", "PlaybackStatus"] = ("s", "Paused")
        a = check()                 # paused, and nothing touched for 9 minutes: away
        assert not a.playing and probe.decide(a, 5) == "wait"
        assert all(path == "/org/mpris/MediaPlayer2" and flags & MessageFlag.no_auto_start
                   and body in properties for path, flags, body in calls)
    finally:
        player.stop.set()
        inhibitor.stop.set()


def test_another_windowed_player_cannot_hide_fullscreen(bus):
    def get(msg):
        return ("s", "Playing") if msg.body[1] == "PlaybackStatus" else ("b", False)

    first = FakeService(probe.MPRIS + ".First", "Get", "v", get)
    second = FakeService(probe.MPRIS + ".Second", "Get", "v",
                         lambda msg: get(msg) if msg.body[1] == "PlaybackStatus" else None)
    first.start()
    second.start()
    try:
        a = probe.probe_dbus("other", wayland=True)
        assert a.playing and a.fullscreen is None and probe.decide(a, 5) == "show"
        second.value = lambda msg: ("b", True) if msg.body[1] == "Fullscreen" else get(msg)
        a = probe.probe_dbus("other", wayland=True)
        assert a.fullscreen is True and probe.decide(a, 5) == "wait"
    finally:
        first.stop.set()
        second.stop.set()


def test_x11_idle_needs_playback_as_well_as_an_inhibitor(bus):
    inhibitor = FakeService("org.gnome.SessionManager", "IsInhibited", "b", True)
    player = FakeService(probe.MPRIS + ".Example", "Get", "v", ("s", "Paused"))
    inhibitor.start()
    player.start()
    try:
        for state, expected in (("Paused", "wait"), ("Playing", "show")):
            player.value = ("s", state)
            a = probe.probe_dbus("other", wayland=False)
            assert a.inhibited and a.fullscreen is None
            a.fullscreen, a.idle_ms = False, 10 * 60_000   # supplied by X11
            assert probe.decide(a, 5) == expected
    finally:
        player.stop.set()
        inhibitor.stop.set()


def test_cinnamon_says_whether_the_screen_is_locked(bus, monkeypatch):
    monkeypatch.setattr(probe, "_gsetting", lambda schema, key: "true")
    # Without Cinnamon's screensaver on the bus, it isn't asked (nor started).
    a = probe.probe_dbus("cinnamon", wayland=False)
    assert a.locked is None
    saver = FakeService("org.cinnamon.ScreenSaver", "GetActive", "b", True)
    saver.start()
    a = probe.probe_dbus("cinnamon", wayland=False)
    assert a.locked is True and probe.decide(a, 5) == "wait"
    saver.stop.set()


def test_cinnamon_on_wayland_says_how_long_you_have_been_away(bus, monkeypatch):
    monkeypatch.setattr(probe, "_gsetting", lambda schema, key: "true")
    idle = FakeService("org.cinnamon.Muffin.IdleMonitor", "GetIdletime", "t", 9 * 60_000)
    idle.start()
    a = probe.probe_dbus("cinnamon", wayland=True)
    assert a.idle_ms == 9 * 60_000 and probe.decide(a, 5) == "wait"
    idle.stop.set()


def test_without_a_session_bus_the_service_and_the_probe_carry_on_quietly(monkeypatch):
    """Started outside a desktop session (no DBUS_SESSION_BUS_ADDRESS): jeepney's
    KeyError ended the service's thread with a traceback; it is "no session bus" now."""
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    with pytest.raises(OSError):
        dbus_util.connect()
    service = Service(Recorder())
    service.start()
    assert service.ready.wait(5) and not service.connected
    service.join(5)
    assert not service.is_alive()
    a = probe.probe_dbus("kde", wayland=True)
    assert any("no session bus" in n for n in a.notes)


def _wakeups(thread: threading.Thread) -> int:
    with open(f"/proc/self/task/{thread.native_id}/status") as f:
        return sum(int(line.split()[1]) for line in f if "ctxt_switches" in line)


def test_an_idle_service_sleeps_until_a_command_or_the_bus_wakes_it(bus):
    """It used to look at its queue four times a second, all day."""
    service = Service(Recorder())
    service.start()
    assert service.ready.wait(5) and service.owns_name
    time.sleep(0.2)
    before = _wakeups(service)
    time.sleep(1.5)
    assert _wakeups(service) - before <= 2
    ran = threading.Event()
    asked = time.monotonic()
    service.submit(ran.set)
    assert ran.wait(1) and time.monotonic() - asked < 0.2      # at once, not at a tick
    stopped = time.monotonic()
    service.stop()
    service.join(2)
    assert not service.is_alive() and time.monotonic() - stopped < 0.5


def test_a_desktop_request_still_gives_up_on_time_with_nothing_on_the_bus(bus):
    rec = Recorder()
    service = Service(rec)
    service.start()
    assert service.ready.wait(5)
    service.submit(lambda: service.pending_requests.__setitem__(
        "/req", (lambda *_: None, time.monotonic() + 0.3)))
    assert wait_for(lambda: ("hotkey", "the desktop didn't answer") in rec.events, limit=2)
    service.stop()
