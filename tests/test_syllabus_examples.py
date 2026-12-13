# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A grammar point's first exercises are made from its own checked examples, without AI:
a parkban / a liftben first. The polite-or-
informal point is made only of situations and opens with its first steps."""
import json
from datetime import UTC, datetime

from dateacher import db, lessons, selector, srs
from dateacher.grammar import factory, syllabus

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


POLITE = ["Jó napot!", "Szia!", "Sziasztok!", "Viszontlátásra!", "Hogy van?", "Hogy vagy?",
          "És te?", "És ön?"]


def _synced(conn, meet=True):
    points = syllabus.load()
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    if meet:
        _meet(conn, *POLITE)                # a situation is asked once both choices are met
    return {p.key: p for p in points}


def _item(conn, key):
    return conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE g.key=?", (key,)).fetchone()[0]


def test_examples_become_exercises_that_come_first(conn):
    _synced(conn)
    item = _item(conn, "vowel_harmony")
    conn.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                 "created_at) VALUES(?, 'cloze_suffix', '{}', 'ready', 'anthropic:x', 'x')",
                 (item,))
    first = selector.ready_exercise(conn, item)
    p = json.loads(conn.execute("SELECT payload FROM exercises WHERE id=?",
                                (first,)).fetchone()[0])
    assert p["prompt_hu"] == "A ___ vagyok. (park)" and p["accepted_answers"] == ["parkban"]
    assert "-ban or -ben" in p["task_en"]
    # The writer still writes: the examples aren't its exercises.
    assert factory.ready_count(conn, written=True) == 1
    again = conn.execute("SELECT count(*) FROM exercises").fetchone()[0]
    syllabus.sync_examples(conn, syllabus.load())                     # once each
    assert conn.execute("SELECT count(*) FROM exercises").fetchone()[0] == again


def test_a_situation_asks_which_fits(conn):
    _synced(conn)
    item = _item(conn, "polite_or_informal")
    lesson = lessons.build(conn, item)
    assert lesson.prompt == "You walk into a small shop. Greet the shopkeeper."
    assert lesson.instruction.endswith("Which would you say: Jó napot! or Szia!")
    assert lessons.grade_answer(lesson, "Jó napot!").result == "correct"
    assert lessons.grade_answer(lesson, "jó napot kívánok").result == "correct"
    assert lessons.grade_answer(lesson, "Szia!").result == "wrong"


def test_translations_give_the_words_needed_from_later_lessons(conn):
    _synced(conn)
    by_answer = {}
    for eid, item, raw in conn.execute(
            "SELECT id, item_id, payload FROM exercises WHERE type='translation'"):
        lesson = lessons.build(conn, item, exercise_id=eid)
        task = json.loads(raw)["task_en"]
        assert task and task in lesson.instruction and task in lesson.ai_task
        by_answer[lesson.answer_first] = lesson
    assert "az asztalon" in by_answer["A könyv az asztalon van."].instruction
    assert "fogom" in by_answer["Holnap fel fogom hívni."].instruction
    assert "foglaljon helyet" in by_answer["Kérem, foglaljon helyet!"].instruction
    polite = by_answer["Ön hol lakik?"]
    assert lessons.grade_answer(polite, "Hol lakik?").result == "correct"
    assert lessons.grade_answer(polite, "Hol laksz?").result == "wrong"


def _meet(conn, *phrases):
    for hu in phrases:
        key = hu.lower().strip("!?.")
        conn.execute("INSERT OR IGNORE INTO vocab(key, hu, en, created_at, updated_at) "
                     "VALUES(?, ?, 'x', 'x', 'x')", (key, hu))
        vid = conn.execute("SELECT id FROM vocab WHERE key=?", (key,)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction, fsrs_state) "
                     "VALUES('vocab', ?, 'hu_en', '{}')", (vid,))


def test_polite_or_informal_opens_with_its_first_situation_met(conn):
    _synced(conn, meet=False)
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    assert selector.next_item(conn, NOW, mix) is None           # nothing met yet
    _meet(conn, "Szia!")
    assert selector.next_item(conn, NOW, mix).kind == "vocab"   # one choice isn't a choice
    _meet(conn, "Jó napot!")                                    # first steps 1 and 2
    c = selector.next_item(conn, NOW, mix)
    assert c.item_id == _item(conn, "polite_or_informal") and c.new
    lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id)
    assert lesson.instruction.endswith("Which would you say: Jó napot! or Szia!")


def test_a_point_with_nothing_left_gets_an_example_back(conn):
    _synced(conn)
    item = _item(conn, "polite_or_informal")
    sched = srs.make_scheduler(fuzz=False)
    seen = []
    for _ in range(10):                          # eight situations, then round again
        eid = selector.ready_exercise(conn, item)
        assert eid is not None
        lesson = lessons.build(conn, item, exercise_id=eid)
        lesson.shown_at = db.now()
        lessons.record(conn, lesson, lesson.accepted[0], sched)
        seen.append(lesson.prompt)
    assert len(set(seen)) == 8 and seen[8] == seen[0]


def test_an_example_taken_out_takes_its_exercise_with_it(conn):
    points = _synced(conn)
    item = _item(conn, "polite_or_informal")
    p = points["polite_or_informal"]
    p.examples = p.examples[1:]
    syllabus.sync_examples(conn, list(points.values()))
    statuses = [r[0] for r in conn.execute(
        "SELECT status FROM exercises WHERE item_id=? ORDER BY id", (item,))]
    assert statuses[0] == "rejected" and statuses[1:] == ["ready"] * 7


def test_an_answer_the_grader_accepted_stays_after_a_sync(conn):
    _synced(conn)
    item = _item(conn, "polite_or_informal")
    lesson = lessons.build(conn, item)
    lessons.accept_variant(conn, lesson, "Jó napot kívánok mindenkinek!")
    syllabus.sync_examples(conn, syllabus.load())
    again = lessons.build(conn, item, exercise_id=lesson.exercise_id)
    assert "Jó napot kívánok mindenkinek!" in again.accepted


def test_an_answer_finished_with_hints_doesnt_open_the_next_point(conn):
    # The answer parkban revealed with Tab, then liftben
    # alone.
    _synced(conn)
    item = _item(conn, "vowel_harmony")
    sched = srs.make_scheduler(fuzz=False)

    def answer(hints):
        eid = selector.ready_exercise(conn, item)
        lesson = lessons.build(conn, item, exercise_id=eid)
        lesson.shown_at, lesson.hints = db.now(), hints
        lessons.record(conn, lesson, lesson.accepted[0], sched)

    answer(hints=0)                                   # the first comes with the rule
    answer(hints=6)                                   # Tab until it was all there
    answer(hints=3)
    assert "vowel_harmony" not in selector.recalled_points(conn)
    answer(hints=0)                                   # another example, alone
    assert "vowel_harmony" in selector.recalled_points(conn)


def test_fill_ins_grade_the_ending_as_written_even_when_the_word_changes(conn):
    _synced(conn)
    by_answer = {}
    for row in conn.execute("SELECT id, item_id FROM exercises WHERE type LIKE 'cloze_%'"):
        lesson = lessons.build(conn, row["item_id"], exercise_id=row["id"])
        by_answer[lesson.answer_first] = lesson

    for word, ending in {
        "házban": "ban", "almák": "k", "táskába": "ba", "táskából": "ból",
        "Angliából": "ból", "Annának": "nak", "kutyánk": "nk", "utazom": "om",
        "barátomnak": "nak",
    }.items():
        lesson = by_answer[word]
        assert "or all the letters you add to the word given" in lesson.instruction
        for typed in (ending, "-" + ending, word, lesson.hu):
            result = lessons.grade_answer(lesson, typed)
            assert result.result == "correct" and result.expected == word, (word, typed)

    # What's typed isn't always the ending the lesson names: olvassa's is -ja, and the
    # letters added are -sa. The instruction asks for the letters, and they're taken.
    for word, letters in {"olvassa": "sa", "Nézzük": "zük", "segítenénk": "enénk",
                          "üljetek": "jetek"}.items():
        lesson = by_answer[word]
        assert "all the letters you add" in lesson.instruction
        assert "its ending" not in lesson.instruction
        result = lessons.grade_answer(lesson, "-" + letters)
        assert result.result == "correct" and result.expected == word

    bag = by_answer["táskából"]
    trip = by_answer["utazom"]
    for answer in ("ok", "utazok", "Holnap Bécsbe utazok."):
        result = lessons.grade_answer(trip, answer)
        assert result.result == "correct" and trip.filled_prompt(result) == "Holnap Bécsbe utazok."
    assert lessons.grade_answer(trip, "Holnap Becsbe utazok.").result == "accent"
    assert lessons.grade_answer(bag, "-bol").result == "accent"
    assert lessons.grade_answer(bag, "táskabol").result == "accent"
    # The ending's other form is the wrong ending, though only an accent differs.
    assert lessons.grade_answer(bag, "ből").result == "wrong"
    assert lessons.grade_answer(bag, "ba").result == "wrong"
    assert "Táskába means 'into'" in lessons.ending_note(bag, "-ba")
    for word in ("nincs", "vagyok", "mentem"):
        irregular = by_answer[word]
        assert "whole word" in irregular.instruction
        assert "letters you add" not in irregular.instruction
        assert lessons.grade_answer(irregular, word).result == "correct"
        assert lessons.grade_answer(irregular, "-").result == "wrong"
