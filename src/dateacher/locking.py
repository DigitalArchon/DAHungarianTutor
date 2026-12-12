# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Process locks. The operating system releases them even when a worker is killed."""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes as w

    class _Overlapped(ctypes.Structure):
        _fields_ = [("internal", ctypes.c_size_t), ("high", ctypes.c_size_t),
                    ("offset", w.DWORD), ("upper", w.DWORD), ("event", w.HANDLE)]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.UnlockFileEx.argtypes = (
        w.HANDLE, w.DWORD, w.DWORD, w.DWORD, ctypes.POINTER(_Overlapped))
    _kernel.LockFileEx.argtypes = (w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD,
                                   ctypes.POINTER(_Overlapped))
else:
    import fcntl


def acquire(fd: int, *, exclusive: bool, wait: bool = False) -> None:
    if os.name != "nt":
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(fd, mode if wait else mode | fcntl.LOCK_NB)
        return
    # Lock one byte beyond the start of the (empty) guard file. Never lock the data.
    handle = msvcrt.get_osfhandle(fd)
    flags = 1 | (2 if exclusive else 0)  # LOCKFILE_FAIL_IMMEDIATELY | EXCLUSIVE_LOCK
    deadline = time.monotonic() + 10
    while not _kernel.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(_Overlapped())):
        error = ctypes.get_last_error()
        if error != 33:  # ERROR_LOCK_VIOLATION
            raise ctypes.WinError(error)
        if not wait or time.monotonic() >= deadline:
            raise BlockingIOError("File already locked")
        time.sleep(0.05)


def release(fd: int) -> None:
    if os.name != "nt":
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif not _kernel.UnlockFileEx(msvcrt.get_osfhandle(fd), 0, 1, 0,
                                  ctypes.byref(_Overlapped())):
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def profile_guard(root: Path):
    # Keep locking the directory on Linux for compatibility with existing installs.
    if os.name == "nt":
        with (root / ".profile-lock").open("a+b") as handle:
            yield handle.fileno()
    else:
        from .paths import directory_handle
        with directory_handle(root.resolve()) as fd:
            yield fd
