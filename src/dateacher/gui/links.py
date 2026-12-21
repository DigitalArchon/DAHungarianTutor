# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Links opened for the learner: in their own browser, with their own environment.

What the app opens for the learner isn't part of its own work, so the environment the app
sealed for itself (no_telemetry) isn't for it: the browser gets the environment as it was
before the seal (no_telemetry.user_environment), less what the AppImage set for the app alone
(the folder of its X11 libraries, its Hunspell, the variables of its mount). A setting the
learner made for their own tools, an OTEL_ one included, stays theirs.

On Linux the link goes to xdg-open, started on its own and never waited for. Where that can't
start, and on Windows, where the shell opens links, Qt's own opener does it.
"""

from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices

from .. import netpolicy, no_telemetry

log = logging.getLogger(__name__)

# The AppImage runtime's variables (its mount), and what AppRun set for the app alone.
APPIMAGE_VARS = ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "APPIMAGE_EXTRACT_AND_RUN")
APPRUN_VARS = ("DATEACHER_HUNSPELL_LIB", "DATEACHER_HUNSPELL_DICT")


def user_environment() -> dict[str, str]:
    """The learner's environment, for what the app opens on their behalf."""
    env = no_telemetry.user_environment()
    mount = env.get("APPDIR", "").rstrip("/")
    if mount and "LD_LIBRARY_PATH" in env:
        kept = [p for p in env["LD_LIBRARY_PATH"].split(os.pathsep)
                if p and p != mount and not p.startswith(mount + "/")]
        if kept:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(kept)
        else:
            del env["LD_LIBRARY_PATH"]
    for name in (*APPIMAGE_VARS, *APPRUN_VARS):
        env.pop(name, None)
    return env


def open_link(url: str) -> bool:
    """Open `url` in the learner's browser, never waiting for it: whether it was handed over.
    Only an address netpolicy allows (https, or http on this computer or its network)."""
    try:
        netpolicy.check_url(url)
    except netpolicy.InsecureURL as exc:
        log.info("link not opened: %s", exc)
        return False
    if os.name == "posix" and sys.platform != "darwin":
        process = QProcess()
        process.setProgram("xdg-open")
        process.setArguments([url])
        environment = QProcessEnvironment()
        for name, value in user_environment().items():
            environment.insert(name, value)
        process.setProcessEnvironment(environment)
        started = process.startDetached()       # True, or (True, its pid) by the binding
        if started[0] if isinstance(started, tuple) else started:
            return True
    return QDesktopServices.openUrl(QUrl(url))
