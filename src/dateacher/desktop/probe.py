# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the user is doing right now, and what that means for a lesson.

  locked, or idle for a while  -> wait until they're back (a video playing, which blocks
                                  the screensaver, means they're watching, not away)
  fullscreen                   -> wait until it ends, then show the window
  Do Not Disturb               -> queue it silently (the tray shows the count)
  otherwise                    -> show the lesson window

The D-Bus questions run on a worker thread (probe_dbus); the X11 ones on
the GUI thread (x11.py). If fullscreen is unknown during playback or while
the screen is held awake, wait and check again.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field

from .. import proc

if os.name != "nt":
    from . import dbus, kwin

log = logging.getLogger(__name__)
SUBPROCESS_TIMEOUT = 2.0
MPRIS = "org.mpris.MediaPlayer2"
PLAYER_PATH = "/org/mpris/MediaPlayer2"
PLAYER_BUDGET = 1.0             # seconds for all players together
CINNAMON_SS = ("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver",
               "org.cinnamon.ScreenSaver")
MUFFIN_IDLE = ("org.cinnamon.Muffin.IdleMonitor", "/org/cinnamon/Muffin/IdleMonitor/Core",
               "org.cinnamon.Muffin.IdleMonitor")


@dataclass
class Activity:
    fullscreen: bool | None = None
    inhibited: bool | None = None
    dnd: bool | None = None
    idle_ms: int | None = None
    locked: bool | None = None
    notes: list[str] = field(default_factory=list)
    playing: bool = False

    @property
    def possible_fullscreen(self) -> bool:
        return self.fullscreen is None and (self.playing or bool(self.inhibited))


def desktop_kind() -> str:
    if os.name == "nt":
        return "windows"
    names = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    for kind in ("kde", "cinnamon", "gnome"):
        if kind in names:
            return kind
    if "x-cinnamon" in names:
        return "cinnamon"
    return "other"


def decide(a: Activity, idle_pause_minutes: int) -> str:
    """show | wait | queue

    Fullscreen comes before Do Not Disturb: Plasma turns Do Not Disturb on for
    fullscreen windows, and the lesson should come once that ends, not be held back."""
    # A background job can hold the screen awake. Require playback as well.
    watching = a.inhibited and a.playing
    away = a.idle_ms is not None and a.idle_ms >= idle_pause_minutes * 60_000 and not watching
    if a.locked or away or a.fullscreen or a.possible_fullscreen:
        return "wait"
    if a.dnd:
        return "queue"
    return "show"


def _try(a: Activity, what: str, fn):
    try:
        return fn()
    except (OSError, TimeoutError, ValueError, IndexError, dbus.DBusError,
            proc.TimedOut) as exc:
        a.notes.append(f"{what}: {exc}")
        return None


def _gsetting(schema: str, key: str) -> str:
    done = proc.run(["gsettings", "get", schema, key], timeout=SUBPROCESS_TIMEOUT)
    if done.returncode != 0:
        raise OSError(f"gsettings get {schema} {key} failed")
    return done.stdout.decode(errors="replace").strip()


def _players(conn, a: Activity, *, check_fullscreen: bool) -> None:
    """Ask running players only for playback and, where needed, fullscreen.

    A player can exit between ListNames and Get. Never launch it. A windowed
    player can't vouch for a second player that didn't answer.
    """
    deadline = time.monotonic() + PLAYER_BUDGET
    names = _try(a, "players", lambda: dbus.call(
        conn, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
        "ListNames", timeout=PLAYER_BUDGET)[0])
    if not names:
        return

    def read(name: str, interface: str, prop: str):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            return dbus.get_property(conn, name, PLAYER_PATH, interface, prop,
                                     timeout=min(remaining, 0.25), auto_start=False)
        except (OSError, ValueError, IndexError, TypeError, KeyError, dbus.DBusError):
            return None

    unknown = False
    for name in names:
        if not name.startswith(MPRIS + "."):
            continue
        status = read(name, MPRIS + ".Player", "PlaybackStatus")
        if status == "Playing":
            a.playing = True
            if not check_fullscreen:
                return
        elif status == "Stopped":
            continue
        elif status != "Paused":
            unknown = True
        if not check_fullscreen:
            continue
        fullscreen = read(name, MPRIS, "Fullscreen")
        if fullscreen is True:
            a.fullscreen = True
            return
        if status == "Playing" and fullscreen is not False:
            unknown = True
    if check_fullscreen and a.playing and not unknown:
        a.fullscreen = False


