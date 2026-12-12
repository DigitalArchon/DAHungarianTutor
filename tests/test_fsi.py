# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The FSI course, built in: its words and sentences with their recordings and fixes,
as the FSI deck's own notes, so importing that deck too changes nothing."""
import json

import pytest

from dateacher import addons, db, fsi
from dateacher.anki import importer
from dateacher.anki.model import Card, Note

DECK = fsi.DECK


def row(nid, hu, en, sound):
    return {"id": nid, "fields": {"Expression": hu, "Audio": f"[sound:{sound}]",
                                  "Meaning": en}}


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    audio = tmp_path / "fsi_audio"
    audio.mkdir()
    (audio / "Hungarian_FSI_1_a.mp3").write_bytes(b"ID3 jo napot")
    (audio / "Hungarian_FSI_1_b.mp3").write_bytes(b"ID3 kis ur")
    data = tmp_path / "fsi.jsonl"
    rows = [{"deck": DECK, "version": "v1", "licence": "public domain"},
            row(1001, "Jó napot!", "Good day!", "Hungarian_FSI_1_a.mp3"),
            # The course's own text stays (it keys the item, under its recording); what
            # the learner sees is its card, corrected.
            {**row(1002, "Jó napot. Kis úr", "Hello, Mr. Little!", "Hungarian_FSI_1_b.mp3"),
             "card": {"hu": "Jó napot, Kis úr!", "en": "Good day, Mr. Kis!",
                      "note": "Kis is a surname here."}}]
    data.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8")
    monkeypatch.setattr(fsi, "data_file", lambda: data)
    monkeypatch.setattr(fsi, "audio_dir", lambda: audio)
    # No add-on fix reaches the FSI course any more: its corrections are in its own file.
    monkeypatch.setattr(addons, "_FIXES", [
        {"key": "jó napot. kis úr", "source": "ai-review", "fields": {"en": "WRONG LAYER"}}])
    monkeypatch.setattr(addons, "fixes", lambda: addons._FIXES)
    return data


def test_the_course_installs_with_its_recordings_and_fixes(conn, tmp_path, shipped):
    assert fsi.needs_install(conn)
    assert fsi.install(conn) == 2 and not fsi.needs_install(conn)
    words = {r["key"]: r for r in conn.execute("SELECT key, hu, en, note, kind, audio, deck "
                                               "FROM vocab")}
    kis = words["jó napot. kis úr"]
    assert (kis["hu"], kis["en"], kis["note"]) == (                 # its card, in our deck
        "Jó napot, Kis úr!", "Good day, Mr. Kis!", "Kis is a surname here.")
    assert {w["deck"] for w in words.values()} == {db.OUR_DECK}
    assert words["jó napot. kis úr"]["kind"] == "phrase"                   # a sentence lesson
    (file,) = json.loads(words["jó napot"]["audio"])
    assert next((tmp_path / "data").rglob(file)).read_bytes() == b"ID3 jo napot"


def test_the_published_fsi_deck_is_refused_and_a_changed_copy_is_a_deck_of_its_own(
        conn, tmp_path, shipped, monkeypatch):
    fsi.install(conn)
    before = conn.execute("SELECT count(*) FROM vocab_sources").fetchone()[0]

    class Media:
        def media_bytes(self, name):
            return b"ID3 the deck's own copy"

    def deck_notes(meaning):
        return [Note(note_id=1001, notetype="Basic Audio", tags=[],
                     fields={"Expression": "Jó napot!",
                             "Audio": "[sound:Hungarian_FSI_1_a.mp3]", "Meaning": meaning},
                     cards=[Card(5, 0, DECK, 0, 0, 0, 0)])]

    original = deck_notes("Good day!")
    monkeypatch.setattr(fsi, "_original", lambda: {
        "notes": {"1001": fsi.note_hash(original[0].fields)}})
    result = importer.import_notes(conn, original, Media(), tmp_path / "data" / "media")
    assert result.refused == [DECK] and result.words_new == 0
    assert conn.execute("SELECT count(*) FROM vocab_sources").fetchone()[0] == before
    # Someone's own copy, changed: imported as is, apart from ours.
    result = importer.import_notes(conn, deck_notes("Hello there!"), Media(),
                                   tmp_path / "data" / "media")
    assert result.refused == [] and result.words_new == 0
    assert [r[0] for r in conn.execute(
        "SELECT deck FROM study_vocab WHERE key='jó napot'")] == [db.OUR_DECK]
    rows = dict(conn.execute("SELECT deck, en FROM vocab WHERE key='jó napot'").fetchall())
    assert rows[f"{DECK} (imported)"] == "Hello there!"
    assert db.OUR_DECK in rows and rows[db.OUR_DECK] != "Hello there!"


def test_nothing_shipped_does_nothing(conn):
    assert not fsi.needs_install(conn) and fsi.install(conn) == 0


def test_a_newer_build_retires_what_it_left_out_but_not_your_own_import(conn, tmp_path,
                                                                        shipped):
    fsi.install(conn)

    class NoMedia:
        def media_bytes(self, name):
            return None

    # An item from the FSI deck itself that the build leaves out as dated.
    yours = Note(note_id=1003, notetype="Basic Audio", tags=[],
                 fields={"Expression": "Írógép", "Audio": "", "Meaning": "typewriter"},
                 cards=[Card(6, 0, DECK, 0, 0, 0, 0)])
    importer.import_notes(conn, [yours], NoMedia(), tmp_path / "data" / "media")
    rows = [json.loads(line) for line in shipped.read_text(encoding="utf-8").splitlines()]
    rows[0]["version"] = "v2"
    shipped.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows[:2]),
                       encoding="utf-8")
    assert fsi.needs_install(conn) and fsi.install(conn) == 1
    keys = {r[0] for r in conn.execute("SELECT key FROM vocab")}
    assert keys == {"jó napot", "írógép"}


def test_a_misspelt_item_joins_its_word_in_our_deck(conn, tmp_path, shipped):
    rows = [json.loads(line) for line in shipped.read_text(encoding="utf-8").splitlines()]
    rows[0]["version"] = "v2"
    rows.append({**row(1003, "tó, tavat", "lake", "Hungarian_FSI_1_a.mp3"),
                 "joins": {"target": "tó", "hu": "tó"}})
    rows.append(row(1004, "tó", "lake, pond", "Hungarian_FSI_1_b.mp3"))
    shipped.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
    fsi.install(conn)
    found = conn.execute("SELECT key, deck FROM vocab WHERE key LIKE 'tó%'").fetchall()
    assert [tuple(r) for r in found] == [("tó", db.OUR_DECK)]          # one word, not two
