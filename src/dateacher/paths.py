# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where DAHungarianTutor keeps its files, and how it writes them.

Config:  $XDG_CONFIG_HOME/dateacher/config.toml
Data:    $XDG_DATA_HOME/dateacher/{dateacher.db, media/, backups/}

Folders are 0700. Files are written to a temporary file beside the target,
fsynced, then moved into place, so a crash never leaves half a file.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from uuid import UUID

from . import locking

APP = "dateacher"
# Work folders an import makes in the data folder: a course unpacked, the add-ons
# scanned, an Anki collection copied out of its package.
WORK_PREFIXES = (".course-", ".addons-", ".anki-")


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var, "")
    # The spec says a relative path is invalid and must be ignored.
    path = Path(value) if value and os.path.isabs(value) else Path.home() / fallback
    if os.name == "nt" and not (value and Path(value).is_absolute()):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        path = local / "DAHungarianTutor" / ("config" if var == "XDG_CONFIG_HOME" else "data")
    _refuse_outside_tmp_under_tests(path)
    return path


def _refuse_outside_tmp_under_tests(path: Path) -> None:
    """Code run by pytest only ever gets a profile in the temporary folder.

    tests/conftest.py points XDG_* there; test code run some other way (without
    the conftest) would otherwise read and write the real config and word list.
    """
    if "pytest" not in sys.modules and "PYTEST_CURRENT_TEST" not in os.environ:
        return
    if not path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise RuntimeError(f"a test tried to use {path}, outside the temporary folder: "
                           "run tests with pytest from the project (tests/conftest.py)")


def profile_root() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / APP


@lru_cache(maxsize=8)
def active_profile(root: Path) -> Path:
    """The original layout is used until a whole-profile restore is activated."""
    try:
        generation = (root / ".active-profile").read_text("ascii").strip()
    except FileNotFoundError:
        return root
    if UUID(generation).hex != generation:
        raise ValueError("Invalid DAHungarianTutor profile identifier")
    folder = root / "profiles" / generation
    if not folder.is_dir():
        raise FileNotFoundError("The restored DAHungarianTutor profile is missing")
    return folder


def config_dir() -> Path:
    root = profile_root()
    profile = active_profile(root)
    return _xdg("XDG_CONFIG_HOME", ".config") / APP if profile == root else profile / "config"


def data_dir() -> Path:
    return active_profile(profile_root())


class ProfileBusy(Exception):
    pass


@contextlib.contextmanager
def profile_lock(restoring: bool = False):
    """Normal processes share the stable profile lock. Restore alone changes its location."""
    root = ensure_dir(profile_root())
    with locking.profile_guard(root) as guard:
        try:
            locking.acquire(guard, exclusive=restoring)
        except BlockingIOError:
            raise ProfileBusy("Close DAHungarianTutor and let any profile transfer or import "
                              "finish, then try again.") from None
        active_profile.cache_clear()
        yield


def config_file() -> Path:
    return config_dir() / "config.toml"


def database_file() -> Path:
    return data_dir() / "dateacher.db"


def media_dir() -> Path:
    return data_dir() / "media"


def backups_dir() -> Path:
    """Copies of the database from before each import (the last few)."""
    return data_dir() / "backups"


@contextlib.contextmanager
def directory_handle(path: Path):
    if os.name == "nt":
        from . import winfiles
        with winfiles.directory_handle(path) as directory:
            yield directory
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def windows_filename(part: str) -> bool:
    """One ordinary Windows name, excluding drives, alternate streams and devices."""
    return bool(part and not part.endswith((" ", "."))
                and not any(c in '<>:"/\\|?*' or ord(c) < 32 for c in part)
                and not PureWindowsPath(part).is_reserved())


def open_regular(root_fd: int | Path, relative: Path):
    """Open a file under a pinned directory without following substituted links."""
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Expected a relative filename: {relative}")
    if os.name == "nt":
        from . import winfiles
        if relative.anchor or not all(map(windows_filename, relative.parts)):
            raise ValueError(f"Expected an ordinary filename: {relative}")
        return winfiles.open_regular(root_fd, relative)
    parent = os.dup(root_fd)
    try:
        for directory in relative.parts[:-1]:
            child = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(relative.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(f"{relative} isn't a regular file")
    return os.fdopen(fd, "rb")


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


@contextlib.contextmanager
def import_running() -> Iterator[None]:
    """Held by an import worker while it runs: a shared lock on .import-lock in the data
    folder (the system lets it go when the process ends, killed or not).

    On the way in, when no other import holds it, the work folders that earlier imports
    left behind are removed: one that is cancelled or quit is killed, and can't."""
    fd = os.open(ensure_dir(data_dir()) / ".import-lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            locking.acquire(fd, exclusive=True)
            try:
                _sweep_work_folders()
            finally:
                locking.release(fd)
        except OSError:
            pass                    # another import is running: its folders stay
        deadline = time.monotonic() + 10
        while True:
            try:
                locking.acquire(fd, exclusive=False)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise ProfileBusy("Another import is still starting.") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _sweep_work_folders() -> None:
    for path in data_dir().iterdir():
        if path.name.startswith(WORK_PREFIXES) and path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
    for path in backups_dir().glob(".dateacher-*.part"):
        path.unlink(missing_ok=True)
    # Earlier versions copied a package's collection into the temp folder. Another
    # profile may be importing now, so only those a day old go.
    if os.name == "nt":
        return
    day_ago = time.time() - 86_400
    for path in Path(tempfile.gettempdir()).glob("dateacher-anki-*"):
        try:
            st = path.lstat()
        except OSError:
            continue
        if path.is_dir() and not path.is_symlink() and st.st_uid == os.getuid() \
                and st.st_mtime < day_ago:
            shutil.rmtree(path, ignore_errors=True)


def make_private(path: Path, mode: int = 0o700) -> None:
    """Take away what others may do with a file or folder of ours (one made before
    DAHungarianTutor set its modes, or by hand, can be open to them). Missing: nothing to do."""
    if os.name == "nt":
        return  # Access is inherited from the private user profile.
    try:
        if path.stat().st_mode & 0o077:
            os.chmod(path, mode)
    except OSError:
        pass


def flush_folder(path: Path) -> bool:
    """Everything written under `path` so far reaches the disk in one go, where the
    system has a call for that (Linux: syncfs, the folder's filesystem). False where it
    hasn't, or it failed: for copies that can be made again, written without a flush
    each (the app's own 15,689 recordings and pictures took 24 of a first start's 39
    seconds that way). On a worker, like the writes: a share that stopped answering
    holds this as it would have held them."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        fd = os.open(path, os.O_RDONLY)
        try:
            return libc.syncfs(fd) == 0
        finally:
            os.close(fd)
    except (OSError, AttributeError, ImportError):
        return False


def atomic_write(path: Path, data: bytes, mode: int = 0o600, sync: bool = True, *,
                 deadline: float | None = None) -> None:
    """Write `data` to `path` so that readers see the old file or the new one.
    `sync=False` skips the fsync, for a file that is simply made again if lost.
    A worker delayed past a monotonic deadline must discard its temporary file."""
    ensure_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            if sync:
                os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("The file took too long to write")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
