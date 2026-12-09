# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stopping a worker process without ever waiting for it.

A worker reading a drive that stopped answering can't end, even killed, until the drive
answers: the system finishes its read first. stop() asks it to stop, kills it if it
hasn't, and if it still hasn't ended a moment later lets go of it: nothing it says from
then on reaches the app, and `let_go` is called so the app can carry on (start another
import from a drive that works, say)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QProcess, QTimer

KILL_AFTER_MS = 2000      # asked to stop (SIGTERM), then killed (SIGKILL)
LET_GO_AFTER_MS = 3000    # killed and still not ended: let go of

# Workers let go of. Kept (never destroyed, as QProcess's destructor waits up to 30 s for
# its process) until they end, which may be never: quitting doesn't wait for them.
_let_go: list[QProcess] = []


def stop(proc: QProcess, let_go: Callable[[QProcess], None],
         kill_after_ms: int = KILL_AFTER_MS, let_go_after_ms: int = LET_GO_AFTER_MS) -> None:
    """SIGTERM now, SIGKILL after `kill_after_ms`; after `let_go_after_ms`, if its
    `finished` hasn't been handled, let_go(proc). The caller checks that `proc` is still
    its worker (it may have finished meanwhile, and another started)."""
    if proc.state() == QProcess.ProcessState.NotRunning:
        return
    proc.terminate()
    QTimer.singleShot(kill_after_ms, proc,
                      lambda: proc.state() != QProcess.ProcessState.NotRunning and proc.kill())
    QTimer.singleShot(let_go_after_ms, proc, lambda: let_go(proc))


def let_go(proc: QProcess) -> None:
    """Nothing from `proc` reaches the app any more, and nothing waits for it."""
    proc.blockSignals(True)
    proc.setParent(None)
    _let_go.append(proc)
    proc.kill()
