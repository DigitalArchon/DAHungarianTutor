# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add-ons: known decks and courses, found in a folder by what's in them, each
imported once with its fixes; anything else left alone; the panel says what's in."""
import json
import sqlite3
import zipfile

import pytest

from dateacher import addons, db
from dateacher.__main__ import main
from dateacher.courses import catchbudapest


def make_apkg(path, decks):
    """A legacy-layout Anki package: {deck name: [(front, back), ...]}."""
    col = path.with_suffix(".sqlite")
    c = sqlite3.connect(col)
    c.executescript("""
        CREATE TABLE col (models TEXT, decks TEXT);
        CREATE TABLE notes (id INTEGER PRIMARY KEY, mid INTEGER, flds TEXT, tags TEXT);
        CREATE TABLE cards (id INTEGER PRIMARY KEY, nid INTEGER, did INTEGER, ord INTEGER,
                            type INTEGER, ivl INTEGER, reps INTEGER, lapses INTEGER);
        CREATE TABLE revlog (id INTEGER PRIMARY KEY, cid INTEGER, ease INTEGER,
                             type INTEGER, ivl INTEGER);
    """)
    models = {"7": {"name": "Basic", "flds": [{"name": "Front", "ord": 0},
                                               {"name": "Back", "ord": 1}]}}
    deck_ids = {name: n + 1 for n, name in enumerate(decks)}
    c.execute("INSERT INTO col VALUES (?, ?)", (json.dumps(models), json.dumps(
        {str(i): {"name": name} for name, i in deck_ids.items()})))
    nid = abs(hash(path.name)) % 10_000 * 1000
    for name, rows in decks.items():
        for hu, en in rows:
            nid += 1
            c.execute("INSERT INTO notes VALUES (?, 7, ?, '')", (nid, f"{hu}\x1f{en}"))
            c.execute("INSERT INTO cards VALUES (?, ?, ?, 0, 0, 0, 0, 0)",
                      (nid * 10, nid, deck_ids[name]))
    c.commit()
    c.close()
    with zipfile.ZipFile(path, "w") as z:
        z.write(col, "collection.anki2")
        z.writestr("media", "{}")
    col.unlink()
    return path


@pytest.fixture
def no_fixes(monkeypatch):
    monkeypatch.setattr(addons, "_FIXES", [])
    monkeypatch.setattr(addons, "fixes", lambda: addons._FIXES)
    return addons._FIXES


def test_the_catalogue_is_sound():
    cat = addons.catalogue()
    assert len({a.id for a in cat}) == len(cat)
    for a in cat:
        assert a.kind in ("anki", "course", "phrases") and a.price in ("free", "paid", "")
        assert not a.url or a.url.startswith("https://")
        assert a.decks or a.course
        assert a.gives and a.get and a.publisher
    assert {a.id for a in cat if a.price == "paid"} == {"shortstories", "shac", "mok1phrases"}
    assert addons.for_deck("The Hungarian Dictionary (with audio) 2/3").id == "dictionary"
    assert addons.for_deck("Hungarian top 2000") is None    # dropped: HungarianPod101's
    assert addons.by_id("dictionary").recordings_only
    assert [a.id for a in cat if a.recordings_only] == ["dictionary"]
    assert addons.for_deck("My own deck") is None


def test_the_shipped_fixes_are_by_word():
    rows = addons.fixes()
    assert rows and all((("key" in r or "key_hash" in r)
                         and r["source"] in ("ai-review", "by-hand")
                         and (r["fields"] or "hu_edits" in r))
                        or ("alias" in r and r["target"]) for r in rows)
    # The FSI course is ours: its corrections are in its own file, none here.
    assert not addons.fixes_for({"jó napot. kis úr"})
    assert addons.fixes_for({"hat"}) == [r for r in rows if r.get("key", "").split("#")[0]
                                         == "hat"]
    alias = next(r for r in rows if "alias" in r)
    assert alias in addons.fixes_for({alias["alias"]})


def test_choose_prefers_the_course_and_the_decks_own_file(tmp_path):
    F = addons.Found
    found = [F(tmp_path / "all.colpkg", "magyarok", True, size=9, mtime=5),
             F(tmp_path / "top.apkg", "magyarok", True, size=3, mtime=1),
             F(tmp_path / "Short Stories deck.apkg", "shortstories", False, size=4, mtime=9),
             F(tmp_path / "stories.zip", "shortstories", True, size=8, mtime=1),
             F(tmp_path / "dict 1.apkg", "dictionary", True, size=5, mtime=1),
             F(tmp_path / "dict 1 copy.apkg", "dictionary", True, size=5, mtime=2),
             F(tmp_path / "dict 2.apkg", "dictionary", True, size=6, mtime=1)]
    chosen = addons.choose(found)
    assert [f.path.name for f in chosen["magyarok"]] == ["top.apkg"]
    assert [f.path.name for f in chosen["shortstories"]] == ["stories.zip"]
    assert sorted(f.path.name for f in chosen["dictionary"]) == ["dict 1 copy.apkg",
                                                                  "dict 2.apkg"]
    # Only the deck of a course: it will do, marked as the deck alone.
    alone = addons.choose([found[2]])["shortstories"]
    assert len(alone) == 1 and not alone[0].complete


