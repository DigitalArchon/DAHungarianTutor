# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows restart after changing the window size or choosing a backup."""
import ctypes
import sys
from ctypes import wintypes as w


def wait_for_exit(pid: int) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    process = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if process:
        try:
            kernel.WaitForSingleObject(process, 5000)
        finally:
            kernel.CloseHandle(process)


if __name__ == "__main__":
    wait_for_exit(int(sys.argv.pop(1)))
    from ..__main__ import main
    sys.exit(main())
