# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop, seen from the GUI thread: hotkey and activity checks.

It owns the D-Bus service thread (started again if it ends) and, on X11, an
Xlib connection of its own. Checks of what the user is doing run on
short-lived daemon threads: one that hasn't answered in CHECK_LIMIT seconds
is let go of, and nothing it returns later is used.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from ..desktop import entries, probe

if os.name == "nt":
    from ..desktop import windows
else:
    from ..desktop import keybindings, kwin
    from ..desktop.service import Service

log = logging.getLogger(__name__)
CHECK_LIMIT = 10.0
QUIT_LIMIT = 1.0
SERVICE_WATCH_MS = 60_000      # how often to see that the D-Bus thread still runs


class Desktop(QObject):
    hotkey = Signal()
    hotkey_info = Signal(str)
    checked = Signal(object)           # probe.Activity
    _probe_done = Signal(int, object)

    def __init__(self, corner: str = "bottom-right", start_service: bool = True):
        super().__init__()
        self.kind = probe.desktop_kind()
        platform = QGuiApplication.platformName()
        self.wayland = platform.startswith("wayland")
        self.corner = corner
        self.hotkey_text = ""
        self.hotkey_state = "not set"
        self.x11 = None
        self.notifier: QSocketNotifier | None = None
        if platform == "xcb":
            try:
                from ..desktop.x11 import X11
                self.x11 = X11()
            except OSError as exc:
                log.info("X11 helpers unavailable: %s", exc)
        self.check_serial = 0
        self.check_started = 0.0
        self._probe_done.connect(self._probed)
        self.hotkey_info.connect(self._remember_hotkey_state)
        self.quitting = False
        self.service: Service | None = None
        self.watch = QTimer(self, interval=SERVICE_WATCH_MS)
        self.watch.timeout.connect(self._service_alive)
        self.shortcut = None
        if start_service:
            if self.kind == "windows":
                self.shortcut = windows.hotkey_filter(self.hotkey.emit)
            else:
                self._start_service()
                self.watch.start()
            # The desktop entries are files: written off this thread, and not on the D-Bus
            # one either (it may be waiting on the bus, or not run at all without one).
            threading.Thread(target=self._write_entries, name="dateacher-entries",
                             daemon=True).start()

    @staticmethod
    def _write_entries() -> None:
        try:
            if os.name != "nt":
                entries.ensure_app_entry()
            entries.refresh_autostart()
        except OSError as exc:
            log.info("desktop entries: %s", exc)

    def _start_service(self) -> None:
        self.service = Service(self)
        self.service.start()
        if self.kde_wayland:
            service = self.service
            service.submit(lambda: kwin.load(service.conn, self.corner))

    def _service_alive(self) -> bool:
        """The D-Bus thread, started again if it has ended (a lost connection): without
        it there is no portal shortcut and no fullscreen report."""
        if self.service is None:
            return False
        if self.service.is_alive():
            return True
        if self.quitting or not self.service.connected:
            return False                 # no bus at all: nothing to start again
        log.info("the D-Bus thread had ended: starting it again")
        self._start_service()
        if self.hotkey_text and self.kind != "cinnamon" and not (self.x11
                                                                  and self.kind != "kde"):
            self.set_hotkey(self.hotkey_text)    # its portal session went with it
        return True

    @property
    def kde_wayland(self) -> bool:
        return self.kind == "kde" and self.wayland

    # -- Listener (called on the service thread; Qt queues the signals) --------------------

    def hotkey_pressed(self, name: str) -> None:
        self.hotkey.emit()

    def hotkey_status(self, text: str) -> None:
        self.hotkey_info.emit(text)

    def _remember_hotkey_state(self, text: str) -> None:
        self.hotkey_state = text

    def registered_hotkey(self) -> str:
        """The shortcut as the desktop took it ("" unless it was really set)."""
        if not self.hotkey_state.startswith("bound: "):
            return ""
        return self.hotkey_state[len("bound: "):].split(" (")[0].strip()

    # -- hotkey ------------------------------------------------------------------------------

    def set_hotkey(self, text: str) -> None:
        self.hotkey_text = text.strip()
        if self.shortcut is not None:
            self.hotkey_info.emit(self.shortcut.bind(self.hotkey_text))
            return
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier = None
        if self.kind == "cinnamon" and self.service:
            # Cinnamon holds Super for its menu: a grab would never fire. Its own
            # custom shortcut runs `dateacher --lesson-now` instead (keybindings.py).
            if self.x11:
                self.x11.ungrab()
            text = self.hotkey_text

            def cinnamon() -> None:
                try:
                    self.hotkey_info.emit(keybindings.apply(text))
                except (OSError, ValueError) as exc:
                    self.hotkey_info.emit(f"couldn't set it: {exc}")

            self.service.submit(cinnamon)
            return
        if not self.hotkey_text:
            if self.x11:
                self.x11.ungrab()
            if self.service:
                self.service.unbind_hotkey()
            self.hotkey_info.emit("off")
            return
        if self.x11 and self.kind != "kde":
            why = self.x11.grab(self.hotkey_text)
            if why:
                self.hotkey_info.emit(why)
                return
            self.notifier = QSocketNotifier(self.x11.fileno(), QSocketNotifier.Type.Read, self)
            self.notifier.activated.connect(self._x11_events)
            self.hotkey_info.emit(f"bound: {self.hotkey_text}")
        elif self.service:
            # KDE (Wayland or X11) and other Wayland desktops: the shortcuts portal.
            self.hotkey_info.emit("asking the desktop…")
            self.service.bind_hotkey(self.hotkey_text)
        else:
            self.hotkey_info.emit("no way to set a global shortcut on this desktop")

    def _x11_events(self) -> None:
        if self.x11 and self.x11.pressed():
            self.hotkey.emit()

    # -- what the user is doing ------------------------------------------------------------

    def check(self) -> bool:
        """Start a check; `checked` is emitted with the answer. False if one is running."""
        now = time.monotonic()
        if self.check_started and now - self.check_started < CHECK_LIMIT:
            return False
        # One still running past the limit is let go of: its answer is ignored.
        self.check_serial += 1
        serial = self.check_serial
        self.check_started = now
        kind, wayland, corner = self.kind, self.wayland, self.corner
        service = self.service

        def kwin_fullscreen():
            return service.fullscreen if service else None

        def work() -> None:
            try:
                if kind == "windows":
                    activity = windows.probe()
                else:
                    activity = probe.probe_dbus(kind, wayland, corner,
                                                kwin_fullscreen if self.kde_wayland else None)
            except Exception as exc:  # never let a probe kill the thread silently
                activity = probe.Activity(notes=[f"probe failed: {exc}"])
            self._probe_done.emit(serial, activity)

        threading.Thread(target=work, name="dateacher-probe", daemon=True).start()
        return True

    def _probed(self, serial: int, activity: probe.Activity) -> None:
        if serial != self.check_serial:
            return                       # an abandoned check, answered late
        self.check_started = 0.0
        if self.x11:
            try:
                activity.fullscreen = self.x11.active_window_fullscreen()
                idle = self.x11.idle_ms()
                if idle is not None:
                    activity.idle_ms = idle
            except OSError as exc:
                activity.notes.append(f"x11: {exc}")
        self.checked.emit(activity)

    def set_corner(self, corner: str) -> None:
        self.corner = corner
        if self.kde_wayland and self.service:
            self.service.submit(lambda: kwin.load(self.service.conn, corner))

    def quit(self) -> None:
        self.quitting = True
        self.watch.stop()
        if self.shortcut is not None:
            self.shortcut.close()
        if self.x11:
            self.x11.close()
            self.x11 = None
        if self.service:
            done = threading.Event()

            def last() -> None:
                try:
                    if self.kde_wayland:
                        kwin.unload(self.service.conn)
                finally:
                    done.set()
            # Commands run in order: a notification being closed goes before this.
            self.service.submit(last)
            if self.service.is_alive():
                done.wait(QUIT_LIMIT)    # tidy up if the bus answers quickly; never wait more
            self.service.stop()
