# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""M6: phrase of the day, stats, new words, Anki write-back."""
import json
from datetime import datetime, timedelta

from conftest import fsi, magyarok
from dateacher import db, lessons, phrase, stats
from dateacher.anki import importer


class NoMedia:
    def media_bytes(self, name):
        return None


def at(h, day=4):
    # Local time, as the app reads the clock.
    return datetime(2026, 12, day, h).astimezone()


def test_phrase_of_the_day_once_after_the_morning(conn, tmp_path):
    importer.import_notes(conn, [fsi(1, "Jó étvágyat!", "Enjoy your meal!"),
                                 fsi(2, "Ez egy nagyon hosszú mondat amit senki sem mond.", "x"),
                                 fsi(3, "Jó éjszakát!", "Good night!")], NoMedia(), tmp_path)
    assert not phrase.due(conn, at(6), "07:00")
    assert phrase.due(conn, at(8), "07:00")
    first = phrase.choose(conn, at(8))
    assert not phrase.due(conn, at(9), "07:00")
    assert phrase.due(conn, at(8, day=5), "07:00")
    second = phrase.choose(conn, at(8, day=5))
    assert second != first                                   # a new one each day
    hu = {conn.execute("SELECT hu FROM vocab WHERE id=?", (v,)).fetchone()[0]
          for v in (first, second)}
    assert hu == {"Jó étvágyat!", "Jó éjszakát!"}            # the long one is skipped
    lesson = lessons.build_phrase(conn, first)
    assert lesson.mode == "phrase" and lesson.en == "Enjoy your meal!"


def test_the_phrases_of_the_day_come_round_again(conn, tmp_path):
    assert not phrase.due(conn, at(8), "07:00")              # none at all: none owed
    importer.import_notes(conn, [fsi(1, "Jó étvágyat!", "Enjoy your meal!"),
                                 fsi(3, "Jó éjszakát!", "Good night!")], NoMedia(), tmp_path)
    days = [phrase.choose(conn, at(8, day=d)) for d in (4, 5, 6, 7)]
    assert days[0] != days[1] and days[2:] == days[:2]
    assert phrase.due(conn, at(8, day=8), "07:00")


def test_a_phrase_marked_known_does_not_come_again(conn, tmp_path):
    importer.import_notes(conn, [fsi(1, "Jó étvágyat!", "Enjoy your meal!"),
                                 fsi(3, "Jó éjszakát!", "Good night!")], NoMedia(), tmp_path)
    first = phrase.choose(conn, at(8))
    lessons.set_known(conn, first, True)
    after = {phrase.choose(conn, at(9)) for _ in range(3)}       # round and round again
    assert len(after) == 1 and first not in after
    lessons.set_known(conn, after.pop(), True)
    assert phrase.choose(conn, at(10)) is None and not phrase.due(conn, at(8, day=5), "07:00")


def test_stats_and_streak(conn, tmp_path):
    importer.import_notes(conn, [magyarok(1, "ház", "~", "house")], NoMedia(), tmp_path)
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en'").fetchone()[0]
    now = datetime.now().astimezone()
    for days_ago, result in ((0, "correct"), (1, "wrong"), (2, "correct"), (4, "correct")):
        t = db.iso(now - timedelta(days=days_ago))
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, ?)", (item, t, t, result))
    conn.execute("UPDATE items SET fsrs_state='{}', due_at=? WHERE id=?",
                 (db.iso(now + timedelta(days=1)), item))
    s = stats.summary(conn, now)
    assert s.streak == 3 and s.reviews_today == 1 and s.accuracy_week == 0.75
    assert s.forecast[1][1] == 1 and s.learning == 1


def test_new_words_from_exercises(conn, tmp_path):
    importer.import_notes(conn, [magyarok(1, "ház", "~", "house")], NoMedia(), tmp_path)
    from dateacher.grammar import syllabus
    syllabus.sync(conn, syllabus.load())
    item = conn.execute("SELECT id FROM items WHERE kind='grammar' LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO exercises(item_id, type, payload, status, created_at) VALUES(?, "
                 "'cloze_suffix', ?, 'used', 'x')", (item, json.dumps(
                     {"new_words": [{"hu": "sebész", "en": "surgeon"},
                                    {"hu": "ház", "en": "house"}]})))
    assert stats.new_words(conn) == [("sebész", "surgeon")]
    assert stats.add_words(conn, stats.new_words(conn)) == 1
    assert stats.new_words(conn) == []
    assert conn.execute("SELECT count(*) FROM items WHERE kind='vocab' AND ref_id=(SELECT id "
                        "FROM vocab WHERE key='sebész')").fetchone()[0] == 2


def test_words_you_add_stay_over_every_import(conn, tmp_path):
    importer.import_notes(conn, [magyarok(1, "ház", "~", "house")], NoMedia(), tmp_path)
    assert stats.add_words(conn, [("pályaudvar", "railway station"),
                                  ("menetrend", "timetable")],
                           source="met in a conversation") == 2
    # Any later import (another deck, or a new built-in deck after an update) rebuilds
    # the words from their notes.
    r = importer.import_notes(conn, [magyarok(2, "kert", "~", "garden")], NoMedia(), tmp_path)
    assert r.words_removed == 0
    keys = {k for (k,) in conn.execute("SELECT key FROM vocab")}
    assert {"pályaudvar", "menetrend", "ház", "kert"} <= keys
    menetrend = conn.execute("SELECT en FROM vocab WHERE key='menetrend'").fetchone()[0]
    assert menetrend == "timetable"


def test_words_added_before_they_kept_a_note_get_one_on_update(tmp_path):
    path = tmp_path / "old.db"
    old = db.connect(path)
    importer.import_notes(old, [magyarok(1, "ház", "~", "house")], NoMedia(), tmp_path)
    stats.add_words(old, [("pályaudvar", "railway station")],
                    source="glossed in a DATeacher exercise")
    # As an older version left it: the word, but no note.
    old.execute("DELETE FROM vocab_sources WHERE origin=?", (stats.ADDED_DECK,))
    old.execute(f"PRAGMA user_version={db.MIGRATIONS.index(db._added_words_keep_a_note)}")
    old.close()
    conn = db.connect(path)
    importer.import_notes(conn, [magyarok(2, "kert", "~", "garden")], NoMedia(), tmp_path)
    assert conn.execute("SELECT en FROM vocab WHERE key='pályaudvar'").fetchone()[0] == \
        "railway station"
    conn.close()