def test_a_folder_imports_only_the_add_ons_with_their_fixes(tmp_path, no_fixes,
                                                              monkeypatch):
    folder = tmp_path / "Hungarian"
    (folder / "ANKI").mkdir(parents=True)
    make_apkg(folder / "ANKI" / "top.apkg", {"Hungarian Short Stories": [("kutya", "dog"),
                                                                         ("macska", "cat")]})
    make_apkg(folder / "mine.apkg", {"My own deck": [("ló", "horse")]})
    make_apkg(folder / "old.colpkg", {"Hungarian Short Stories": [("kutya", "dog")],
                                      "Something else": [("tehén", "cow")]})
    # No longer imported: found, left alone and said why.
    make_apkg(folder / "mok.apkg", {"MagyarOK+": [("egér", "mouse")]})
    (folder / "notes.pdf").write_bytes(b"%PDF-1.4 not a course")
    (folder / "photos.zip").write_bytes(b"PK not a course")
    (folder / "readme.txt").write_text("hello")
    no_fixes += [{"key": "kutya", "fields": {"note": "A fix for kutya."},
                  "source": "ai-review"},
                 {"key": "ló", "fields": {"note": "Never applied."}, "source": "ai-review"}]
    monkeypatch.setattr(catchbudapest, "identify", lambda path, workdir: None)

    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    conn = db.connect()
    words = {r[0]: r[1] for r in conn.execute("SELECT key, note FROM vocab")}
    assert set(words) == {"kutya", "macska"}               # not ló, tehén or egér
    assert words["kutya"] == "A fix for kutya."
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 1
    scan = addons.scan_state(conn)
    assert scan["found"] == {"shortstories": ["ANKI/top.apkg"]}
    assert scan["skipped"] == [{"file": "old.colpkg"}]
    assert scan["retired"] == [{"file": "mok.apkg", "why": addons.by_id("magyarok").retired}]
    assert sorted(scan["unknown"]) == ["mine.apkg", "notes.pdf", "photos.zip"]
    assert addons.present(conn) == {"shortstories": "deck"}
    assert db.get_state(conn, "addons_folder") == str(folder)
    conn.close()

    # Again: nothing changed, nothing imported; a changed file is imported again.
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert {"done": True, "imported": 0} in out
    make_apkg(folder / "ANKI" / "top.apkg", {"Hungarian Short Stories": [("kutya", "dog"),
                                                                         ("macska", "cat"),
                                                                         ("egér", "mouse")]})
    out.clear()
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert {"done": True, "imported": 1} in out


def test_a_missing_folder_is_a_plain_error(tmp_path, monkeypatch):
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["import-folder", str(tmp_path / "nowhere")]) == 2
    assert "nowhere" in out[0]["error"]


def test_addons_in_one_collection_keep_independent_import_records(tmp_path, monkeypatch):
    folder = tmp_path / "decks"
    folder.mkdir()
    path = make_apkg(folder / "all.colpkg", {"Smart Hungarian Audio Course": [("kutya", "dog")],
                                             "Hungarian Short Stories": [("ház", "house")]})
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    args = ["import-folder", str(folder), "--no-pictures"]
    assert main(args) == 0
    assert out[-1] == {"done": True, "imported": 2}
    conn = db.connect()
    try:
        assert addons.parts_in(conn) == {"shac": 1, "shortstories": 1}
        # An older profile remembers only the most recent add-on from the collection.
        old = addons.imported_files(conn)[str(path)]["shortstories"]
        old["addon"] = "shortstories"
        db.set_state(conn, "addons_files", json.dumps({str(path): old}))
        assert main(args) == 0
        assert out[-1] == {"done": True, "imported": 1}
        assert main(args) == 0
        assert out[-1] == {"done": True, "imported": 0}
    finally:
        conn.close()


