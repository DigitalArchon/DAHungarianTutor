# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded reading of a folder or zip, with the zips inside it opened too.

Courses come as zips of zips (a zip holding Audiobook.zip holding the MP3s), or
as a folder the user unpacked some of that into. Tree lists every file in all of
it under one '/'-separated path, so a reader can look for "*.epub" without
caring which layer it sits in.

The files are untrusted, so every read has a limit: how many entries an archive
or folder may list, how deep archives may nest, how many bytes one member may
unpack to (counted as it streams, not taken from the header, which can lie) and
how many bytes one Tree may unpack in all. Nothing is ever written under a name
taken from an archive: callers name the files they extract, and those names must
stay inside the folder they gave.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from .. import paths

MAX_ENTRIES = 20_000          # files listed by one archive or folder
MAX_DEPTH = 3                 # zips inside zips (the courses use 2)
MAX_FOLDER_DEPTH = 12         # sub-folders below the folder the user picked
MAX_NESTED_BYTES = 2 << 30    # one zip inside another, unpacked to look inside it
MAX_TOTAL_BYTES = 8 << 30     # everything one Tree unpacks
CHUNK = 1 << 20


class ArchiveError(ValueError):
    pass


@dataclass
class Entry:
    path: str                  # e.g. "Audiobook.zip/Short Story 1.1 - ….mp3"
    size: int                  # as the archive or the file system says
    crc: int | None            # zip members only
    opener: Callable[[], BinaryIO]
    file: Path | None = None   # files in a folder: where it is

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def _member_name(info: zipfile.ZipInfo) -> str | None:
    """The member's path, or None for one that could point outside its archive."""
    name = info.filename
    if not info.flag_bits & 0x800:
        # Not flagged UTF-8, so zipfile read it as CP437. These are Hungarian
        # courses, and Hungarian Windows writes names in CP852 (Audiobook.zip
        # says "Emil ╡lma" for "Emil Álma" otherwise).
        try:
            name = name.encode("cp437").decode("cp852")
        except UnicodeError:
            pass
    if "\0" in name or "\\" in name:
        return None
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or ".." in parts:
        return None
    return "/".join(parts)


