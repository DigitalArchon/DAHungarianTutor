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
    MessageType,
    new_error,
    new_method_call,
    new_method_return,
    new_signal,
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
    """org.freedesktop.Notifications: records Notify, can send the signals back. While
    `hold` is set it keeps Notify's reply back (a busy desktop); `refuse` answers with
    an error."""

    def __init__(self):
        super().__init__(daemon=True)
        self.conn = open_dbus_connection()
        self.conn.send_and_get_reply(message_bus.RequestName("org.freedesktop.Notifications"))
        self.calls = []
        self.stop = threading.Event()
        self.inhibited = False
        self.hold = threading.Event()
        self.held = []
        self.refuse = False

    def run(self):
        while not self.stop.is_set():
            while self.held and not self.hold.is_set():
                self.conn.send(new_method_return(self.held.pop(0), "u", (42,)))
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
            if member == "Notify" and self.refuse:
                self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.Failed"))
            elif member == "Notify" and self.hold.is_set():
                self.held.append(msg)
            elif member == "Notify":
                self.conn.send(new_method_return(msg, "u", (42,)))
            elif member == "Get":
                self.conn.send(new_method_return(msg, "v", (("b", self.inhibited),)))
            else:
                self.conn.send(new_method_return(msg))

    def emit(self, member, signature, body):
        addr = DBusAddress("/org/freedesktop/Notifications",
                           interface="org.freedesktop.Notifications")
        self.conn.send(new_signal(addr, member, signature, body))


class Recorder(Listener):
    def __init__(self):
        self.events = []

    def notification_action(self, nid, action):
        self.events.append(("action", nid, action))

    def notification_closed(self, nid, reason):
        self.events.append(("closed", nid, reason))

    def hotkey_status(self, text):
        self.events.append(("hotkey", text))


def wait_for(cond, limit=5.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_notifications_round_trip(bus):
    fake = FakeNotifications()
    fake.start()
    rec = Recorder()
    service = Service(rec)
    service.start()
    assert service.ready.wait(5) and service.owns_name
    ids = []
    service.notify("DAHungarianTutor lesson", "kutya → ?", [("answer", "Answer now")],
                   done=ids.append)
    assert wait_for(lambda: ids == [42])
    member, body = fake.calls[0]
    assert member == "Notify" and body[3] == "DAHungarianTutor lesson" and body[5] == ["answer",
                                                                                "Answer now"]
    assert body[6]["desktop-entry"] == ("s", APP_ID)
    fake.emit("ActionInvoked", "us", (42, "answer"))
    fake.emit("NotificationClosed", "uu", (42, 2))
    assert wait_for(lambda: len(rec.events) == 2)
    assert rec.events == [("action", 42, "answer"), ("closed", 42, 2)]
    service.stop()
    fake.stop.set()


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


def test_a_slow_notification_server_is_waited_for_without_holding_anything_up(bus):
    fake = FakeNotifications()
    fake.hold.set()
    fake.start()
    service = Service(Recorder())
    service.start()
    assert service.ready.wait(5)
    ids, failures = [], []
    service.notify("DAHungarianTutor lesson", "kutya → ?", [], done=ids.append,
                   failed=failures.append)
    assert wait_for(lambda: fake.held)
    service.close_notification(7)               # the thread carries on meanwhile
    assert wait_for(lambda: ("CloseNotification", (7,)) in fake.calls)
    fake.hold.clear()                           # the desktop answers, late
    assert wait_for(lambda: ids == [42]) and not failures
    service.stop()
    fake.stop.set()


def test_a_refused_notification_is_reported(bus):
    fake = FakeNotifications()
    fake.refuse = True
    fake.start()
    service = Service(Recorder())
    service.start()
    assert service.ready.wait(5)
    ids, failures = [], []
    service.notify("DAHungarianTutor lesson", "kutya → ?", [], done=ids.append,
                   failed=failures.append)
    assert wait_for(lambda: failures == ["org.freedesktop.DBus.Error.Failed"]) and not ids
    service.stop()
    fake.stop.set()


def test_the_d_bus_thread_is_started_again_when_it_ends(bus, qapp):
    from dateacher.gui.desktop import Desktop
    fake = FakeNotifications()
    fake.start()
    desktop = Desktop()
    assert desktop.service.ready.wait(5) and desktop.service.connected
    first = desktop.service
    first.conn.sock.shutdown(2)                 # the connection is lost
    assert wait_for(lambda: not first.is_alive())
    sent = []
    desktop.sent.connect(lambda token, nid: sent.append(nid))
    assert desktop.notify("DAHungarianTutor lesson", "kutya → ?", []) is not None
    assert desktop.service is not first
    assert wait_for(lambda: (qapp.processEvents(), sent)[1] == [42])
    desktop.quit()
    fake.stop.set()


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
                    self.conn.send(new_method_return(msg, self.signature, (self.value,)))
                else:
                    self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod"))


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