def test_the_panel_lists_what_is_in_found_and_missing(qapp, conn, tmp_path):
    from conftest import note
    from dateacher.anki import importer
    from dateacher.gui.addons_panel import AddonImport, AddonsPanel

    class NoMedia:
        def media_bytes(self, name):
            return None

    phrases = "MagyarOK 1 hasznos kifejezések::MagyarOK A1+: 1. Lecke"
    importer.import_notes(conn, [note(1, "Basic", phrases, {"Hungarian": "Szia!",
                                                             "English": "Hi!"})],
                          NoMedia(), tmp_path)
    db.set_state(conn, "addons_scan", json.dumps({
        "folder": "/home/x/Hungarian", "at": "2026-12-05T01:00:00+00:00",
        "found": {"dictionary": ["dict.apkg"]}, "skipped": [],
        "retired": [{"file": "mok.apkg", "why": "No longer imported."}],
        "unknown": ["The-500-Most-Frequent-Hungarian-Words.pdf"]}))
    panel = AddonsPanel(conn, AddonImport())
    assert panel.statuses["mok1phrases"] == ("In use", "in")
    assert panel.statuses["fsi"] == ("Built in", "in")
    assert "magyarok" not in panel.rows and "verbs" not in panel.rows   # not offered
    assert "Left alone: mok.apkg. No longer imported." in panel.others.text()
    for addon_id in ("mok1phrases", "fsi"):             # after a drawn tick, not a ✓
        shown = panel.rows[addon_id].text()
        assert "<img " in shown and "icon-check-" in shown
    assert panel.rows["dictionary"].text().startswith("Found in the folder")
    assert panel.rows["shac"].text() == "Not found"
    assert "The-500-Most-Frequent-Hungarian-Words.pdf" in panel.others.text()
    assert not panel.cancel.isVisible() and not panel.bar.isVisible()


def test_settings_opens_on_the_add_ons_tab(qapp, conn):
    from dateacher import config
    from dateacher.gui.addons_panel import AddonImport, AddonsPanel
    from dateacher.gui.settings_dialog import SettingsDialog
    d = SettingsDialog(config.Config(), addons_panel=AddonsPanel(conn, AddonImport()),
                       tab="Add-ons")
    assert d.tab_names[d.tabs.currentIndex()] == "Add-ons"


def test_the_runner_reads_the_workers_messages(qapp):
    from PySide6.QtCore import QProcess

    from dateacher.gui.addons_panel import AddonImport
    lines = [{"stage": "scan", "done": 2, "total": 4},
             {"scan": {"found": {}}},
             {"addon": "top2000", "name": "Hungarian Top 2000", "n": 1, "of": 1},
             {"stage": "save", "done": 1, "total": 2},
             {"imported": {"addon": "top2000", "notes": 2, "update_note": "Cards updated."}},
             {"addon_finished": "Hungarian Top 2000"},
             {"stage": "pictures", "done": 3, "total": 9},
             {"pictures": {"fetched": 9, "failed": 0, "unreachable": 0}},
             {"done": True, "imported": 1}]

    class Proc:                     # like QProcess: each read gives what's new
        out = "".join(json.dumps(x) + "\n" for x in lines).encode()

        def readAllStandardOutput(self):
            out, self.out = self.out, b""
            return out

    runner = AddonImport()
    said, results = [], []
    runner.progress.connect(lambda text, done, total: said.append(text))
    runner.finished.connect(lambda text, mark: results.append((text, mark)))
    runner.result = {"imported": [], "warnings": []}
    runner.proc = Proc()
    runner._read()
    assert said == ["Looking at the files in the folder", "Hungarian Top 2000 (1 of 1)",
                    "Hungarian Top 2000 (1 of 1): Merging and saving words",
                    "Downloading web pictures: 3 of 9"]
    runner._finished(0, QProcess.ExitStatus.NormalExit)
    # The text is a notice too (the tray's): the panel draws the mark before it.
    assert results == [("Imported: Hungarian Top 2000. Web pictures: 9 downloaded. Cards updated.",
                        "correct")]


def test_a_built_in_add_on_in_the_folder_is_left_to_the_app(tmp_path, no_fixes, monkeypatch):
    folder = tmp_path / "Hungarian"
    folder.mkdir()
    make_apkg(folder / "fsi.apkg", {"Hungarian FSI I Vocab and Basic Sentences": [
        ("Jó napot!", "Good day!")]})
    monkeypatch.setattr(catchbudapest, "identify", lambda path, workdir: None)
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    conn = db.connect()
    assert conn.execute("SELECT count(*) FROM vocab").fetchone()[0] == 0
    scan = addons.scan_state(conn)
    assert scan["found"] == {} and scan["skipped"] == [{"file": "fsi.apkg"}]