class Tree:
    """Every file under a folder or in a zip, nested zips opened. Use as a context
    manager: it holds the zips open and a scratch folder for nested ones."""

    def __init__(self, root: Path, scratch_parent: Path, expand: Callable[[str], bool]):
        """expand(path) says which zip members or files to look inside."""
        self._zips: list[zipfile.ZipFile] = []
        self._handles = ExitStack()
        self._expand = expand
        self._unpacked = 0
        scratch_parent.mkdir(parents=True, exist_ok=True)
        self._scratch = Path(tempfile.mkdtemp(prefix=".unpack-", dir=scratch_parent))
        self.entries: list[Entry] = []
        try:
            if root.is_dir():
                self._add_folder(root)
            elif zipfile.is_zipfile(root):
                self._add_zip(root, "", 0)
            else:
                raise ArchiveError(f"{root.name} is neither a folder nor a zip file")
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> Tree:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        for z in self._zips:
            z.close()
        self._zips.clear()
        self._handles.close()
        shutil.rmtree(self._scratch, ignore_errors=True)

    # ---- listing ----------------------------------------------------------

    def _add(self, entry: Entry, depth: int) -> None:
        if len(self.entries) >= MAX_ENTRIES:
            raise ArchiveError(f"more than {MAX_ENTRIES} files: not a course as sold")
        self.entries.append(entry)
        if self._expand(entry.path):
            if depth >= MAX_DEPTH:
                raise ArchiveError(f"archives nested more than {MAX_DEPTH} deep")
            local = entry.file
            if local is None:           # a zip inside a zip: unpack it to look inside
                local = self._scratch / f"{len(self._zips)}.zip"
                self.copy(entry, local, MAX_NESTED_BYTES, scratch=True)
            else:
                local = self._handles.enter_context(entry.opener())
            self._add_zip(local, entry.path + "/", depth + 1)

    def _add_folder(self, root: Path) -> None:
        root_fd = self._handles.enter_context(paths.directory_handle(root))
        count = 0
        for dirpath, dirnames, filenames in os.walk(root):   # symlinked folders not followed
            rel = Path(dirpath).relative_to(root)
            if len(rel.parts) >= MAX_FOLDER_DEPTH:
                dirnames.clear()
            dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_junction())
            for name in sorted(filenames):
                count += 1
                if count > MAX_ENTRIES:
                    raise ArchiveError(f"more than {MAX_ENTRIES} files in {root.name}")
                path = Path(dirpath) / name
                try:
                    st = path.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):  # skip links, devices and fifos
                    continue
                self._add(Entry((rel / name).as_posix(), st.st_size, None,
                                partial(paths.open_regular, root_fd, rel / name), path), 0)

    def _add_zip(self, path: Path | BinaryIO, prefix: str, depth: int) -> None:
        try:
            z = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as e:
            raise ArchiveError(f"{prefix or path.name}: not a readable zip ({e})") from None
        self._zips.append(z)
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ArchiveError(f"{prefix or path.name}: more than {MAX_ENTRIES} entries")
        for info in infos:
            if info.is_dir():
                continue
            name = _member_name(info)
            if name is None:
                continue
            self._add(Entry(prefix + name, info.file_size, info.CRC,
                            lambda z=z, info=info: z.open(info)), depth)

    # ---- reading ----------------------------------------------------------

    def find(self, predicate: Callable[[Entry], bool]) -> Iterator[Entry]:
        return (e for e in self.entries if predicate(e))

    def read(self, entry: Entry, limit: int) -> bytes:
        if entry.size > limit:
            raise ArchiveError(f"{entry.path} is larger than {limit >> 20} MB")
        with entry.opener() as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            raise ArchiveError(f"{entry.path} is larger than {limit >> 20} MB")
        self._count(len(data), entry)
        return data

    def copy(self, entry: Entry, dest: Path, limit: int, inside: Path | None = None,
             scratch: bool = False) -> None:
        """Stream entry to dest, at most limit bytes, through a temporary file so
        that a failure leaves nothing half-written. dest must lie inside `inside`
        (the caller's workdir). A dest that already holds this zip member (same
        size and CRC) is kept."""
        if not scratch:
            if inside is None:
                raise ValueError("copy needs the folder dest must stay in")
            if not dest.resolve().is_relative_to(inside.resolve()):
                raise ArchiveError(f"{dest} is outside {inside}")
        if entry.size > limit:
            raise ArchiveError(f"{entry.path} is larger than {limit >> 20} MB")
        if not scratch and entry.crc is not None and _same_file(dest, entry):
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".part-", dir=dest.parent)
        try:
            written = 0
            with os.fdopen(fd, "wb") as out, entry.opener() as src:
                while chunk := src.read(CHUNK):
                    written += len(chunk)
                    if written > limit:
                        raise ArchiveError(f"{entry.path} unpacks to more than "
                                           f"{limit >> 20} MB")
                    self._count(len(chunk), entry)
                    out.write(chunk)
            os.replace(tmp, dest)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _count(self, n: int, entry: Entry) -> None:
        self._unpacked += n
        if self._unpacked > MAX_TOTAL_BYTES:
            raise ArchiveError(f"more than {MAX_TOTAL_BYTES >> 30} GB unpacked "
                               f"(at {entry.path}): not a course as sold")


def _same_file(dest: Path, entry: Entry) -> bool:
    try:
        if dest.stat().st_size != entry.size:
            return False
        crc = 0
        with open(dest, "rb") as f:
            while chunk := f.read(CHUNK):
                crc = zlib.crc32(chunk, crc)
        return crc == entry.crc
    except OSError:
        return False
