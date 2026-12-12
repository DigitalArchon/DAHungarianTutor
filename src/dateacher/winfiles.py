# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep Windows import and backup inputs pinned while reading them."""
from __future__ import annotations

import ctypes
import msvcrt
import os
import stat
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from pathlib import Path

_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
_kernel.CreateFileW.restype = w.HANDLE
_kernel.CloseHandle.argtypes = (w.HANDLE,)
_kernel.GetFileInformationByHandleEx.argtypes = (w.HANDLE, w.INT, w.LPVOID, w.DWORD)
_kernel.GetFinalPathNameByHandleW.argtypes = (w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD)
_kernel.GetFileType.argtypes = (w.HANDLE,)


def _open(path: Path, directory: bool, parent: Path | None = None) -> tuple[int, Path]:
    # OPEN_REPARSE_POINT opens the link itself. Deny rename/deletion while pinned.
    flags = 0x00200000 | (0x02000000 if directory else 0)  # BACKUP_SEMANTICS
    handle = _kernel.CreateFileW(str(path), 0x80 if directory else 0x80000000,
                                3, None, 3, flags, None)  # share read/write, OPEN_EXISTING
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        tag = (w.DWORD * 2)()
        if not _kernel.GetFileInformationByHandleEx(handle, 9, tag, ctypes.sizeof(tag)):
            raise ctypes.WinError(ctypes.get_last_error())
        if (tag[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT or _kernel.GetFileType(handle) != 1
                or bool(tag[0] & stat.FILE_ATTRIBUTE_DIRECTORY) != directory):
            raise OSError(f"Unexpected link or file type: {path}")
        name = ctypes.create_unicode_buffer(32768)
        length = _kernel.GetFinalPathNameByHandleW(handle, name, len(name), 0)
        if not 0 < length < len(name):
            raise ctypes.WinError(ctypes.get_last_error())
        actual = Path(name.value)
        if parent is not None and actual.parent != parent:
            raise OSError(f"Folder changed while opening {path}")
        return handle, actual
    except BaseException:
        _kernel.CloseHandle(handle)
        raise


@contextmanager
def directory_handle(path: Path, parent: Path | None = None):
    handle, actual = _open(path, True, parent)
    try:
        yield actual
    finally:
        _kernel.CloseHandle(handle)


def open_regular(root: Path, relative: Path):
    with ExitStack() as stack:
        parent = root
        for part in relative.parts[:-1]:
            parent = stack.enter_context(directory_handle(parent / part, parent))
        handle, _ = _open(parent / relative.name, False, parent)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _kernel.CloseHandle(handle)
            raise
        return os.fdopen(fd, "rb")
