# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Desktop entries: one the desktop needs to know the app, and autostart.

- applications/org.digitalarchon.DATeacher.desktop (hidden): the shortcuts
  portal only accepts an app id with an installed entry, and notifications
  and the Wayland app id point to it.
- autostart/org.digitalarchon.DATeacher.desktop: "Start at login".

Exec is the AppImage when running from one ($APPIMAGE), otherwise this Python
running the package. Both entries are rewritten at each start when they point
elsewhere: the AppImage's file name carries its version, so an update moves it.
"""

from __future__ import annotations

import os
import shlex
import sys
from importlib import resources
from pathlib import Path

from .. import APP_NAME, paths
from . import APP_ID

FILE = f"{APP_ID}.desktop"


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var, "")
    return Path(value) if value and os.path.isabs(value) else Path.home() / fallback


def _argv() -> list[str]:
    appimage = os.environ.get("APPIMAGE")
    return [appimage] if appimage else [sys.executable, "-m", "dateacher"]


def command() -> str:
    """As a shell would read it (Cinnamon's custom shortcuts)."""
    return " ".join(shlex.quote(a) for a in _argv())


# Characters the desktop entry spec says an Exec argument must be quoted for.
_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def _exec_arg(arg: str) -> str:
    """One argument as the desktop entry spec wants it: in double quotes (with " ` $ and
    backslash escaped) when it holds a reserved character, % doubled. The value is then
    read as an entry string, so its backslashes are doubled once more."""
    if any(c in _RESERVED for c in arg):
        arg = '"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"'
    arg = arg.replace("%", "%%").replace("\\", "\\\\")
    return arg.replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")


def exec_line() -> str:
    return " ".join(_exec_arg(a) for a in _argv())


def entry(hidden: bool, autostart: bool = False) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "GenericName=Hungarian Lessons",
        "Comment=Short Hungarian lessons that pop up through the day",
        f"Exec={exec_line()}",
        "Icon=dateacher",
        "Terminal=false",
        "Categories=Education;Languages;",
        f"StartupWMClass={APP_NAME}",
    ]
    if hidden:
        lines.append("NoDisplay=true")
    if autostart:
        lines += ["X-GNOME-Autostart-enabled=true", "X-KDE-autostart-after=panel"]
    return "\n".join(lines) + "\n"


def app_entry_path() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "applications" / FILE


def autostart_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "autostart" / FILE


def icon_path() -> Path:
    return (_xdg("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor" / "scalable" / "apps"
            / "dateacher.svg")


def _write_if_changed(path: Path, data: bytes) -> None:
    try:
        if path.read_bytes() == data:
            return
    except OSError:
        pass
    paths.atomic_write(path, data, mode=0o644)


def ensure_app_entry() -> None:
    """The hidden entry and its icon (notifications and the portal show it)."""
    _write_if_changed(app_entry_path(), entry(hidden=True).encode("utf-8"))
    svg = resources.files("dateacher.resources").joinpath("dateacher.svg").read_bytes()
    _write_if_changed(icon_path(), svg)


def autostart_enabled() -> bool:
    if os.name == "nt":
        from . import windows
        return bool(windows.login_entry())
    return autostart_path().exists()


def set_autostart(on: bool) -> None:
    if os.name == "nt":
        from . import windows
        windows.set_login(on)
        return
    path = autostart_path()
    if on:
        paths.atomic_write(path, entry(hidden=False, autostart=True).encode("utf-8"), mode=0o644)
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def refresh_autostart() -> None:
    """"Start at login", if it is on, starts this copy: after an update the old file
    has gone, and the entry would silently start nothing."""
    if os.name == "nt":
        from . import windows
        if (current := windows.login_entry()) and current != windows.login_command():
            windows.set_login(True)
        return
    if autostart_enabled():
        _write_if_changed(autostart_path(), entry(hidden=False, autostart=True).encode("utf-8"))
