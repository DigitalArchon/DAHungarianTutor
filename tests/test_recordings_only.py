# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A recordings-only add-on (the Hungarian Dictionary): its recordings go onto the words
the learner has, and nothing else of it is used: no words of its own, no meanings."""
import json

import pytest

from conftest import easy, note
from dateacher import db
from dateacher.anki import importer

DICT = "The Hungarian Dictionary (with audio) 1/3"


class Media:
    def media_bytes(self, name):
        return b"ID3" + name.encode()


def entry(nid, hu, en, audio, picture=""):
    return note(nid, "Basic", DICT, {"Front": f"{hu}[sound:{audio}]",
                                     "Back": en + (f'<img src="{picture}">' if picture else "")})


def _import(conn, tmp_path, notes):
    return importer.import_notes(conn, notes, Media(), tmp_path / "media")


def words(conn):
    return {r["key"]: r for r in conn.execute("SELECT * FROM vocab")}


def test_its_recordings_go_onto_your_words_and_nothing_else(conn, tmp_path):
    _import(conn, tmp_path, [easy(1, "kutya", "dog"), easy(2, "macska", "cat")])
    items = conn.execute("SELECT count(*) FROM items").fetchone()[0]
    got = _import(conn, tmp_path, [entry(10, "kutya", "hound, cur", "kutya.mp3", "kutya.jpg"),
                                   entry(11, "fiáker", "hackney carriage", "fiaker.mp3")])
    w = words(conn)
    assert set(w) == {"kutya", "macska"}                     # no fiáker
    assert len(json.loads(w["kutya"]["audio"])) == 1
    assert "hound" not in w["kutya"]["meanings"] and w["kutya"]["en"] == "dog"
    assert json.loads(w["kutya"]["images"]) == []            # its pictures aren't taken
    assert got.words_new == 0
    # No card of its own anywhere: no lessons, no source, nothing in the Words list.
    assert conn.execute("SELECT count(*) FROM items").fetchone()[0] == items
    assert conn.execute("SELECT count(*) FROM vocab_sources WHERE origin=?",
                        (DICT,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM study_vocab").fetchone()[0] == 2
    # Kept with its word: a later import of another deck keeps the recording.
    _import(conn, tmp_path, [easy(3, "ló", "horse")])
    assert len(json.loads(words(conn)["kutya"]["audio"])) == 1


def test_its_recordings_go_onto_the_same_word_in_every_deck(conn, tmp_path):
    """The dictionary has no deck of its own words: its recordings go onto the same word
    in each of your decks, and onto a deck imported after it too."""
    _import(conn, tmp_path, [easy(1, "kutya", "dog"), easy(2, "kutya", "dog", deck="Other")])
    _import(conn, tmp_path, [entry(10, "kutya", "hound", "kutya.mp3")])
    _import(conn, tmp_path, [easy(3, "kutya", "dog", deck="Third")])
    rows = conn.execute("SELECT deck, audio FROM vocab WHERE key='kutya' ORDER BY deck").fetchall()
    assert [r["deck"] for r in rows] == ["Hungarian easy", "Other", "Third"]
    recordings = {name for r in rows for name in json.loads(r["audio"])}
    assert len(recordings) == 1 and all(json.loads(r["audio"]) for r in rows)
    assert conn.execute("SELECT count(*) FROM vocab_sources WHERE origin=?",
                        (DICT,)).fetchone()[0] == 0          # a lender, not a source
    assert conn.execute("SELECT count(*) FROM lent_notes").fetchone()[0] == 1


@pytest.fixture
def folder(tmp_path):
    from test_addons import make_apkg
    f = tmp_path / "Hungarian"
    f.mkdir()
    make_apkg(f / "stories.apkg", {"Hungarian Short Stories": [("kutya", "dog")]})
    make_apkg(f / "dict1.apkg", {DICT: [("kutya", "dog"), ("fiáker", "cab")]})
    return f


def test_the_folder_imports_it_last_and_again_when_your_words_change(folder, monkeypatch):
    from dateacher.__main__ import main
    from dateacher.courses import catchbudapest
    from test_addons import make_apkg
    monkeypatch.setattr(catchbudapest, "identify", lambda path, workdir: None)
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert [m["addon"] for m in out if "addon" in m] == ["shortstories", "dictionary"]
    conn = db.connect()
    assert {r[0] for r in conn.execute("SELECT key FROM vocab")} == {"kutya"}
    conn.close()
    out.clear()
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert not [m for m in out if "addon" in m]               # nothing changed
    # A deck brings new words: the dictionary comes again, for them.
    make_apkg(folder / "stories.apkg", {"Hungarian Short Stories": [("kutya", "dog"),
                                                                ("fiáker", "cab")]})
    out.clear()
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert [m["addon"] for m in out if "addon" in m] == ["shortstories", "dictionary"]
    out.clear()
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert not [m for m in out if "addon" in m]


def test_once_imported_it_shows_as_in_use_not_as_waiting_to_be_imported(conn, tmp_path):
    """It has no words of its own, so its being in can't be seen from the words' sources:
    the add-ons list said "Found in the folder: import it" for ever after."""
    from dateacher import addons
    from dateacher.gui.addons_panel import status_of
    dictionary = addons.by_id("dictionary")
    found = {"dictionary": ["ANKI/dict.apkg"]}
    assert status_of(dictionary, addons.present(conn), found, {})[1] == "found"
    _import(conn, tmp_path, [easy(1, "kutya", "dog")])
    _import(conn, tmp_path, [entry(10, "fiáker", "hackney carriage", "fiaker.mp3")])
    assert addons.present(conn)["dictionary"] == "complete"     # lent nothing, still in
    assert status_of(dictionary, addons.present(conn), found, {"dictionary": 1}) == (
        "In use: you have 1 of its 3 parts", "in")
