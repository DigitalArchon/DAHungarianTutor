# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a program with a time limit that also limits the clean-up.

subprocess.run(timeout=...) kills the process at the limit and then waits for it
with no limit at all; a process stuck in the kernel (on a dead network share)
never ends, and neither would the wait. Here the wait after the kill is limited
too, and a process that still won't go is let go of.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

REAP_LIMIT = 2.0


@dataclass
class Result:
    returncode: int
    stdout: bytes
    stderr: bytes


class TimedOut(Exception):
    pass


def run(args: list[str], timeout: float, input: bytes | None = None,
        env: dict | None = None, cwd: Path | None = None) -> Result:
    proc = subprocess.Popen(args, stdin=subprocess.PIPE if input is not None else
                            subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, cwd=cwd,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=REAP_LIMIT)
        except subprocess.TimeoutExpired:
            pass                       # stuck in the kernel: let it go
        raise TimedOut(f"{args[0]} took longer than {timeout:g} s") from None
    return Result(proc.returncode, out, err)
