# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""X11 through Xlib (ctypes): fullscreen, idle time and a global hotkey.

Used on X11 sessions only (Cinnamon, KDE on X11). Everything here runs on
the GUI thread, on a Display connection of its own: Xlib is never touched
from two threads, so XInitThreads isn't needed. Each call is one round trip
to the local X server.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
from ctypes import (
    CFUNCTYPE,
    POINTER,
    Structure,
    byref,
    c_char_p,
    c_int,
    c_long,
    c_ubyte,
    c_uint,
    c_ulong,
    c_void_p,
)

log = logging.getLogger(__name__)

KEY_PRESS = 2
SHIFT, LOCK, CONTROL, MOD1, MOD2, MOD4 = 1, 2, 4, 8, 16, 64
MODIFIERS = {"shift": SHIFT, "ctrl": CONTROL, "control": CONTROL, "alt": MOD1,
             "meta": MOD4, "super": MOD4, "win": MOD4}
GRAB_MODE_ASYNC = 1


class XKeyEvent(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int),
                ("display", c_void_p), ("window", c_ulong), ("root", c_ulong),
                ("subwindow", c_ulong), ("time", c_ulong), ("x", c_int), ("y", c_int),
                ("x_root", c_int), ("y_root", c_int), ("state", c_uint),
                ("keycode", c_uint), ("same_screen", c_int)]


class XEvent(ctypes.Union):
    _fields_ = [("type", c_int), ("xkey", XKeyEvent), ("pad", c_long * 24)]


class XScreenSaverInfo(Structure):
    _fields_ = [("window", c_ulong), ("state", c_int), ("kind", c_int),
                ("til_or_since", c_ulong), ("idle", c_ulong), ("eventMask", c_ulong)]


ERROR_HANDLER = CFUNCTYPE(c_int, c_void_p, c_void_p)


def parse_hotkey(text: str) -> tuple[int, str] | None:
    """"Meta+H" -> (MOD4, "h"). None if it can't be read."""
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    for p in parts[:-1]:
        bit = MODIFIERS.get(p.lower())
        if bit is None:
            return None
        mods |= bit
    key = parts[-1]
    return mods, key.lower() if len(key) == 1 else key


