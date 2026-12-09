# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import errno
import hashlib
import json
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from dateacher import config, db, paths, profile
from dateacher.__main__ import main
from dateacher.ai.usage import Tally
from dateacher.courses import progress, store
from test_colpkg_import import make_collection
from test_courses import short_stories_zip


def test_move_learning_profile_without_original_imports(qapp, tmp_path, monkeypatch):
    cfg = config.Config()
    cfg.learning.desired_retention = 0.88
    config.save(cfg)
    (paths.config_dir() / "syllabus.yaml").write_text("- id: a\n  rule: test rule\n")
    Tally().record("model", 12, 3)
    collection = tmp_path / "collection.db"
    make_collection(collection, legacy=True)
    package = tmp_path / "deck.apkg"
    with zipfile.ZipFile(package, "w") as z:
        z.write(collection, "collection.anki2")
        z.writestr("media", json.dumps({"0": "kutya.mp3"}))
        z.writestr("0", b"ID3 my recording")
    book = tmp_path / "stories.zip"
    book.write_bytes(short_stories_zip())
    assert main(["import-anki", "--no-pictures", "--file", str(package)]) == 0
    assert main(["import-course", str(book)]) == 0
    for original in (collection, book, package):
        original.unlink()
    with closing(db.connect()) as conn:
        with db.transaction(conn):
            sid = conn.execute("SELECT id FROM sentences WHERE idx=0").fetchone()[0]
            store.set_spans(conn, "normal", [(sid, 1, 2)])
            conn.execute("UPDATE vocab SET known=1 WHERE hu='kutya'")
            iid = conn.execute("SELECT id FROM items LIMIT 1").fetchone()[0]
            conn.execute("INSERT INTO reviews(item_id, shown_at, result, user_answer) "
                         "VALUES(?, ?, 'correct', 'dog')", (iid, db.iso(db.now())))
        paths.atomic_write(paths.media_dir() / "tts/voice.wav", b"speech")
        db.set_state(conn, "example", "last committed lesson")
        def contents(connection):
            return {table: [tuple(r) for r in connection.execute(f"SELECT * FROM {table}")]
                    for table, in connection.execute("SELECT name FROM sqlite_schema "
                                                     "WHERE type='table'")}
        expected = contents(conn)
        media = {p.relative_to(paths.media_dir()): p.read_bytes()
                 for p in paths.media_dir().rglob("*") if p.is_file()}
        backup = tmp_path / "my backup.dateacher"
        assert main(["export-profile", str(backup)]) == 0
    assert main(["export-profile", str(backup)]) == 2
    shutil.rmtree(paths.data_dir())
    shutil.rmtree(paths.config_dir())
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "second-device"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "second-config"))
    assert main(["restore-profile", str(backup)]) == 0
    with closing(db.connect()) as restored:
        assert contents(restored) == expected
        assert progress.sentence_audio(restored, sid)
        recording = json.loads(restored.execute("SELECT audio FROM vocab WHERE hu='kutya'")
                               .fetchone()[0])[0]
        assert (paths.media_dir() / recording).read_bytes() == b"ID3 my recording"
    assert all((paths.media_dir() / path).read_bytes() == data for path, data in media.items())
    assert config.load().learning.desired_retention == 0.88
    assert (paths.config_dir() / "syllabus.yaml").is_file()
    assert json.loads((paths.data_dir() / "ai-usage.json").read_bytes())["models"]["model"]["input"]
    assert main(["restore-profile", str(backup)]) == 2


