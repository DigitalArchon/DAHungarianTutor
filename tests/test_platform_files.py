# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The same file guarantees on Windows and Linux."""
import os
from contextlib import closing
from pathlib import Path

import pytest

from dateacher import addons, db, paths, profile


def test_readers_share_profile_and_exclude_restore():
    with (paths.profile_lock(), paths.profile_lock(), pytest.raises(paths.ProfileBusy),
          paths.profile_lock(restoring=True)):
        pytest.fail("restore took the profile from a reader")
    with (paths.profile_lock(restoring=True), pytest.raises(paths.ProfileBusy),
          paths.profile_lock()):
        pytest.fail("reader opened a profile during restore")


@pytest.mark.parametrize("name", ["C:", "c:relative", "a:stream", "NUL.mp3", "com1", "aux.",
                                  "x ", "a\\b", "foo/bar", "..", "a?b", "x\0"])
def test_windows_rejects_special_names(name):
    assert not paths.windows_filename(name)


def test_pinned_input(tmp_path):
    folder = tmp_path / "input"
    file = folder / "Ősz" / "árvíz.pdf"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"test")
    with paths.directory_handle(folder) as root:
        with addons.pinned_file(root, file.relative_to(folder), tmp_path / "work") as copy:
            assert copy.read_bytes() == b"test"
            assert copy.stat().st_mtime_ns == file.stat().st_mtime_ns
        assert not copy.exists()
        with pytest.raises(ValueError):
            paths.open_regular(root, Path("..") / file.name)


def test_profile_roundtrip(tmp_path):
    with closing(db.connect()) as conn:
        assert not db.problem(conn)
    name = "Ősz/első.txt"
    paths.atomic_write(paths.media_dir() / name, b"saved")
    archive = tmp_path / "Másolat.dahungariantutor"
    profile.export_file(archive)
    paths.atomic_write(paths.media_dir() / name, b"later")
    profile.restore_file(archive, replace=True)
    assert (paths.media_dir() / name).read_bytes() == b"saved"


@pytest.mark.skipif(os.name != "nt", reason="Windows user folders")
def test_local_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.delenv("XDG_DATA_HOME")
    assert paths.profile_root().is_relative_to(tmp_path / "DAHungarianTutor")
    assert paths.config_dir() != paths.data_dir()


def test_only_shipped_media_skips_the_flush_for_each_file(tmp_path, monkeypatch):
    """The app's own 15,689 recordings and pictures, each flushed to the disk, took 24
    of a first start's 39 seconds on Linux (Windows already skipped it). They can be made
    again from the app's files; what the learner imports is still flushed."""
    from dateacher.anki import importer

    writes = []
    monkeypatch.setattr(paths, "atomic_write", lambda *a, **kw: writes.append(kw["sync"]))
    importer.store_media(tmp_path, b"example", ".png", bundled=True)
    importer.store_media(tmp_path, b"import", ".png")
    assert writes == [False, True]


def test_a_shipped_copy_cut_short_is_made_again(tmp_path):
    """Written without a flush, a copy can be cut short by a crash: the install that
    follows makes it whole. An imported file is never written over."""
    from dateacher.anki import importer

    name = importer.store_media(tmp_path, b"a whole recording", ".mp3", bundled=True)
    (tmp_path / name).write_bytes(b"")
    assert importer._store_media(tmp_path, b"a whole recording", ".mp3", bundled=True) == (
        name, True)
    assert (tmp_path / name).read_bytes() == b"a whole recording"
    assert importer._store_media(tmp_path, b"a whole recording", ".mp3", bundled=True) == (
        name, False)
    (tmp_path / name).write_bytes(b"theirs")
    assert importer._store_media(tmp_path, b"a whole recording", ".mp3") == (name, False)
    assert (tmp_path / name).read_bytes() == b"theirs"


def test_flushing_a_folder_never_raises(tmp_path):
    import sys

    assert paths.flush_folder(tmp_path) is sys.platform.startswith("linux")
    assert paths.flush_folder(tmp_path / "missing") is False
