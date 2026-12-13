# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import random
import sqlite3
from collections import Counter
from contextlib import closing

import pytest

from conftest import lessons_done
from dateacher import db, lessons, paths
from dateacher.grammar import syllabus
from dateacher.grammar.verb_practice import STATE, Options, Progress, Session, add_reviews
from dateacher.grammar.verbs import forms, read_forms


def b4_profile(monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(db, "MIGRATIONS", db.MIGRATIONS[:25])
        return db.connect()


def test_upgrade_keeps_real_misses_and_ends_weak_practice(monkeypatch):
    p = Progress(done=[1])
    for f in read_forms("verb_endings_b4.tsv"):
        if f.base == "felel":
            p.record(f, "form", True, 1)
    live = next(f for f in forms() if f.word == "énekelek")
    p.record(live, "vowel", True, 2)
    with closing(b4_profile(monkeypatch)) as c:
        db.set_state(c, STATE, p.encoded())
    with closing(db.connect()) as c:
        after = Progress.load(c)
        assert after.done == [1] and "felel" in db.get_state(c, db.VERB_NOTE)
        for key, r in after.records.items():
            assert r.recent == p.records[key].recent and r.due == p.records[key].due
            assert r.trouble == ({"énekel": "vowel"} if key == live.skill else {})
        session = Session(after, Options("weak", style="type", size=0), random.Random(12))
        for _ in range(100):
            if not session.current:
                break
            assert session.answer(session.current.form.word)[0]
        assert not after.weak() and session.current is None
        db.set_state(c, STATE, after.encoded())
    with closing(db.connect()) as c:
        assert not Progress.load(c).weak()
    backup, = paths.backups_dir().glob("*.db")
    with closing(sqlite3.connect(backup)) as c:
        assert Progress.load(c) == p


def test_upgrade_refreshes_24_drills_and_pauses_six_preserving_history(monkeypatch):
    old = read_forms("verb_endings_b4.tsv")
    with closing(b4_profile(monkeypatch)) as c:
        syllabus.sync(c, syllabus.load())
        lessons_done(c)
        assert add_reviews(c, Counter(old)) == 30
        c.execute("UPDATE forms SET audio='old.wav'")
        c.execute("INSERT INTO reviews(item_id, shown_at, result) "
                  "SELECT id, 'x', 'correct' FROM items WHERE kind='form'")
        schedule = c.execute("SELECT id,fsrs_state,due_at FROM items WHERE kind='form' "
                             "ORDER BY id").fetchall()
    with closing(db.connect()) as c:
        assert c.execute("SELECT id,fsrs_state,due_at FROM items WHERE kind='form' "
                         "ORDER BY id").fetchall() == schedule
        current = {f.word: f for f in forms()}
        rows = c.execute("SELECT i.id, i.suspended, f.form, f.base FROM items i "
                         "JOIN forms f ON i.ref_id=f.id JOIN reviews r ON i.id=r.item_id "
                         "WHERE i.kind='form'").fetchall()
        assert len(rows) == 30 and sum(row["suspended"] for row in rows) == 6
        for item, suspended, word, base in rows:
            assert suspended == (base == "felel")
            if not suspended:
                lesson = lessons.build_form(c, item)
                assert lesson.hu == current[word].sentence
                assert current[word].english in lesson.en and not lesson.audio
        assert "Paused" in db.get_state(c, db.VERB_NOTE)


@pytest.mark.parametrize("column", ["prompt_hu", "prompt_en", "accepted"])
def test_other_drills_with_same_verb_and_answer_are_untouched(monkeypatch, column):
    with closing(b4_profile(monkeypatch)) as c:
        syllabus.sync(c, syllabus.load())
        lessons_done(c)
        add_reviews(c, Counter(read_forms("verb_endings_b4.tsv")))
        c.execute(f"UPDATE forms SET {column}='other', audio='keep.wav'")
        before = c.execute("SELECT * FROM forms ORDER BY id").fetchall()
    with closing(db.connect()) as c:
        assert c.execute("SELECT * FROM forms ORDER BY id").fetchall() == before
        assert not c.execute("SELECT 1 FROM items WHERE kind='form' AND suspended").fetchone()
        assert not db.get_state(c, db.VERB_NOTE)