@pytest.mark.parametrize("damage", ["checksum", "member", "schema"])
def test_failed_restore_preserves_active_progress(tmp_path, damage):
    with closing(db.connect()) as conn:
        db.set_state(conn, "progress", "before")
    backup = tmp_path / "copy.dateacher"
    profile.export_file(backup)
    profile.restore_file(backup, replace=True)
    with closing(db.connect()) as conn:
        db.set_state(conn, "progress", "after")
    active = paths.data_dir()
    with zipfile.ZipFile(backup) as z:
        files = {name: z.read(name) for name in z.namelist()}
    manifest = json.loads(files["manifest.json"])
    if damage == "schema":
        database = tmp_path / "changed.db"
        database.write_bytes(files["dateacher.db"])
        with closing(sqlite3.connect(database)) as conn:
            conn.execute("CREATE TABLE unrelated(item)")
        files["dateacher.db"] = database.read_bytes()
        manifest["files"]["dateacher.db"] = hashlib.sha256(files["dateacher.db"]).hexdigest()
    elif damage == "checksum":
        manifest["files"]["dateacher.db"] = "0" * 64
    else:
        files["media/../unexpected"] = b""
        manifest["files"]["media/../unexpected"] = hashlib.sha256(b"").hexdigest()
    files["manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(backup, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    with pytest.raises(profile.ProfileError):
        profile.restore_file(backup, replace=True)
    assert active == paths.data_dir()
    with closing(db.connect()) as conn:
        assert db.get_state(conn, "progress") == "after"


def test_restore_busy_and_export_to_drive_without_links(tmp_path, monkeypatch):
    db.connect().close()
    backup = tmp_path / "backup"
    def unavailable(*_):
        raise OSError(errno.ENOTSUP, "no hard links")
    monkeypatch.setattr(profile.os, "link", unavailable)
    with paths.profile_lock():
        profile.export_file(backup)
        with pytest.raises(paths.ProfileBusy):
            profile.restore_file(backup, replace=True)
    profile.restore_file(backup, replace=True)


def test_desktop_backup_worker_roundtrip(qtbot, tmp_path):
    from dateacher.gui.profile_transfer import Transfer

    with closing(db.connect()) as conn:
        db.set_state(conn, "lesson", "saved")
    backup = str(tmp_path / "Desktop backup.dateacher")
    export = Transfer(backup, restore=False)
    qtbot.addWidget(export)
    qtbot.waitUntil(export.close_button.isEnabled, timeout=10000)
    assert export.message.text() == f"Backup saved to {backup}"
    with closing(db.connect()) as conn:
        db.set_state(conn, "lesson", "later")
    restore = Transfer(backup, restore=True)
    qtbot.addWidget(restore)
    qtbot.waitUntil(restore.close_button.isEnabled, timeout=10000)
    assert restore.message.text() == "Profile restored."
    paths.active_profile.cache_clear()  # the GUI opens a fresh process after restoration
    with closing(db.connect()) as conn:
        assert db.get_state(conn, "lesson") == "saved"


def test_independent_usage_writers_keep_both_counts():
    first, second = Tally(), Tally()
    first.load()
    second.load()
    first.record("model", 12, 3)
    second.record("model", 9, 2)
    assert second.snapshot()[1]["model"] == {"calls": 2, "input": 21, "output": 5}


def _fake_worker(tmp_path, monkeypatch, script):
    """The dialog's worker replaced by a shell script (a slow export, one that won't stop)."""
    import types

    from dateacher.gui import profile_transfer
    exe = tmp_path / "worker.sh"
    exe.write_text("#!/bin/sh\n" + script)
    exe.chmod(0o700)
    monkeypatch.setattr(profile_transfer, "sys", types.SimpleNamespace(
        executable=str(exe), argv=[]))
    return profile_transfer


def test_cancel_stops_an_export_and_closing_the_window_cancels(qtbot, tmp_path, monkeypatch):
    pt = _fake_worker(tmp_path, monkeypatch, "trap 'exit 143' TERM\nsleep 30 & wait\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=False)
    qtbot.addWidget(t)
    qtbot.waitUntil(lambda: t.worker.state() == pt.QProcess.ProcessState.Running)
    assert t.cancel_button.isEnabled() and not t.close_button.isEnabled()
    t.reject()                                         # Esc or the window's close
    assert t.message.text() == "Stopping…"
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert t.message.text() == "Cancelled: no backup was saved."
    assert t.close_button.isEnabled() and t.cancel_button.isHidden()


def test_a_worker_that_wont_stop_is_let_go_of(qtbot, tmp_path, monkeypatch):
    pt = _fake_worker(tmp_path, monkeypatch, "trap '' TERM\nsleep 30\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=True)
    qtbot.addWidget(t)
    qtbot.waitUntil(lambda: t.worker.state() == pt.QProcess.ProcessState.Running)
    t.grace_ms = 100
    t.cancel_button.click()
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert t.message.text() == "Cancelled: your profile wasn't changed."
    qtbot.waitUntil(lambda: t.worker.state() == pt.QProcess.ProcessState.NotRunning)


def test_a_restore_clears_what_a_killed_one_left(tmp_path):
    with closing(db.connect()) as conn:
        db.set_state(conn, "lesson", "kept")
    backup = tmp_path / "b.dateacher"
    profile.export_file(backup)
    profile.restore_file(backup, replace=True)
    generations = paths.profile_root() / "profiles"
    (generations / ".restore-stale").mkdir()
    (generations / ("0" * 32)).mkdir()                 # unpacked, never switched to
    profile.restore_file(backup, replace=True)
    assert [p.name for p in generations.iterdir()] == [paths.data_dir().name]


def test_a_word_list_from_before_separate_decks_is_kept_whole_and_a_fresh_one_starts(
        tmp_path):
    path = paths.database_file()
    paths.ensure_dir(path.parent)
    old = sqlite3.connect(path)
    db.migrate(old, target=18)
    old.execute("INSERT INTO vocab(key, hu, en, created_at, updated_at) "
                "VALUES('ház', 'ház', 'house', 't', 't')")
    old.commit()
    old.close()
    with closing(db.connect()) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert conn.execute("SELECT count(*) FROM vocab").fetchone()[0] == 0     # fresh
        saved = Path(db.get_state(conn, db.FRESH_NOTE))
    assert saved.parent == paths.backups_dir() / "before-separate-decks"
    with closing(sqlite3.connect(saved)) as copy:                 # the old one, whole
        assert copy.execute("PRAGMA user_version").fetchone()[0] == 18
        assert copy.execute("SELECT hu FROM vocab").fetchall() == [("ház",)]
    with closing(db.connect()):
        pass                                           # already up to date: no copy
    assert list((paths.backups_dir() / "before-separate-decks").iterdir()) == [saved]


def _two_profiles(tmp_path):
    """A backup holding "backup", a restored profile in use holding "current" (so the
    next restore replaces a generation, and removes it after the switch)."""
    with closing(db.connect()) as conn:
        db.set_state(conn, "lesson", "backup")
    backup = tmp_path / "b.dateacher"
    profile.export_file(backup)
    profile.restore_file(backup, replace=True)
    with closing(db.connect()) as conn:
        db.set_state(conn, "lesson", "current")
    return backup


def _lesson_after_reopening() -> str:
    paths.active_profile.cache_clear()               # as a new process would read it
    with closing(db.connect()) as conn:
        return db.get_state(conn, "lesson")


@pytest.fixture
def sigterm_unwinds():
    """SIGTERM handled as the restore worker handles it (__main__): it unwinds."""
    import signal

    def stop(*_):
        raise SystemExit(143)
    before = signal.signal(signal.SIGTERM, stop)
    yield
    signal.signal(signal.SIGTERM, before)


def test_a_cancel_before_the_switch_leaves_the_profile(tmp_path, monkeypatch, sigterm_unwinds):
    import os
    import signal
    backup = _two_profiles(tmp_path)
    check = profile._check_database

    def cancelled_while_checking(path):
        check(path)
        os.kill(os.getpid(), signal.SIGTERM)
    monkeypatch.setattr(profile, "_check_database", cancelled_while_checking)
    called = []
    with pytest.raises(SystemExit):
        profile.restore_file(backup, replace=True, activated=lambda: called.append(1))
    assert called == [] and _lesson_after_reopening() == "current"


def test_a_cancel_during_the_switch_comes_after_it_is_announced(tmp_path, sigterm_unwinds):
    """SIGTERM sent while the pointer is being written is held back until `activated` has
    run, as the worker's ignores it from there on: the restore is announced and kept."""
    import os
    import signal
    backup = _two_profiles(tmp_path)
    old = paths.data_dir()
    write = paths.atomic_write
    order = []

    def cancelled_while_switching(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)         # held back: nothing raised here
        write(*args, **kwargs)
        order.append("switched")

    def activated():
        order.append("announced")
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    import unittest.mock
    with unittest.mock.patch.object(paths, "atomic_write", cancelled_while_switching):
        profile.restore_file(backup, replace=True, activated=activated)
    assert order == ["switched", "announced"]
    assert _lesson_after_reopening() == "backup" and not old.exists()


def test_the_dialog_reports_a_restore_cancelled_after_the_switch(qtbot, tmp_path, monkeypatch):
    """The worker announced the switch, then exited on Cancel (143, as during the old
    profile's removal): the restore happened, and the dialog says so."""
    pt = _fake_worker(tmp_path, monkeypatch,
                      f"trap 'exit 143' TERM\necho '{profile.ACTIVATED}'\nsleep 30 & wait\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=True)
    qtbot.addWidget(t)
    qtbot.waitUntil(lambda: t.activated, timeout=5000)
    t.cancel_button.click()
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert t.message.text().startswith("Profile restored: it was already in use")


def test_the_dialog_reports_a_restore_let_go_of_after_the_switch(qtbot, tmp_path, monkeypatch):
    pt = _fake_worker(tmp_path, monkeypatch,
                      f"trap '' TERM\necho '{profile.ACTIVATED}'\nsleep 30\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=True)
    qtbot.addWidget(t)
    qtbot.waitUntil(lambda: t.activated, timeout=5000)
    t.grace_ms = 100
    t.cancel_button.click()
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert t.message.text().startswith("Profile restored: it was already in use")


def test_a_real_restore_cancelled_once_switched_says_what_reopening_shows(qtbot, tmp_path):
    """The real worker, cancelled as soon as it says the switch is made, while it removes
    the profile it replaced (made large so that takes a while): the message and the
    profile reopened agree."""
    from dateacher.gui.profile_transfer import Transfer
    backup = _two_profiles(tmp_path)
    media = paths.media_dir()
    for i in range(3000):
        folder = paths.ensure_dir(media / f"{i % 30}")
        (folder / f"{i}.mp3").write_bytes(b"")
    t = Transfer(str(backup), restore=True)
    qtbot.addWidget(t)
    qtbot.waitUntil(lambda: t.activated or t.done, timeout=20000)
    t.cancel()
    qtbot.waitUntil(lambda: t.done, timeout=10000)
    assert t.message.text().startswith("Profile restored")
    assert _lesson_after_reopening() == "backup"


def test_a_held_cancel_is_handled_once_the_switch_failed(tmp_path, monkeypatch, sigterm_unwinds):
    """A Cancel during a switch that fails is handled as it would have been: it unwinds."""
    import os
    import signal
    backup = _two_profiles(tmp_path)

    def cancelled_then_failed(*_args, **_kwargs):
        os.kill(os.getpid(), signal.SIGTERM)
        raise OSError(errno.EIO, "the drive stopped answering")
    monkeypatch.setattr(paths, "atomic_write", cancelled_then_failed)
    with pytest.raises(SystemExit):
        profile.restore_file(backup, replace=True, activated=lambda: pytest.fail("announced"))
    assert _lesson_after_reopening() == "current"


def _switched_unannounced(tmp_path, monkeypatch, then: str):
    """A worker that switches the profile in use, then stops before it can say so (`then`:
    what it does next), as a restore stopped right after the switch."""
    pointer = paths.ensure_dir(paths.profile_root()) / ".active-profile"
    return _fake_worker(tmp_path, monkeypatch,
                        f"echo {'a' * 32} > '{pointer}'\n{then}")


def test_a_restore_stopped_right_after_its_switch_says_it_was_restored(
        qtbot, tmp_path, monkeypatch):
    """Killed after the switch, before saying so: the dialog looks at the profile in use."""
    pt = _switched_unannounced(tmp_path, monkeypatch, "trap '' TERM\nsleep 30\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=True)
    qtbot.addWidget(t)
    pointer = paths.profile_root() / ".active-profile"
    qtbot.waitUntil(pointer.exists, timeout=5000)
    t.grace_ms = 100
    t.cancel_button.click()
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert not t.activated
    assert t.message.text().startswith("Profile restored: it was already in use")


def test_a_restore_that_ended_after_its_switch_unannounced_says_it_was_restored(
        qtbot, tmp_path, monkeypatch):
    pt = _switched_unannounced(tmp_path, monkeypatch, "trap 'exit 143' TERM\nsleep 30 & wait\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=True)
    qtbot.addWidget(t)
    pointer = paths.profile_root() / ".active-profile"
    qtbot.waitUntil(pointer.exists, timeout=5000)
    t.cancel_button.click()
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert t.message.text().startswith("Profile restored: it was already in use")


def test_a_stopped_restore_whose_outcome_cant_be_told_says_so(qtbot, tmp_path, monkeypatch):
    pt = _fake_worker(tmp_path, monkeypatch, "trap '' TERM\nsleep 30\n")
    t = pt.Transfer(str(tmp_path / "b.dateacher"), restore=True)
    qtbot.addWidget(t)
    qtbot.waitUntil(lambda: t.worker.state() == pt.QProcess.ProcessState.Running)
    monkeypatch.setattr(pt, "active_generation", lambda: None)    # can't be read
    t.grace_ms = 100
    t.cancel_button.click()
    qtbot.waitUntil(lambda: t.done, timeout=5000)
    assert t.message.text() == pt.UNSURE