def test_a_deck_in_parts_says_how_many_you_have_not_a_progress(conn):
    from dateacher.gui.addons_panel import status_of
    dictionary = addons.by_id("dictionary")
    present = {"dictionary": "complete"}
    assert status_of(dictionary, present, {}, {"dictionary": 1}) == (
        "In use: you have 1 of its 3 parts", "in")
    assert status_of(dictionary, present, {}, {"dictionary": 3}) == (
        "In use: all 3 parts", "in")
    assert status_of(dictionary, present, {}, {}) == (     # imported some other way
        "In use: you have 1 of its 3 parts", "in")


def test_pictures_left_behind_are_fetched_by_the_next_folder_import(tmp_path, monkeypatch):
    """Cancelled during the pictures, or their server was down: importing the folder
    again fetches them, though no deck in it is new."""
    from conftest import top2000
    from dateacher.anki import importer

    class NoMedia:
        def media_bytes(self, name):
            return None

    conn = db.connect()                              # the profile's, as the import uses
    importer.import_notes(conn, [top2000(1, "dog", "kutya"), top2000(2, "cat", "macska")],
                          NoMedia(), tmp_path)
    conn.close()
    real = importer.download_pictures
    monkeypatch.setattr(importer, "download_pictures", lambda *a, **k: real(
        *a, **k, fetch=lambda url: b"\x89PNG\r\n\x1a\nrest"))
    folder = tmp_path / "Hungarian"
    folder.mkdir()
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["import-folder", str(folder)]) == 0
    assert {"pictures": {"fetched": 2, "failed": 0, "unreachable": 0}} in out
    assert {"stage": "pictures", "done": 0, "total": 2} in out
    out.clear()
    assert main(["import-folder", str(folder)]) == 0                 # nothing left: quiet
    assert not [m for m in out if "pictures" in m or m.get("stage") == "pictures"]


def test_a_course_is_imported_again_when_its_reader_reads_more(tmp_path):
    course = addons.Found(tmp_path / "stories.zip", "shortstories", size=8, mtime=1)
    deck = addons.Found(tmp_path / "fsi.apkg", "fsi", size=8, mtime=1)
    assert course.stamp == [8, 1, addons.COURSE_READER] and deck.stamp == [8, 1]


def test_cancel_lets_go_of_an_add_on_import_that_wont_end(qapp, qtbot, tmp_path, monkeypatch):
    """A folder import whose worker won't end even killed (stuck on a drive that stopped
    answering): Cancel lets go of it, and another import can start."""
    import time
    import types

    from PySide6.QtCore import QProcess

    from dateacher.gui import addons_panel
    from test_gui import unkillable
    worker = tmp_path / "worker.sh"
    worker.write_text("#!/bin/sh\ntrap '' TERM\necho '{\"stage\": \"scan\", \"done\": 0, "
                      "\"total\": 0}'\nsleep 30\n")
    worker.chmod(0o700)
    monkeypatch.setattr(addons_panel, "sys", types.SimpleNamespace(executable=str(worker)))
    runner = addons_panel.AddonImport()
    results = []
    runner.finished.connect(lambda text, mark: results.append(text))
    runner.start(str(tmp_path))
    qtbot.waitUntil(lambda: runner.status.startswith("Looking"), timeout=5_000)
    proc = unkillable(runner.proc)
    started = time.monotonic()
    runner.stop()
    qtbot.waitUntil(lambda: not runner.running, timeout=6_000)
    assert time.monotonic() - started < 5
    assert results == ["Import stopped. What was finished is kept; import again to do the "
                       "rest."]
    worker.write_text('#!/bin/sh\necho \'{"done": true, "imported": 0}\'\n')
    runner.start(str(tmp_path))
    assert runner.running and runner.proc is not proc
    qtbot.waitUntil(lambda: len(results) == 2, timeout=10_000)
    assert results[1].startswith("Nothing new to import")
    QProcess.kill(proc)                              # the one let go of ends at last:
    proc.waitForFinished(5_000)
    qapp.processEvents()
    assert len(results) == 2                         # what it says is no news


def test_a_fix_written_by_hand_ships_and_a_rebuild_keeps_it():
    """tools/addon_fixes_by_hand.jsonl: a deck's plain error no review caught (jég, ice,
    given another word's meaning), in the shipped fixes for the deck that has it."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import build_addon_fixes
    fix, = [r for r in addons.fixes() if r.get("key") == "jég"]
    assert fix["fields"]["en"] == "ice" and fix["for"] == ["shortstories"]
    rebuilt = build_addon_fixes.with_fixes_by_hand([{"key": "jég", "fields": {"en": "x"},
                                                     "source": "ai-review"},
                                                    {"key": "a", "fields": {}}])
    assert [r["key"] for r in rebuilt] == ["a", "jég"]
    assert rebuilt[1] == {"key": "jég", "fields": {"en": "ice", "meanings": ["ice"]},
                          "source": "by-hand"}
