# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import random
from collections import Counter

import pytest

from conftest import lessons_done
from dateacher import db, lessons
from dateacher.grammar import course, syllabus
from dateacher.grammar.verb_practice import STATE, STYLES, Options, Progress, Session, add_reviews
from dateacher.grammar.verbs import PEOPLE, forms, stage_forms


def play(s):
    while q := s.current:
        assert s.answer(PEOPLE[q.form.person] if q.reverse else q.form.word)[0]


def test_course_sequence_and_choice_quality(conn):
    progress = Progress()
    for stage in range(1, 18):
        assert progress.next_stage == stage
        s = Session(progress, Options(stage=stage), random.Random(stage))
        assert len(s.pending) == 10
        if stage == 10:
            assert all(q.style == "sentence" for q in s.pending)
            for i in range(0, 10, 2):
                a, b = s.pending[i].form, s.pending[i+1].form
                assert (a.base, a.person) == (b.base, b.person) and a.word != b.word
        play(s)
        assert s.unaided == s.right == s.asked == 10
    db.set_state(conn, STATE, progress.encoded())
    assert Progress.load(conn) == progress
    assert not course.done(conn)


@pytest.mark.parametrize("style", STYLES)
def test_all_drills(style):
    for stage in range(1, 18):
        s = Session(Progress(), Options("stage", stage, style, 50), random.Random(31))
        for q in s.pending:
            if q.choices:
                assert sum(q.correct(c) for c in q.choices) == 1
            if q.source:
                assert q.source.person != q.form.person and q.source.base == q.form.base
        play(s)


def test_errors_recur_with_then_without_help_and_do_not_inflate_scores():
    s = Session(Progress(), Options("stage", 1, "type"), random.Random(7))
    first = s.current.form
    s.answer("wrong")
    assert s.pending[2].reminder and s.pending[2].form == first
    assert s.pending[-1].form == first and not s.pending[-1].reminder
    assert s.pending[5].form.skill == first.skill and s.pending[5].form.base != first.base
    s.answer(s.current.form.word, helped=True)
    play(s)
    assert (s.asked, s.right, s.unaided, s.helped, s.repeated) == (10, 9, 8, 1, 4)
    assert s.reasons == {"form": 1, "help": 1}


def test_diverse_recall_and_weakness():
    p = Progress()
    a, b = [f for f in stage_forms(1) if f.ending == "-ok"][:2]
    for _ in range(6):
        p.record(a, "", True, 50)
    r = p.records[a.skill]
    assert r.label(2) == "Practising" and r.due == 80
    p.record(b, "", True, 51)
    assert r.label(2) == "Confident"
    p.record(a, "vowel", True, 52)
    assert r.label(2) == "Needs work" and r.due == 53
    assert a in p.weak() and b in p.weak()
    assert all(q.form.skill == a.skill for q in Session(p, Options("weak")).pending)
    quick = Session(p, Options("quick", size=20))
    assert len(quick.pending) == 20
    assert sum(q.form == a for q in quick.pending) >= 4
    p.record(a, "", False, 53)
    assert r.weak
    p.record(a, "", True, 54)
    assert not r.weak


def test_filters_test_and_unlimited():
    p = Progress()
    with pytest.raises(ValueError):
        Session(p, Options("weak"))
    s = Session(p, Options("verb", verb="ül", person=3, size=0))
    for _ in range(42):
        assert s.current.form.base == "ül" and s.current.form.person == 3
        s.answer(s.current.form.word)
    s = Session(p, Options("test"))
    for _ in range(10):
        assert s.current.typed
        s.answer("wrong")
    assert s.current is None and not s.right


def test_opt_in_only_for_reviewable_grammar(conn):
    syllabus.sync(conn, syllabus.load())
    f = stage_forms(1)[0]
    missed = Counter([f, f])
    assert not add_reviews(conn, missed)
    course.finish(conn, "verbs_and_being")
    course.set_known(conn, f.point, True)
    assert not add_reviews(conn, missed)
    course.set_known(conn, f.point, False)
    assert add_reviews(conn, missed) == 1
    assert not add_reviews(conn, missed)
    item = conn.execute("SELECT id FROM items WHERE kind='form'").fetchone()[0]
    drill = lessons.build_form(conn, item)
    assert f.word in drill.accepted and f.english in drill.instruction
    assert drill.instruction.endswith("I (én), Present")       # the time, not a stage's title


def test_a_review_card_says_the_time_and_opens_with_a_capital(conn):
    syllabus.sync(conn, syllabus.load())
    lessons_done(conn)
    read, command, must = (next(f for f in forms() if f.word == w)
                           for w in ("olvasol", "olvass", "tanulnom"))
    assert read.family == "You after s, sz or z"
    assert add_reviews(conn, Counter([read, command, must])) == 3
    drills = {d.accepted[0]: d for d in (
        lessons.build_form(conn, row[0])
        for row in conn.execute("SELECT id FROM items WHERE kind='form'"))}
    assert drills["olvasol"].instruction.endswith("You read a book. — you (one) (te), Present")
    assert drills["olvasol"].hu == "Egy könyvet olvasol."
    assert drills["olvass"].hu == "Olvass egy könyvet!"        # was: olvass egy könyvet!
    assert drills["olvass"].accepted == ["olvass", "olvassál"]
    assert drills["tanulnom"].hu == "Tanulnom kell."


@pytest.mark.parametrize("seed", range(40))
def test_a_form_isnt_asked_twice_running(seed):
    """A round on the seven I ... you forms opened kérlek, kérlek."""
    for options in (Options("learn", 11), Options("stage", 11, style="type"),
                    Options("verb", verb="megy", style="type", size=20)):
        s = Session(Progress(done=list(range(1, 11))), options, random.Random(seed))
        asked = [q.form for q in s.pending]
        assert all(a != b for a, b in zip(asked, asked[1:], strict=False)), options


def test_contrasts_mix_articles_and_other_clues_for_one_person():
    s = Session(Progress(), Options("stage", 10, person=4), random.Random(12))
    assert all(q.form.person == 4 and q.form.time == "Present" for q in s.pending)
    assert any(q.form not in stage_forms(9) and q.form.stage == 9 for q in s.pending)
    play(s)
    assert s.unaided == 10


def test_unlimited_weak_drill_finishes_when_no_weak_patterns_remain():
    p = Progress()
    p.record(stage_forms(1)[0], "vowel", True, 50)
    s = Session(p, Options("weak", style="type", size=0))
    for _ in range(20):
        s.answer(s.current.form.word)
    assert not p.weak()
    assert s.current is None
