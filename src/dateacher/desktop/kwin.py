# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A KWin script that helps on KDE Plasma (Wayland, where apps can't do this):

- reports whether the active window is fullscreen, whenever that changes, by
  calling DAHungarianTutor's ReportFullscreen over D-Bus;
- keeps the lesson window in the chosen corner (it grows when an answer is
  shown, and on Wayland only the compositor may move it), out of the taskbar,
  the pager and Alt+Tab, and above other windows.

The script is loaded when DAHungarianTutor starts and unloaded when it quits; if
KWin restarts, the next desktop check loads it again.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .. import paths
from . import dbus
from .service import APP_ID, OBJECT_PATH

log = logging.getLogger(__name__)

PLUGIN = "dateacher-helper"
KWIN = "org.kde.KWin"
SCRIPTING = ("/Scripting", "org.kde.kwin.Scripting")
# The lesson window's title (gui/lesson_window.py uses this): how the script knows it.
LESSON_TITLE = "DAHungarianTutor: lesson"
MARGIN = 24

SCRIPT = r"""
const APP = "%(app)s";
const TITLE = "%(title)s";
const CORNER = "%(corner)s";
const MARGIN = %(margin)d;

function report() {
    const w = workspace.activeWindow;
    callDBus(APP, "%(path)s", APP, "ReportFullscreen", !!(w && w.fullScreen));
}

function isLesson(w) {
    return w && String(w.resourceClass).toLowerCase() === APP.toLowerCase()
        && w.caption === TITLE;
}

function place(w) {
    const area = workspace.clientArea(KWin.PlacementArea, w);
    const g = w.frameGeometry;
    let x = area.x + (area.width - g.width) / 2, y = area.y + (area.height - g.height) / 2;
    if (CORNER.indexOf("left") >= 0) x = area.x + MARGIN;
    if (CORNER.indexOf("right") >= 0) x = area.x + area.width - g.width - MARGIN;
    if (CORNER.indexOf("top") >= 0) y = area.y + MARGIN;
    if (CORNER.indexOf("bottom") >= 0) y = area.y + area.height - g.height - MARGIN;
    x = Math.round(x); y = Math.round(y);
    if (g.x !== x || g.y !== y) {
        // KWin 6 scripts have no Qt global; a plain object converts to a QRectF.
        w.frameGeometry = {x: x, y: y, width: g.width, height: g.height};
    }
}

function adopt(w) {
    if (!isLesson(w)) return;
    w.skipTaskbar = true;
    w.skipPager = true;
    w.skipSwitcher = true;
    w.keepAbove = true;
    place(w);
    let height = w.frameGeometry.height;
    // Re-anchored only when it grows or shrinks (an answer shown), never while
    // the user drags it somewhere else.
    w.frameGeometryChanged.connect(function () {
        if (w.move || w.resize || w.frameGeometry.height === height) return;
        height = w.frameGeometry.height;
        place(w);
    });
}

function watch(w) {
    if (!w) return;
    w.fullScreenChanged.connect(report);
    adopt(w);
}

workspace.windowList().forEach(watch);
workspace.windowAdded.connect(watch);
workspace.windowActivated.connect(report);
report();
"""


def script_text(corner: str) -> str:
    return SCRIPT % {"app": APP_ID, "title": LESSON_TITLE, "corner": corner,
                     "margin": MARGIN, "path": OBJECT_PATH}


def script_file(corner: str) -> Path:
    folder = paths.ensure_dir(paths.data_dir() / "kwin")
    path = folder / f"{PLUGIN}.js"
    text = script_text(corner)
    if not path.exists() or path.read_text("utf-8") != text:
        paths.atomic_write(path, text.encode("utf-8"), mode=0o600)
    return path


def available(conn) -> bool:
    return dbus.has_owner(conn, KWIN)


def loaded(conn) -> bool:
    (yes,) = dbus.call(conn, KWIN, *SCRIPTING, "isScriptLoaded", "s", (PLUGIN,))
    return bool(yes)


def load(conn, corner: str) -> None:
    """(Re)load the helper with the corner given."""
    unload(conn)
    path = script_file(corner)
    (script_id,) = dbus.call(conn, KWIN, *SCRIPTING, "loadScript", "ss", (str(path), PLUGIN))
    if script_id < 0:
        raise dbus.DBusError("kwin", "KWin refused the helper script")
    try:
        dbus.call(conn, KWIN, f"/Scripting/Script{script_id}", "org.kde.kwin.Script", "run")
    except dbus.DBusError:
        # Older KWin (5.x) names the object differently.
        dbus.call(conn, KWIN, f"/{script_id}", "org.kde.kwin.Script", "run")


def unload(conn) -> None:
    try:
        dbus.call(conn, KWIN, *SCRIPTING, "unloadScript", "s", (PLUGIN,))
    except dbus.DBusError as exc:
        log.debug("unloading the KWin helper: %s", exc)
