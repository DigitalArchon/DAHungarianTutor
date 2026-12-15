# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import os

import pytest

from dateacher import debt
from dateacher.desktop import entries, kwin, probe
from dateacher.desktop.service import portal_trigger
from dateacher.desktop.x11 import parse_hotkey


@pytest.mark.parametrize("activity,expected", [
    (probe.Activity(), "show"),
    (probe.Activity(fullscreen=True), "wait"),
    (probe.Activity(inhibited=True), "show"),             # fullscreen unknown: shown
    (probe.Activity(playing=True), "show"),
    (probe.Activity(playing=True, inhibited=True, idle_ms=1_800_000), "show"),  # watching
    (probe.Activity(inhibited=True, fullscreen=False), "show"),
    (probe.Activity(inhibited=True, fullscreen=False, idle_ms=1_800_000), "wait"),
    (probe.Activity(playing=True, fullscreen=False, idle_ms=1_800_000), "wait"),
    (probe.Activity(playing=True, inhibited=True, fullscreen=False, idle_ms=1_800_000), "show"),
    (probe.Activity(playing=True, inhibited=True, fullscreen=False, dnd=True), "queue"),
    (probe.Activity(playing=True, inhibited=True, fullscreen=False, locked=True), "wait"),
    (probe.Activity(inhibited=True, fullscreen=True), "wait"),
    (probe.Activity(dnd=True, fullscreen=True), "wait"),    # Plasma's DND for fullscreen
    (probe.Activity(dnd=True), "queue"),
    (probe.Activity(locked=True, dnd=True), "wait"),
    (probe.Activity(locked=True, inhibited=True), "wait"),
    (probe.Activity(idle_ms=6 * 60_000), "wait"),
    (probe.Activity(idle_ms=4 * 60_000), "show"),
])
def test_decide(activity, expected):
    assert probe.decide(activity, idle_pause_minutes=5) == expected


def test_slow_players_share_one_timeout(monkeypatch):
    from types import SimpleNamespace

    names = [f"{probe.MPRIS}.Player{i}" for i in range(20)]
    elapsed = 0.0

    def slow(*args, timeout, auto_start):
        nonlocal elapsed
        assert not auto_start and timeout > 0
        elapsed += timeout
        raise TimeoutError

    monkeypatch.setattr(probe, "time", SimpleNamespace(monotonic=lambda: elapsed))
    monkeypatch.setattr(probe.dbus, "call", lambda *args, **kwargs: (names,))
    monkeypatch.setattr(probe.dbus, "get_property", slow)
    activity = probe.Activity(inhibited=True)
    probe._players(None, activity, check_fullscreen=True)
    assert elapsed == pytest.approx(probe.PLAYER_BUDGET)
    assert not activity.playing and activity.fullscreen is None
    assert probe.decide(activity, 5) == "show"            # slow players don't hold it back


def test_debt_order_and_nothing_dropped(conn):
    for item in range(1, 6):
        debt.add(conn, item, False)
    debt.add(conn, 4, False)                        # already owed: not twice
    assert [e["item"] for e in debt.load(conn)] == [1, 2, 3, 4, 5]
    assert debt.pop(conn)["item"] == 1
    for _ in range(40):                             # a long silence: all of it is kept
        debt.add(conn, None, False)                 # placeholders do add up
    assert debt.count(conn) == 44
    assert [e["item"] for e in debt.load(conn)][:5] == [2, 3, 4, 5, None]


def test_hotkey_parsing():
    assert parse_hotkey("Meta+H") == (64, "h")
    assert parse_hotkey("Ctrl+Alt+F9") == (4 | 8, "F9")
    assert parse_hotkey("Hyper+H") is None
    assert portal_trigger("Meta+H") == "LOGO+h"
    assert portal_trigger("Ctrl+Shift+L") == "CTRL+SHIFT+l"


def test_kwin_script_names_the_app_and_corner():
    text = kwin.script_text("top-left")
    assert '"org.digitalarchon.DATeacher"' in text and '"top-left"' in text
    assert "skipTaskbar = true" in text and "ReportFullscreen" in text


def test_desktop_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("APPIMAGE", "/opt/apps/DAHungarianTutor x.AppImage")
    entries.ensure_app_entry()
    text = entries.app_entry_path().read_text()
    assert 'Exec="/opt/apps/DAHungarianTutor x.AppImage"' in text and "NoDisplay=true" in text
    assert "Name=DAHungarianTutor\n" in text and "StartupWMClass=DAHungarianTutor\n" in text
    assert entries.icon_path().read_bytes().startswith(b"<svg")
    assert not entries.autostart_enabled()
    entries.set_autostart(True)
    assert entries.autostart_enabled() and "NoDisplay" not in entries.autostart_path().read_text()
    entries.set_autostart(False)
    assert not entries.autostart_enabled()


def _exec(path):
    return next(line for line in path.read_text().splitlines() if line.startswith("Exec="))