def probe_dbus(kind: str, wayland: bool, corner: str = "bottom-right",
               kwin_fullscreen=None) -> Activity:
    """Ask the desktop over D-Bus. Runs on a worker thread; every call has a timeout."""
    a = Activity()
    try:
        conn = dbus.connect()
    except (OSError, ValueError, TimeoutError) as exc:
        a.notes.append(f"no session bus: {exc}")
        return a
    try:
        ss = ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
              "org.freedesktop.ScreenSaver")
        if kind == "cinnamon" and _try(a, "cinnamon screensaver",
                                       lambda: dbus.has_owner(conn, CINNAMON_SS[0])):
            # Cinnamon answers the freedesktop GetActive with "not implemented".
            a.locked = _try(a, "locked", lambda: bool(dbus.call(
                conn, *CINNAMON_SS, "GetActive")[0]))
        else:
            a.locked = _try(a, "locked", lambda: bool(dbus.call(conn, *ss, "GetActive")[0]))
        if kind == "kde":
            a.inhibited = _try(a, "inhibit", lambda: bool(dbus.call(
                conn, "org.freedesktop.PowerManagement.Inhibit",
                "/org/freedesktop/PowerManagement/Inhibit",
                "org.freedesktop.PowerManagement.Inhibit", "HasInhibit")[0]))
            if not a.inhibited:
                # Plasma's own record: 4 = the screen may not dim or blank (video players).
                a.inhibited = _try(a, "policy", lambda: bool(dbus.call(
                    conn, "org.kde.Solid.PowerManagement",
                    "/org/kde/Solid/PowerManagement/PolicyAgent",
                    "org.kde.Solid.PowerManagement.PolicyAgent", "HasInhibition", "u",
                    (4,))[0])) or a.inhibited
            a.dnd = _try(a, "dnd", lambda: bool(dbus.get_property(
                conn, "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", "Inhibited")))
            if not wayland:
                a.idle_ms = _try(a, "idle", lambda: int(dbus.call(
                    conn, *ss, "GetSessionIdleTime")[0]))
            elif kwin_fullscreen is not None:
                # The KWin helper reports changes; make sure it's (still) loaded.
                if not _try(a, "kwin", lambda: kwin.loaded(conn)):
                    _try(a, "kwin load", lambda: kwin.load(conn, corner))
                a.fullscreen = kwin_fullscreen()
        else:
            a.inhibited = _try(a, "inhibit", lambda: bool(dbus.call(
                conn, "org.gnome.SessionManager", "/org/gnome/SessionManager",
                "org.gnome.SessionManager", "IsInhibited", "u", (8,))[0]))  # 8 = idle
            if kind == "cinnamon":
                a.dnd = _try(a, "dnd", lambda: _gsetting(
                    "org.cinnamon.desktop.notifications", "display-notifications") == "false")
                if wayland and _try(a, "idle monitor",
                                    lambda: dbus.has_owner(conn, MUFFIN_IDLE[0])):
                    # On X11 the idle time comes from X (x11.py); under Wayland, Muffin's.
                    a.idle_ms = _try(a, "idle", lambda: int(dbus.call(
                        conn, *MUFFIN_IDLE, "GetIdletime")[0]))
            elif kind == "gnome":
                a.dnd = _try(a, "dnd", lambda: _gsetting(
                    "org.gnome.desktop.notifications", "show-banners") == "false")
                a.idle_ms = _try(a, "idle", lambda: int(dbus.call(
                    conn, "org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core",
                    "org.gnome.Mutter.IdleMonitor", "GetIdletime")[0]))
        # X11 supplies fullscreen and idle after this worker returns. Plasma
        # Wayland supplies fullscreen directly but has no idle time to override.
        need_fullscreen = wayland and a.fullscreen is None
        if not a.locked and (need_fullscreen or (not wayland and a.inhibited)):
            _players(conn, a, check_fullscreen=need_fullscreen)
    finally:
        conn.close()
    return a
