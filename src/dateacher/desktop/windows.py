# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows desktop integration. The shell checks run on the desktop probe thread."""
from __future__ import annotations

import ctypes
import subprocess
import sys
from ctypes import wintypes as w
from pathlib import Path

from .. import APP_NAME
from .probe import Activity

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
MODIFIERS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8, "meta": 8, "super": 8}
KEYS = {"space": 0x20, "home": 0x24, "end": 0x23, "insert": 0x2d,
        **{f"f{i}": 0x6f + i for i in range(1, 25)}}


def shortcut(text: str) -> tuple[int, int]:
    *prefix, key = [part.strip().lower() for part in text.split("+")]
    mods = 0
    for part in prefix:
        if part not in MODIFIERS or mods & MODIFIERS[part]:
            raise ValueError(f"Unknown or repeated shortcut key {part!r}.")
        mods |= MODIFIERS[part]
    if len(key) == 1 and key.isascii() and key.isalnum():
        if not mods:
            raise ValueError("Include Ctrl, Alt, Shift or Win with a letter or number.")
        return mods, ord(key.upper())
    if key not in KEYS or key == "f12":
        raise ValueError("Choose a shortcut such as Ctrl+Alt+H or Ctrl+F9. Windows reserves F12.")
    return mods, KEYS[key]


def login_command() -> str:
    python = Path(sys.executable).with_name("pythonw.exe")
    return subprocess.list2cmdline([str(python), "-I", "-m", "dateacher"])


def login_entry() -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as run:
            return winreg.QueryValueEx(run, APP_NAME)[0]
    except OSError:
        return ""


def set_login(on: bool) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as run:
        if on:
            winreg.SetValueEx(run, APP_NAME, 0, winreg.REG_SZ, login_command())
        else:
            try:
                winreg.DeleteValue(run, APP_NAME)
            except FileNotFoundError:
                pass


def activity(state: int, idle: int | None, covered: bool) -> Activity:
    """Map QUERY_USER_NOTIFICATION_STATE to the shared scheduler's choices."""
    return Activity(locked=state == 1, idle_ms=idle, fullscreen=covered or state in (2, 3),
                    dnd=state in (4, 6))


class _Monitor(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("screen", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


def _fullscreen(user) -> bool:
    # Monitor bounds and window bounds are in the same coordinate system, including
    # monitors to the left of the primary screen. A maximised window leaves the taskbar.
    user.GetForegroundWindow.restype = user.GetShellWindow.restype = w.HWND
    user.MonitorFromWindow.argtypes = (w.HWND, w.DWORD)
    user.MonitorFromWindow.restype = w.HANDLE
    user.GetMonitorInfoW.argtypes = (w.HANDLE, ctypes.POINTER(_Monitor))
    user.GetWindowRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
    user.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, w.INT)
    hwnd = user.GetForegroundWindow()
    if not hwnd or hwnd == user.GetShellWindow():
        return False
    name = ctypes.create_unicode_buffer(128)
    user.GetClassNameW(hwnd, name, len(name))
    if name.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    rect = w.RECT()
    info = _Monitor(ctypes.sizeof(_Monitor))
    if not (user.GetWindowRect(hwnd, ctypes.byref(rect))
            and user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 0), ctypes.byref(info))):
        return False
    area = info.screen
    return (rect.left <= area.left and rect.top <= area.top
            and rect.right >= area.right and rect.bottom >= area.bottom)


def probe() -> Activity:
    user = ctypes.windll.user32
    last = (w.DWORD * 2)(8, 0)
    idle = None
    if user.GetLastInputInfo(ctypes.byref(last)):
        idle = (ctypes.windll.kernel32.GetTickCount() - last[1]) & 0xffffffff
    state = w.INT()
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return activity(state.value, idle, _fullscreen(user))


def hotkey_filter(pressed):
    """The thread registering a shortcut receives WM_HOTKEY in its Qt message loop."""
    from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

    class Hotkey(QAbstractNativeEventFilter):
        identifier = 0x4441
        registered = False

        def bind(self, text):
            self.unbind()
            if not text:
                return "off"
            try:
                mods, key = shortcut(text)
            except ValueError as exc:
                return str(exc)
            if not ctypes.windll.user32.RegisterHotKey(None, self.identifier, 0x4000 | mods, key):
                return "Windows couldn't set that shortcut. Another app may already use it."
            self.registered = True
            return f"bound: {text}"

        def nativeEventFilter(self, kind, message):  # noqa: N802
            # Thread messages can arrive as either kind, depending on Qt's
            # dispatcher and whether a native dialog is open.
            if self.registered and bytes(kind) in (
                    b"windows_dispatcher_MSG", b"windows_generic_MSG"):
                msg = w.MSG.from_address(int(message))
                if msg.message == 0x312 and msg.wParam == self.identifier:
                    pressed()
                    return True, 0
            return False, 0

        def unbind(self):
            if self.registered:
                ctypes.windll.user32.UnregisterHotKey(None, self.identifier)
                self.registered = False

        def close(self):
            self.unbind()
            QCoreApplication.instance().removeNativeEventFilter(self)

    listener = Hotkey()
    QCoreApplication.instance().installNativeEventFilter(listener)
    return listener
