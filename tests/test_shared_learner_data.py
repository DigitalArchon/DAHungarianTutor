# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the learner did to a word stays with it when copies come to share one card, when
the card's deck goes, and when the retired add-ons are taken out."""
import json
import sqlite3

import pytest

from dateacher import corrections, db, deck, decks, lessons, paths, shared
from dateacher.grammar import review

T = "2026-12-01T00:00:00+00:00"


@pytest.fixture
def old():
    """A profile as 1.0.0b1 left it (each deck's copy its own card); db.migrate(old)
    upgrades it."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    db.migrate(conn, target=21)
    yield conn
    conn.close()


def word(conn, name, key, en="x", note=None):
    """A word of deck `name` with its source (ours: from the shipped deck) and items."""
    vid = conn.execute("INSERT INTO vocab(deck, key, hu, en, meanings, created_at, updated_at) "
                       "VALUES(?, ?, ?, ?, ?, ?, ?)",
                       (name, key, key, en, json.dumps([en]), T, T)).lastrowid
    ours = name == db.OUR_DECK
    conn.execute("INSERT INTO vocab_sources(vocab_id, origin, anki_note_id, deck, notetype, "
                 "fields, hu, en, imported_at) VALUES(?, ?, ?, ?, 'n', '{}', ?, ?, ?)",
                 (vid, deck.DECK if ours else name, -vid if ours else 1000 + vid, name, key,
                  en, T))
    for direction in ("hu_en", "en_hu"):
        conn.execute("INSERT INTO items(kind, ref_id, direction) VALUES('vocab', ?, ?)",
                     (vid, direction))
    return vid


def study(conn, vid, at="2026-12-05T00:00:00+00:00", suspended=0):
    item = conn.execute("SELECT id FROM items WHERE kind='vocab' AND ref_id=? AND "
                        "direction='hu_en'", (vid,)).fetchone()[0]
    conn.execute("UPDATE items SET fsrs_state='{}', due_at='2026-12-20', introduced_at=?, "
                 "suspended=? WHERE id=?", (at, suspended, item))
    conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                 "VALUES(?, ?, ?, 'correct')", (item, at, at))


def card(conn, key):
    return conn.execute("SELECT * FROM study_vocab WHERE key=?", (key,)).fetchone()


def test_your_corrections_of_a_copy_count_on_the_built_in_card_it_joins(old):
    word(old, db.OUR_DECK, "ház", "house")
    mine = word(old, "My Deck", "ház", "house")
    word(old, "My Deck", "kert", "garden")
    corrections.set_fields(old, mine, {"en": "home"}, "user")
    corrections.accept_answer(old, mine, "dwelling", True)
    corrections.accept_answer(old, mine, "hazat", False)
    db.migrate(old)
    v = card(old, "ház")
    assert v["deck"] == db.OUR_DECK
    # Our wording first; what you taught your copy still shows and counts.
    assert lessons.card_meanings(old, v) == (["house", "home"], ["dwelling"])
    item = old.execute("SELECT id FROM items WHERE ref_id=? AND direction='en_hu'",
                       (v["id"],)).fetchone()[0]
    assert "hazat" in lessons.build(old, item).accepted


def test_another_decks_own_wording_stays_off_a_built_in_card(old):
    word(old, db.OUR_DECK, "ház", "house")
    theirs = word(old, "Other", "ház", "building")
    corrections.set_fields(old, theirs, {"note": "a note of yours"}, "user")
    db.migrate(old)
    assert lessons.card_meanings(old, card(old, "ház")) == (["house"], [])


def test_your_edit_stays_with_the_word_when_the_deck_it_was_made_on_goes(old):
    stories = word(old, "Hungarian Short Stories", "kutya", "dog")
    study(old, stories)
    word(old, "My Deck", "kutya", "dog")
    db.migrate(old)
    corrections.set_fields(old, stories, {"en": "hound"}, "user")
    decks.remove(old, "Hungarian Short Stories")
    v = card(old, "kutya")
    assert (v["deck"], v["en"]) == ("My Deck", "hound")
    assert corrections.get(old, "My Deck", "kutya")["source"] == "user"


def test_a_suspension_passed_to_the_card_does_not_come_back_later(old):
    stories = word(old, "Hungarian Short Stories", "kutya")
    study(old, stories)
    mine = word(old, "My Deck", "kutya")
    study(old, mine, at="2026-11-01T00:00:00+00:00", suspended=1)
    db.migrate(old)
    suspended = "SELECT suspended FROM items WHERE ref_id=? AND direction='hu_en'"
    assert old.execute(suspended, (stories,)).fetchone()[0] == 1     # yours, kept
    review.bring_back(old, stories)
    ours = word(old, db.OUR_DECK, "kutya")       # a later deck: the card moves to ours
    shared.rebuild(old)
    assert card(old, "kutya")["id"] == ours
    assert old.execute(suspended, (ours,)).fetchone()[0] == 0


def _retiring(conn, monkeypatch, tmp_path):
    path = tmp_path / "deck.jsonl"
    path.write_text(json.dumps({"deck": deck.DECK, "version": "v2",
                                "replaces": ["magyarok", "verbs"]}) + "\n", "utf-8")
    monkeypatch.setattr(deck, "cards_file", lambda: path)
    db.set_state(conn, "deck_version", "v2")


def test_taking_out_magyarok_counts_and_names_only_what_went(old, monkeypatch, tmp_path):
    alma = word(old, "MagyarOK+", "alma")             # its card; Short Stories keeps it
    study(old, alma)
    word(old, "Hungarian Short Stories", "alma")
    study(old, word(old, "MagyarOK+", "körte"))       # only MagyarOK had it
    db.migrate(old)
    _retiring(old, monkeypatch, tmp_path)
    note = decks.retire_add_ons(old)
    assert note["lost"] == 1
    assert note["addons"] == ["MagyarOK A1+ & A2+ (with audio)"]   # no verbs imported
    assert old.execute("SELECT fsrs_state FROM items i JOIN study_vocab v ON v.id=i.ref_id "
                       "WHERE v.key='alma' AND direction='hu_en'").fetchone()[0] == "{}"


def test_a_busy_database_leaves_no_copy_for_each_try(monkeypatch, tmp_path):
    conn = db.connect(timeout=0.1)
    study(conn, word(conn, "MagyarOK+", "alma"))
    _retiring(conn, monkeypatch, tmp_path)
    other = sqlite3.connect(paths.database_file(), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")                  # an import holds the database
    for _ in range(3):
        with pytest.raises(sqlite3.OperationalError):
            decks.retire_add_ons(conn)
    assert decks.retire_due(conn)                     # tried again later
    assert not list((paths.backups_dir() / "before-retired-add-ons").glob("*.db"))
    other.rollback()
    other.close()
    assert decks.retire_add_ons(conn)["words"] == 1
    assert len(list((paths.backups_dir() / "before-retired-add-ons").glob("*.db"))) == 1
    conn.close()
