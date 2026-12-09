# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Each deck apart in the word list, and a deck you imported removed again."""
import json

import pytest

from conftest import easy, magyarok
from dateacher import addons, corrections, db, decks, lessons, paths
from dateacher.anki import importer


class NoMedia:
    def media_bytes(self, name):
        return None


def fill(conn, media):
    """Our deck's ház, and MagyarOK's ház and kutya."""
    importer.import_notes(conn, [easy(1, "ház", "house", deck="DATeacher")], NoMedia(), media,
                          builtin=True)
    importer.import_notes(conn, [magyarok(2, "ház", "~ak", "house"),
                                 magyarok(3, "kutya", "~k", "dog")], NoMedia(), media)


@pytest.fixture
def two_decks(conn, tmp_path):
    fill(conn, tmp_path / "m")
    return conn


def word(conn, deck, key):
    return conn.execute("SELECT * FROM vocab WHERE deck=? AND key=?", (deck, key)).fetchone()


def test_a_deck_you_imported_goes_with_everything_of_yours_on_it(two_decks):
    conn = two_decks
    kutya = word(conn, "MagyarOK+", "kutya")["id"]
    lessons.set_known(conn, kutya, True)
    corrections.set_fields(conn, kutya, {"en": "hound"}, "user")
    conn.execute("INSERT INTO flags(vocab_id, reason, created_at) VALUES(?, 'user', 't')",
                 (kutya,))
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND kind='vocab'",
                        (kutya,)).fetchone()[0]
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 't', 'correct')",
                 (item,))
    db.set_state(conn, "addons_files", json.dumps(
        {"/f/mok.apkg": {"magyarok": {"stamp": [1]}, "other": {"stamp": [2]}}}))
    assert decks.listed(conn) == [(db.OUR_DECK, 1), ("MagyarOK+", 2)]
    assert decks.studied(conn, "MagyarOK+") == 1
    assert decks.remove(conn, "MagyarOK+") == 2
    assert decks.listed(conn) == [(db.OUR_DECK, 1)]         # ours stays, its ház too
    for table in ("vocab_sources", "flags", "reviews"):
        assert conn.execute(f"SELECT count(*) FROM {table} WHERE "
                            + ("vocab_id IN (SELECT id FROM vocab WHERE deck='MagyarOK+')"
                               if table != "reviews" else f"item_id={item}")).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM items WHERE kind='vocab' AND ref_id=?",
                        (kutya,)).fetchone()[0] == 0
    # Its file is no longer counted as imported: a folder import brings it back.
    assert addons.imported_files(conn) == {"/f/mok.apkg": {"other": {"stamp": [2]}}}
    with pytest.raises(ValueError):
        decks.remove(conn, db.OUR_DECK)


def test_removing_a_deck_puts_a_copy_of_the_word_list_aside_first(tmp_path, monkeypatch):
    from dateacher.__main__ import main
    with db.connect() as profile:                     # the word list the worker opens
        fill(profile, tmp_path / "m")
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["remove-deck", "MagyarOK+"]) == 0
    assert {"removed": {"deck": "MagyarOK+", "words": 2}} in out
    assert list(paths.backups_dir().glob("dateacher-*.db"))
    assert main(["remove-deck", db.OUR_DECK]) == 2               # ours: refused


def test_the_word_list_shows_one_deck_and_removes_only_one_you_imported(two_decks, qapp,
                                                                       monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from dateacher.gui import word_list
    from dateacher.gui.media import PictureFetcher
    wl = word_list.WordListWindow(two_decks, PictureFetcher(two_decks))
    # The theme's font, as the app's stylesheet gives it: a table has it only once polished.
    wl.setStyleSheet("QTableView { font-size: 16px; }")
    wl.refresh()
    assert [wl.decks.itemText(i) for i in range(wl.decks.count())] == [
        "All decks", "DAHungarianTutor (1)", "MagyarOK+ (2)"]
    assert wl.proxy.rowCount() == 3 and not wl.remove.isEnabled()
    wl.decks.setCurrentIndex(1)                                     # ours: can't remove
    assert wl.proxy.rowCount() == 1 and not wl.remove.isEnabled()
    wl.decks.setCurrentIndex(2)
    assert wl.proxy.rowCount() == 2 and wl.remove.isEnabled()
    assert {wl.proxy.index(r, 5).data() for r in range(2)} == {"MagyarOK+"}
    wl.decks.setCurrentIndex(0)
    wl.resize(1100, 680)
    wl.show()
    qapp.processEvents()
    metrics = wl.table.fontMetrics()                        # never "DAHu…"
    assert wl.table.columnWidth(5) >= metrics.horizontalAdvance("DAHungarianTutor")
    assert wl.table.columnWidth(2) >= metrics.horizontalAdvance("handkerchief")
    wl.decks.setCurrentIndex(2)
    started = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(word_list.QProcess, "start", lambda self: started.append(
        self.arguments()))
    wl._remove_deck()
    assert started == [["-I", "-m", "dateacher", "remove-deck", "MagyarOK+"]]
    decks.remove(two_decks, "MagyarOK+")                          # what the worker does
    wl._removed("MagyarOK+", 0)
    assert "was removed" in wl.counter.text()
    assert [wl.decks.itemText(i) for i in range(wl.decks.count())] == [
        "All decks", "DAHungarianTutor (1)"]
    assert wl.proxy.rowCount() == 1
