# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The database file itself: copies before imports, damage found."""
import os
import sqlite3
import stat

import pytest

from dateacher import db


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_a_backup_is_a_private_consistent_copy_and_only_the_last_few_stay(conn, tmp_path):
    conn.execute("INSERT INTO state(key, value) VALUES('x', 'before')")
    folder = tmp_path / "backups"
    for n in range(5):
        (folder / f"dateacher-2026010{n}-000000.db").parent.mkdir(exist_ok=True)
        (folder / f"dateacher-2026010{n}-000000.db").write_bytes(b"older copy")
    copy = db.backup(conn, folder, keep=3)
    if os.name != "nt":
        assert mode(copy) == 0o600
    kept = sorted(p.name for p in folder.iterdir())
    assert kept == ["dateacher-20260103-000000.db", "dateacher-20260104-000000.db", copy.name]
    with sqlite3.connect(copy) as c:
        assert c.execute("SELECT value FROM state WHERE key='x'").fetchone()[0] == "before"
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"


def test_backups_at_the_same_instant_keep_each_version(conn, tmp_path, monkeypatch):
    class FrozenClock(db.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, tzinfo=tz)

    monkeypatch.setattr(db, "datetime", FrozenClock)
    folder = tmp_path / "backups"
    db.set_state(conn, "word", "first")
    first = db.backup(conn, folder)
    db.set_state(conn, "word", "second")
    second = db.backup(conn, folder)
    assert first != second
    with sqlite3.connect(first) as one, sqlite3.connect(second) as two:
        assert db.get_state(one, "word") == "first"
        assert db.get_state(two, "word") == "second"


def test_damage_is_found(tmp_path):
    path = tmp_path / "test.db"
    conn = db.connect(path)
    assert db.problem(conn) == ""
    conn.executemany("INSERT INTO state(key, value) VALUES(?, ?)",
                     [(str(n), "x" * 500) for n in range(200)])
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    data = bytearray(path.read_bytes())
    page = 4096
    data[-2 * page:-page] = b"\xff" * page            # a page of the table, overwritten
    path.write_bytes(bytes(data))
    conn = db.connect(path)
    assert db.problem(conn)
    conn.close()


def newer(tmp_path):
    """A database a later DAHungarianTutor has changed (a migration this one doesn't know)."""
    path = tmp_path / "data" / "dateacher" / "dateacher.db"
    conn = db.connect(path)
    conn.execute(f"PRAGMA user_version={len(db.MIGRATIONS) + 3}")
    conn.execute("ALTER TABLE items RENAME COLUMN due_at TO due_at_v2")
    conn.close()
    return path


def test_a_database_from_a_newer_version_is_refused_plainly(tmp_path, capsys, monkeypatch):
    from dateacher.__main__ import main
    path = newer(tmp_path)
    with pytest.raises(db.NewerDatabase, match="newer version of DAHungarianTutor"):
        db.connect(path)
    with sqlite3.connect(path) as c:                      # and left as it was
        assert c.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) + 3
    assert main(["export-corrections", str(tmp_path / "out.jsonl")]) == 2
    err = capsys.readouterr().err
    assert "newer version of DAHungarianTutor" in err and "Traceback" not in err
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["import-anki", "--file", str(tmp_path / "x.apkg")]) == 2
    assert "newer version" in out[0]["error"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_the_word_list_is_readable_by_you_alone(tmp_path):
    from dateacher import paths
    folder = paths.data_dir()
    folder.mkdir(parents=True)
    folder.chmod(0o755)                         # as an older version, or a copy, left it
    (folder / "dateacher.db").touch(mode=0o644)
    (folder / "dateacher.db").chmod(0o644)
    conn = db.connect()
    conn.execute("INSERT INTO state(key, value) VALUES('x', '1')")
    assert mode(folder) == 0o700
    for name in ("dateacher.db", "dateacher.db-wal", "dateacher.db-shm"):
        assert mode(folder / name) == 0o600, name
    conn.close()
    fresh = db.connect(tmp_path / "new" / "test.db")
    fresh.execute("INSERT INTO state(key, value) VALUES('x', '1')")
    assert mode(tmp_path / "new" / "test.db") == mode(tmp_path / "new" / "test.db-wal") == 0o600
    fresh.close()


def _copy_alone(tmp_path, src):
    """The database file copied without its WAL, as a learner copying their profile."""
    import shutil
    dst = tmp_path / "copy" / "alone.db"
    dst.parent.mkdir(exist_ok=True)
    shutil.copy(src, dst)
    return sqlite3.connect(dst)


def test_merging_the_wal_makes_the_file_alone_complete(tmp_path):
    path = tmp_path / "d.db"
    conn = db.connect(path)                       # left open, as the app leaves its own
    db.merge_wal(path)                            # the tables, in the file
    db.set_state(conn, "probe", "after")
    assert (tmp_path / "d.db-wal").stat().st_size > 0
    assert _copy_alone(tmp_path, path).execute(
        "SELECT value FROM state WHERE key='probe'").fetchone() is None   # only in the WAL
    busy, frames, merged = db.merge_wal(path)
    assert busy == 0 and merged == frames
    assert (tmp_path / "d.db-wal").stat().st_size == 0
    assert _copy_alone(tmp_path, path).execute(
        "SELECT value FROM state WHERE key='probe'").fetchone() == ("after",)
    assert db.merge_wal(tmp_path / "none.db") is None
    conn.close()


def test_a_merge_that_hangs_doesnt_hold_the_exit(tmp_path, monkeypatch):
    import threading
    import time
    release = threading.Event()
    monkeypatch.setattr(db, "merge_wal", lambda *a, **k: release.wait(10))
    started = time.monotonic()
    assert db.merge_before_exit(tmp_path / "d.db", limit=0.2) is False
    assert time.monotonic() - started < 2
    release.set()


def test_the_writer_merges_the_wal_now_and_then(tmp_path):
    from dateacher.grammar import factory
    path = tmp_path / "d.db"
    conn = db.connect(path)
    other = db.connect(path)                      # the GUI's connection, writing
    db.set_state(other, "probe", "written")
    f = factory.Factory(lambda: factory.Settings("", 1))
    f.step(conn)                                  # first step: merged straight away
    assert _copy_alone(tmp_path, path).execute(
        "SELECT value FROM state WHERE key='probe'").fetchone() == ("written",)
    db.set_state(other, "probe", "later")
    f.step(conn)                                  # not due again for a while
    assert _copy_alone(tmp_path, path).execute(
        "SELECT value FROM state WHERE key='probe'").fetchone() == ("written",)
    f.merge_due = 0
    f.step(conn)
    assert _copy_alone(tmp_path, path).execute(
        "SELECT value FROM state WHERE key='probe'").fetchone() == ("later",)
    other.close()
    conn.close()


def test_a_review_can_be_understood(conn):
    """Migration 20: the AI grader's middle verdict is a result of its own."""
    item = conn.execute("INSERT INTO items(kind, ref_id, direction) VALUES('vocab', 1, "
                        "'en_hu')").lastrowid
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 'x', "
                 "'understood')", (item,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 'x', "
                     "'nearly')", (item,))
