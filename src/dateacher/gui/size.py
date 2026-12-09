# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""How big everything is: text, buttons, menus, tick boxes, pictures and windows.

For a large screen used without the desktop's own scaling (a 32" 4K monitor at 100%),
where the accents on á, ő and ű are a few pixels tall. Qt scales the whole app
(QT_SCALE_FACTOR), so every window, fixed width and drawing grows with its text, and
nothing is cut off. Qt reads it once, when the app starts: a new size is used from
the next start (Settings offers to restart).

A QT_SCALE_FACTOR the user set themselves is kept and multiplied; it is remembered in
BASE_VAR, so a restart (which inherits this process's environment) doesn't multiply
it twice.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

from .. import config

SIZES = config.SIZES
LABELS = {n: f"{n}%" for n in SIZES} | {100: "Normal (100%)", 200: "Largest (200%)"}
DEFAULT = config.UI.size
BASE_VAR = "DATEACHER_QT_SCALE_FACTOR_BASE"

_current = DEFAULT


def known(percent: int) -> int:
    """`percent` if it is one of the sizes, else the default."""
    return percent if percent in SIZES else DEFAULT


def current() -> int:
    """The size this run started with (what is on screen now)."""
    return _current


def prepare(percent: int, environ: MutableMapping[str, str] | None = None) -> float:
    """Before the QApplication is made: ask Qt for `percent`, on top of any
    QT_SCALE_FACTOR the user set. Returns the factor Qt will use."""
    global _current
    env = os.environ if environ is None else environ
    if BASE_VAR not in env:
        env[BASE_VAR] = env.get("QT_SCALE_FACTOR", "")
    try:
        base = float(env[BASE_VAR])
    except ValueError:
        base = 0.0
    if not 0 < base <= 10:
        base = 1.0                       # unset or nonsense: Qt would ignore it too
    _current = known(percent)
    factor = round(base * _current / 100, 4)
    if factor == 1 and not env[BASE_VAR]:
        env.pop("QT_SCALE_FACTOR", None)
    else:
        env["QT_SCALE_FACTOR"] = f"{factor:g}"
    return factor


class FitToScreen(QObject):
    """A window that opens larger than its screen (a large size on a small screen) is
    made to fit it; its layout and scroll areas take what is left."""

    # Room left for the window's title bar and frame, which the desktop adds.
    FRAME = 40

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if (event.type() == QEvent.Type.Show and isinstance(obj, QWidget)
                and obj.isWindow() and not obj.isFullScreen()
                and obj.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog)):
            fit(obj)
        return False


def fit(window: QWidget) -> None:
    screen = window.screen()
    if screen is None:
        return
    area = screen.availableGeometry()
    width = min(window.width(), area.width())
    height = min(window.height(), max(1, area.height() - FitToScreen.FRAME))
    if (width, height) != (window.width(), window.height()):
        window.resize(width, height)


def install(app) -> FitToScreen:
    """Fit every window to its screen as it opens. Keep the returned filter alive."""
    keeper = FitToScreen(app)
    app.installEventFilter(keeper)
    return keeper