def test_start_at_login_follows_the_appimage_to_its_new_version(monkeypatch):
    monkeypatch.setenv("APPIMAGE", "/home/u/Apps/DAHungarianTutor-0.1.0-x86_64.AppImage")
    entries.refresh_autostart()
    assert not entries.autostart_enabled()          # off stays off
    entries.set_autostart(True)
    monkeypatch.setenv("APPIMAGE", "/home/u/Apps/DAHungarianTutor-0.2.0-x86_64.AppImage")
    entries.ensure_app_entry()
    entries.refresh_autostart()                     # what each start does
    assert _exec(entries.autostart_path()) == f"Exec={os.environ['APPIMAGE']}"
    assert _exec(entries.app_entry_path()) == _exec(entries.autostart_path())


@pytest.mark.parametrize("path,line", [
    ("/home/u/100%/D.AppImage", "Exec=/home/u/100%%/D.AppImage"),
    ("/home/u/50% off (new)/D.AppImage", 'Exec="/home/u/50%% off (new)/D.AppImage"'),
    ("/home/u/a$b`c/D.AppImage", r'Exec="/home/u/a\\$b\\`c/D.AppImage"'),
])
def test_exec_follows_the_desktop_entry_quoting(monkeypatch, path, line):
    # Checked against GLib's own reading (GKeyFile, then g_shell_parse_argv).
    monkeypatch.setenv("APPIMAGE", path)
    assert line in entries.entry(hidden=True).splitlines()


class FakeGsettings:
    def __init__(self, listed="@as []"):
        self.values = {("org.cinnamon.desktop.keybindings", "custom-list"): listed}
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "get":
            return self.values[(args[1], args[2])]
        if args[0] == "set":
            self.values[(args[1], args[2])] = args[3]
        return ""


def test_cinnamon_shortcut_written_and_removed(monkeypatch):
    from dateacher.desktop import keybindings as kb
    fake = FakeGsettings("['custom0', 'custom1']")
    monkeypatch.setattr(kb, "_run", fake)
    monkeypatch.setenv("APPIMAGE", "/apps/My Apps/DAHungarianTutor.AppImage")
    assert kb.apply("Meta+H").startswith("bound: Meta+H")
    item = f"{kb.ITEM_SCHEMA}:{kb.BASE}/{kb.ENTRY}/"
    assert fake.values[(item, "binding")] == "['<Super>h']"
    # The shell-quoted path, then quoted again as GVariant text.
    assert fake.values[(item, "command")] == (
        r"'\'/apps/My Apps/DAHungarianTutor.AppImage\' --lesson-now'")
    listed = fake.values[("org.cinnamon.desktop.keybindings", "custom-list")]
    assert listed == f"['custom0', 'custom1', '{kb.ENTRY}', '__dummy__']"
    # Applied again: the user's own entries kept, ours once, the dummy toggled off.
    fake.values[("org.cinnamon.desktop.keybindings", "custom-list")] = listed
    kb.apply("Ctrl+Alt+L")
    assert fake.values[(item, "binding")] == "['<Primary><Alt>l']"
    assert fake.values[("org.cinnamon.desktop.keybindings", "custom-list")] == (
        f"['custom0', 'custom1', '{kb.ENTRY}']")
    assert kb.apply("") == "off"
    assert ["reset-recursively", item] in fake.calls
    assert kb.ENTRY not in fake.values[("org.cinnamon.desktop.keybindings", "custom-list")]


def test_gtk_accel():
    from dateacher.desktop.keybindings import gtk_accel
    assert gtk_accel("Meta+H") == "<Super>h"
    assert gtk_accel("Ctrl+Shift+F5") == "<Primary><Shift>F5"
    with pytest.raises(ValueError):
        gtk_accel("Hyper+H")


def test_a_failing_d_bus_handler_does_not_end_the_service_thread(monkeypatch):
    from dateacher.desktop import dbus
    from dateacher.desktop.service import Service

    class Quiet:
        def __getattr__(self, name):
            return lambda *a: None

    service = Service(Quiet())

    def fails(msg):
        raise dbus.DBusError("org.freedesktop.DBus.Error.NoReply", "BindShortcuts timed out")

    monkeypatch.setattr(service, "_dispatch", fails)
    service._safely(object())            # logged, not raised


def test_a_portal_that_never_answers_is_given_up(monkeypatch):
    import time

    from dateacher.desktop import service as svc

    said = []

    class Listener(svc.Listener):
        def hotkey_status(self, text):
            said.append(text)

    class Conn:
        unique_name = ":1.5"

    service = svc.Service(Listener())
    service.conn = Conn()
    monkeypatch.setattr(svc.dbus, "call", lambda *a, **k: ())
    service._ask_portal("CreateSession", "a{sv}", ({},), "late", lambda code, r: said.append(code))
    service._ask_portal("BindShortcuts", "a{sv}", ({},), "fresh", lambda code, r: said.append(code))
    (path, (_then, give_up)), _ = service.pending_requests.items()
    assert give_up - time.monotonic() == pytest.approx(svc.PORTAL_ANSWER_TIMEOUT, abs=5)
    service.pending_requests[path] = (_then, time.monotonic() - 1)   # its time is up
    service._expire_requests()
    assert said == ["the desktop didn't answer"] and len(service.pending_requests) == 1
