# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hear what someone says and choose the reply that fits, of two you've met:
Köszönöm. heard, Szívesen. the answer, the
other reply a different one of those you know each time. Understanding is kept apart
from spelling: its own review mode, no ending feedback, out of grammar accuracy."""
import random
import re

import pytest

from dateacher import db, lessons, selector, srs
from dateacher.grammar import generator, syllabus

PHRASES = ["Köszönöm.", "Szívesen.", "Hogy vagy?", "Jól vagyok, köszönöm.", "Hogy hívnak?",
           "Anna vagyok.", "Tessék!", "Viszontlátásra!", "Jó napot!"]


def _meet(conn, *phrases, audio="[]"):
    from dateacher import textnorm
    for hu in phrases:
        key = textnorm.normalize_answer(hu)
        conn.execute("INSERT OR IGNORE INTO vocab(key, hu, en, audio, created_at, updated_at) "
                     "VALUES(?, ?, 'x', ?, 'x', 'x')", (key, hu, audio))
        vid = conn.execute("SELECT id FROM vocab WHERE key=?", (key,)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction, fsrs_state) "
                     "VALUES('vocab', ?, 'hu_en', '{}')", (vid,))


def _point(conn):
    points = syllabus.load()
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    return conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE g.key='listen_and_answer'").fetchone()[0]


def _first(conn, item):
    """The Köszönöm. card: the first example."""
    return conn.execute("SELECT id FROM exercises WHERE item_id=? ORDER BY id LIMIT 1",
                        (item,)).fetchone()[0]


def _choices(lesson):
    return re.findall(r"^\d\) (.+)$", lesson.instruction, re.M)


def test_each_card_opens_once_its_own_phrases_are_met(conn):
    # Thanks needn't wait for the name exchange.
    import json
    item = _point(conn)
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    _meet(conn, "Köszönöm.", "Szívesen.")                # no reply to choose against yet
    assert all(c.item_id != item for c in [selector.next_item(conn, db.now(), mix)] if c)
    _meet(conn, "Igen.")                                  # first steps 5, 6, 7
    c = selector.next_item(conn, db.now(), mix)
    assert c.item_id == item
    payload = json.loads(conn.execute("SELECT payload FROM exercises WHERE id=?",
                                      (c.exercise_id,)).fetchone()[0])
    assert payload["prompt_hu"] == "Köszönöm."
    lesson = lessons.build(conn, item, exercise_id=c.exercise_id)
    assert "Igen." in _choices(lesson)                    # never an unfamiliar reply
    lesson.shown_at = db.now()
    lessons.record(conn, lesson, "Szívesen.", srs.make_scheduler(fuzz=False))
    # The name card waits for its own words: nothing else of the point is usable.
    assert selector.ready_exercise(conn, item) in (None, c.exercise_id)
    _meet(conn, "Hogy hívnak?", "Anna vagyok.")
    names = selector.ready_exercise(conn, item)
    assert json.loads(conn.execute("SELECT payload FROM exercises WHERE id=?",
                                   (names,)).fetchone()[0])["prompt_hu"] == "Hogy hívnak?"


def test_hear_it_and_choose_the_reply(conn):
    item = _point(conn)
    _meet(conn, *PHRASES)
    lesson = lessons.build(conn, item, exercise_id=_first(conn, item))
    assert lesson.mode == "reply" and lesson.hu == "Köszönöm."      # read, not heard
    assert lesson.prompt == "Köszönöm." and lesson.tag == "read and answer"
    assert lesson.instruction.startswith("New: What would you answer?")
    assert "Ctrl+Space" not in lesson.instruction + lesson.rule_rest
    choices = _choices(lesson)
    assert "Szívesen." in choices and len(choices) == 2
    other = next(c for c in choices if c != "Szívesen.")
    right = str(choices.index("Szívesen.") + 1)
    assert other == "Hogy hívnak?"               # of its wrong replies, the only one met
    assert lessons.grade_answer(lesson, right).result == "correct"
    assert lessons.grade_answer(lesson, "szivesen").result in ("correct", "accent")
    assert lessons.grade_answer(lesson, str(3 - int(right))).result == "wrong"
    assert lessons.grade_answer(lesson, other).result == "wrong"
    assert "Köszönöm. (Thank you.)" in lesson.explanation
    assert "The answer: Szívesen. = You're welcome." in lesson.explanation


def test_with_a_recording_it_is_heard_not_read(conn):
    item = _point(conn)
    _meet(conn, "Köszönöm.", audio='["koszonom.mp3"]')
    _meet(conn, *PHRASES)
    lesson = lessons.build(conn, item, exercise_id=_first(conn, item))
    assert lesson.prompt == "Listen" and lesson.audio == ["koszonom.mp3"]
    assert lesson.mode == "respond" and lesson.tag == "listen and answer"
    assert "Ctrl+Space" in lesson.instruction
    assert "What would you answer? Press Ctrl+Space" in lesson.instruction
    read = lessons.without_recording(conn, lesson)
    assert read.mode == "reply" and read.prompt == "Köszönöm."
    assert "Ctrl+Space" not in read.instruction and _choices(read) == _choices(lesson)
    assert "What would you answer?" in read.instruction


def test_the_other_reply_changes_among_those_met(conn):
    item = _point(conn)
    _meet(conn, *PHRASES, "Nem tudom.", "Igen.", "Bocsánat!")
    random.seed(4)
    others = set()
    for _ in range(30):
        lesson = lessons.build(conn, item, exercise_id=_first(conn, item))
        others |= set(_choices(lesson)) - {"Szívesen."}
    assert others == {"Nem tudom.", "Hogy hívnak?", "Igen.", "Bocsánat!"}


def test_understanding_is_kept_apart_from_spelling(conn):
    item = _point(conn)
    _meet(conn, *PHRASES)
    sched = srs.make_scheduler(fuzz=False)
    lesson = lessons.build(conn, item, exercise_id=_first(conn, item))
    lesson.shown_at, lesson.replays = db.now(), 2
    wrong = next(c for c in _choices(lesson) if c != "Szívesen.")
    lessons.record(conn, lesson, wrong, sched)
    row = conn.execute("SELECT mode, result, replays FROM reviews").fetchone()
    assert tuple(row) == ("reply", "wrong", 2)                # read: no recording
    for _ in range(selector.ACCURACY_MIN_REVIEWS):          # misses heard, not written
        lesson = lessons.build(conn, item, exercise_id=_first(conn, item))
        lesson.shown_at = db.now()
        lessons.record(conn, lesson, "nem", sched)
    assert selector.grammar_accuracy(conn) is None          # no grammar slip among them


def test_the_writer_is_not_told_it_is_grammar(conn):
    _point(conn)
    point = {p.key: p for p in syllabus.load()}["vowel_harmony"]
    done, todo = generator.learned_grammar(conn, point)
    assert "What would you answer?" not in done + todo


def _card(conn, item, heard):
    import json
    return next(eid for eid, payload in conn.execute(
        "SELECT id, payload FROM exercises WHERE item_id=?", (item,))
        if json.loads(payload)["prompt_hu"] == heard)


def test_the_ambiguous_reply_has_its_situation_before_answering(conn):
    item = _point(conn)
    _meet(conn, *PHRASES)
    lesson = lessons.build(conn, item, exercise_id=_card(conn, item, "Tessék!"))
    assert "hands you something" in lesson.instruction
    assert "Pardon?" in lesson.explanation


def test_your_own_name_counts_not_only_anna(conn):
    item = _point(conn)
    _meet(conn, *PHRASES, "Nem.")
    lesson = lessons.build(conn, item, exercise_id=_card(conn, item, "Hogy hívnak?"))
    for mine in ("Tom vagyok", "tom vagyok.", "A nevem Tom.", "Én Tom Smith vagyok.",
                 "Tom a nevem.", "Anna vagyok"):
        assert lessons.grade_answer(lesson, mine).result == "correct", mine
    assert lessons.grade_answer(lesson, "Tom vágyok").result == "accent"
    # Words the learner has met are no names: Jól vagyok answers another question.
    for not_mine in ("Jól vagyok", "Jol vagyok", "Nem vagyok.", "nem vagyok", "Tom",
                     "Tom vagyk", "Szívesen."):
        assert lessons.grade_answer(lesson, not_mine).result == "wrong", not_mine
    assert "your own name is right too" in lesson.explanation
    other = lessons.build(conn, item, exercise_id=_first(conn, item))     # Köszönöm.
    assert lessons.grade_answer(other, "Tom vagyok").result == "wrong"


def test_the_other_choice_is_wrong_and_other_replies_go_to_the_grader(conn):
    item = _point(conn)
    _meet(conn, *PHRASES)
    lesson = lessons.build(conn, item, exercise_id=_first(conn, item))
    choices = _choices(lesson)
    other = next(c for c in choices if c != "Szívesen.")
    assert lessons.picked_wrong(lesson, other)
    assert lessons.picked_wrong(lesson, "hogy hivnak")
    assert lessons.picked_wrong(lesson, str(choices.index(other) + 1))
    assert not lessons.picked_wrong(lesson, "Nincs mit.")
    assert "Köszönöm. (Thank you.)" in lesson.ai_task and lesson.translation



@pytest.mark.parametrize("heard, replies", [
    ("Köszönöm.", ["Szívesen.", "Nincs mit.", "Nagyon szívesen."]),   # steps 13, 92
    ("Hogy vagy?", ["Jól vagyok, köszönöm.", "Megvagyok.", "Köszönöm, jól.", "Jól vagyok."]),
    ("Tessék!", ["Köszönöm.", "Köszi.", "Köszönöm szépen."]),
    ("Viszontlátásra!", ["Viszontlátásra!", "Viszlát!"]),
    ("Jó napot!", ["Jó napot!", "Jó napot kívánok!"]),
])
def test_every_taught_reply_counts_offline(conn, heard, replies):
    item = _point(conn)
    _meet(conn, *PHRASES)
    lesson = lessons.build(conn, item, exercise_id=_card(conn, item, heard))
    for reply in replies:
        assert lessons.grade_answer(lesson, reply).result == "correct", (heard, reply)



def test_stats_count_each_skill_and_only_heard_replies_as_listening(conn):
    # One recorded prompt, one read.
    from dateacher import stats
    item = _point(conn)
    _meet(conn, "Köszönöm.", audio='["koszonom.mp3"]')
    _meet(conn, *PHRASES)
    sched = srs.make_scheduler(fuzz=False)
    heard = lessons.build(conn, item, exercise_id=_first(conn, item))
    read = lessons.build(conn, item, exercise_id=_card(conn, item, "Hogy vagy?"))
    assert (heard.mode, read.mode) == ("respond", "reply")
    for lesson, answer in ((heard, "Szívesen."), (read, "Nem tudom.")):
        lesson.shown_at = db.now()
        lessons.record(conn, lesson, answer, sched)
    week = stats.skills(conn, "0000")
    assert ("Understood what was said and answered", 1, 1) in week
    assert ("Read and answered", 0, 1) in week
    assert not [w for w in week if w[0] == "Typed what you heard"]