class X11:
    def __init__(self) -> None:
        name = ctypes.util.find_library("X11")
        if not name:
            raise OSError("libX11 not found")
        x = self.x = ctypes.CDLL(name)
        x.XOpenDisplay.restype = c_void_p
        x.XOpenDisplay.argtypes = [c_char_p]
        x.XDefaultRootWindow.restype = c_ulong
        x.XDefaultRootWindow.argtypes = [c_void_p]
        x.XInternAtom.restype = c_ulong
        x.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
        x.XGetWindowProperty.argtypes = [
            c_void_p, c_ulong, c_ulong, c_long, c_long, c_int, c_ulong, POINTER(c_ulong),
            POINTER(c_int), POINTER(c_ulong), POINTER(c_ulong), POINTER(c_void_p)]
        x.XFree.argtypes = [c_void_p]
        x.XStringToKeysym.restype = c_ulong
        x.XStringToKeysym.argtypes = [c_char_p]
        x.XKeysymToKeycode.restype = c_ubyte
        x.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]
        x.XGrabKey.argtypes = [c_void_p, c_int, c_uint, c_ulong, c_int, c_int, c_int]
        x.XUngrabKey.argtypes = [c_void_p, c_int, c_uint, c_ulong]
        x.XSync.argtypes = [c_void_p, c_int]
        x.XSetErrorHandler.restype = c_void_p
        x.XSetErrorHandler.argtypes = [c_void_p]
        x.XConnectionNumber.argtypes = [c_void_p]
        x.XPending.argtypes = [c_void_p]
        x.XNextEvent.argtypes = [c_void_p, POINTER(XEvent)]
        x.XCloseDisplay.argtypes = [c_void_p]
        self.dpy = x.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("can't open the X display")
        self.root = x.XDefaultRootWindow(self.dpy)
        self.grabbed: list[tuple[int, int]] = []
        self.hotkey: tuple[int, int] | None = None   # (keycode, modifiers)
        self.xss = None
        xss = ctypes.util.find_library("Xss")
        if xss:
            self.xss = ctypes.CDLL(xss)
            self.xss.XScreenSaverAllocInfo.restype = POINTER(XScreenSaverInfo)
            self.xss.XScreenSaverQueryInfo.argtypes = [c_void_p, c_ulong,
                                                       POINTER(XScreenSaverInfo)]
            self.xss_info = self.xss.XScreenSaverAllocInfo()

    def close(self) -> None:
        if self.dpy:
            self.ungrab()
            self.x.XCloseDisplay(self.dpy)
            self.dpy = None

    # -- properties --------------------------------------------------------------------

    def _atom(self, name: str) -> int:
        return self.x.XInternAtom(self.dpy, name.encode(), 0)

    def _property(self, window: int, name: str, kind: int, count: int = 32) -> list[int]:
        actual_type, actual_format = c_ulong(), c_int()
        nitems, after, data = c_ulong(), c_ulong(), c_void_p()
        status = self.x.XGetWindowProperty(
            self.dpy, window, self._atom(name), 0, count, 0, kind, byref(actual_type),
            byref(actual_format), byref(nitems), byref(after), byref(data))
        if status != 0 or not data.value:
            return []
        try:
            if actual_format.value != 32:
                return []
            values = ctypes.cast(data, POINTER(c_ulong))
            return [values[i] for i in range(nitems.value)]
        finally:
            self.x.XFree(data)

    def active_window_fullscreen(self) -> bool | None:
        """EWMH: _NET_WM_STATE of _NET_ACTIVE_WINDOW holds _NET_WM_STATE_FULLSCREEN."""
        xa_window, xa_atom = 33, 4
        active = self._property(self.root, "_NET_ACTIVE_WINDOW", xa_window, 1)
        if not active or not active[0]:
            return None
        with _trap(self.x):
            states = self._property(active[0], "_NET_WM_STATE", xa_atom)
        return self._atom("_NET_WM_STATE_FULLSCREEN") in states

    def idle_ms(self) -> int | None:
        if self.xss is None:
            return None
        if not self.xss.XScreenSaverQueryInfo(self.dpy, self.root, self.xss_info):
            return None
        return int(self.xss_info.contents.idle)

    # -- the hotkey ---------------------------------------------------------------------

    def grab(self, text: str) -> str:
        """Grab a key combination on the root window. Returns "" or why not."""
        self.ungrab()
        parsed = parse_hotkey(text)
        if parsed is None:
            return f"can't read the shortcut {text!r}"
        mods, key = parsed
        keysym = self.x.XStringToKeysym(key.encode())
        keycode = self.x.XKeysymToKeycode(self.dpy, keysym) if keysym else 0
        if not keycode:
            return f"no key for {key!r}"
        with _trap(self.x) as errors:
            # Also with Caps Lock and Num Lock on, or the shortcut works only with them off.
            for extra in (0, LOCK, MOD2, LOCK | MOD2):
                self.x.XGrabKey(self.dpy, keycode, mods | extra, self.root, 1,
                                GRAB_MODE_ASYNC, GRAB_MODE_ASYNC)
                self.grabbed.append((keycode, mods | extra))
            self.x.XSync(self.dpy, 0)
        if errors:
            self.ungrab()
            return f"{text} is already taken by another program"
        self.hotkey = (keycode, mods)
        return ""

    def ungrab(self) -> None:
        for keycode, mods in self.grabbed:
            self.x.XUngrabKey(self.dpy, keycode, mods, self.root)
        if self.grabbed:
            self.x.XSync(self.dpy, 0)
        self.grabbed = []
        self.hotkey = None

    def fileno(self) -> int:
        return self.x.XConnectionNumber(self.dpy)

    def pressed(self) -> int:
        """Read the events waiting; how many were presses of the hotkey."""
        count = 0
        event = XEvent()
        while self.x.XPending(self.dpy):
            self.x.XNextEvent(self.dpy, byref(event))
            if event.type == KEY_PRESS and self.hotkey:
                keycode, mods = self.hotkey
                state = event.xkey.state & ~(LOCK | MOD2)
                if event.xkey.keycode == keycode and state == mods:
                    count += 1
        return count


class _trap:
    """Catch X errors (BadAccess from a taken key, BadWindow from a closed one)
    instead of Xlib's default handler, which ends the process."""

    def __init__(self, x):
        self.x = x
        self.errors: list[int] = []

    def __enter__(self) -> list[int]:
        def handler(_dpy, _event):
            self.errors.append(1)
            return 0

        self.handler = ERROR_HANDLER(handler)
        self.previous = self.x.XSetErrorHandler(ctypes.cast(self.handler, c_void_p))
        return self.errors

    def __exit__(self, *exc) -> None:
        self.x.XSetErrorHandler(self.previous)
