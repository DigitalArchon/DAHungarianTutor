# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The grammar course (grammar/course.py, gui/grammar_window.py): lessons the learner
chooses, a handful of points each, taught in pages and then practised. The course
leads: its grammar starts in its lessons, the pop-ups practise what's been met, and a
lesson is done once every question has been answered right or its grammar marked Known."""
import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from PySide6.QtCore import Qt

from dateacher import config, db, lessons, selector, srs
from dateacher.grammar import course, factory, generator, syllabus

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)
PHRASE_POINTS = {"polite_or_informal", "listen_and_answer"}
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


@pytest.fixture
def synced(conn):
    points = syllabus.load()
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    return conn


def _answer(conn, item, eid, text=None, hints=0):
    lesson = lessons.build(conn, item, exercise_id=eid)
    lesson.shown_at, lesson.hints = db.now(), hints
    lessons.record(conn, lesson, lesson.accepted[0] if text is None else text,
                   srs.make_scheduler(fuzz=False))


def _unaided(conn, item, eid, text=None):
    """Answered as in the grammar lesson, after its pages: nothing shown beside the
    question (a later page, or the endings after a miss, would make it practice)."""
    lesson = lessons.build(conn, item, exercise_id=eid)
    lesson.shown_at, lesson.rule_rest, lesson.reminder = db.now(), "", ""
    lessons.record(conn, lesson, lesson.accepted[0] if text is None else text,
                   srs.make_scheduler(fuzz=False))


def _words(conn, n=60):
    for i in range(n):
        conn.execute("INSERT INTO vocab(key, hu, en, pos, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', 'noun', 1, 'x', 'x')", (f"szó{i}", f"szó{i}"))


def test_the_shipped_course_teaches_every_point_once_in_order():
    lessons_ = course.load()
    points = {p.key: p for p in syllabus.load()}
    taught = [p for lesson in lessons_ for p in lesson.points]
    assert sorted(taught) == sorted(set(points) - PHRASE_POINTS)       # each once
    seen: set[str] = set()
    for lesson in lessons_:
        assert 2 <= len(lesson.pages) <= 4 and lesson.title
        for point in lesson.points:
            assert set(points[point].prereqs) <= seen | set(lesson.points[:lesson.points.index(
                point)]), (lesson.key, point)                        # taught before
            seen.add(point)
        for page in lesson.pages:
            assert page.title and page.text and not EMOJI.search(page.text + page.title)
            assert len(page.text.split()) <= 160, (lesson.key, page.title)
    assert lessons_[0].number == 1 and "ending" in lessons_[0].pages[0].text.lower()


def test_every_lesson_has_questions_without_any_ai(synced):
    for lesson in course.load():
        assert course.practice(synced, lesson), lesson.key            # the syllabus's own


def test_each_lesson_can_be_finished_by_answering_its_last_question_in_review(synced):
    course_lessons = course.load()
    tomorrow = db.now() + timedelta(days=1)
    for lesson in course_lessons:
        questions = course.practice(synced, lesson)
        for pair in questions[:-1]:
            _unaided(synced, *pair)
        item, last = questions[-1]
        _answer(synced, item, last, hints=1)
        due = selector.lesson_due(synced, tomorrow, selector.Mix())
        assert (due.lesson, due.left, due.total) == (lesson, 1, len(questions))
        card = lessons.build_lesson_card(lesson.number, lesson.title, due.left, due.total)
        assert f"1 of {len(questions)} questions left" in card.en
        review = lessons.build(synced, item)
        assert review.exercise_id == last and not review.assisted
        lessons.record(synced, review, review.answer_first, srs.make_scheduler(fuzz=False))
        assert course.update_done(synced, course_lessons) == [lesson.key]
    assert course.next_lesson(synced, course_lessons) is None


def test_a_lesson_asks_its_own_questions_not_written_ones(synced):
    """A written question used to fill the place of one flagged, even in the lesson
    where the point is first met. A point starts with its own questions."""
    first = course.load()[0]
    own = course.practice(synced, first)
    item = own[0][0]
    synced.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                   "created_at) VALUES(?, 'cloze_suffix', '{}', 'ready', 'anthropic:x', 'x')",
                   (item,))
    lessons.flag(synced, None, exercise_id=own[-1][1])
    assert course.practice(synced, first) == own[:-1]
    for pair in own[:-1]:                                    # met now: still its own
        _answer(synced, *pair)
    assert course.practice(synced, first) == own[:-1]


def test_later_examples_wait_for_their_page_even_when_an_early_one_is_flagged(synced):
    first = course.load()[0]
    questions, stops = course.practice_plan(synced, first)
    assert len(questions) == 11 and stops == {1: 2}
    item, exercise = questions[0]
    lessons.flag(synced, None, exercise_id=exercise)
    synced.execute("INSERT INTO exercises(item_id, type, payload, status, created_at) "
                   "VALUES(?, 'translation', ?, 'ready', 'x')",
                   (item, json.dumps({"waits_for": ["alma"]})))
    left, stops = course.practice_plan(synced, first)
    assert stops == {1: 1} and left == questions[1:]
    assert lessons.build(synced, item, exercise_id=left[0][1]).answer_first == "liftben"


def test_the_courses_grammar_starts_in_its_lessons_not_by_itself(synced):
    """A point used to open by itself, its lesson's pages squeezed into the first card,
    for a learner who hadn't taken a grammar lesson. Now the lesson's turn comes."""
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    assert selector.lesson_due(synced, NOW, mix) is None             # no words met yet
    _words(synced)
    assert selector.next_item(synced, NOW, mix) is None               # nothing opens here
    due = selector.lesson_due(synced, NOW, mix)
    assert due.lesson == course.load()[0] and (due.left, due.total) == (0, 0)


def test_a_lesson_is_done_when_every_question_has_been_answered_right(synced):
    lessons_ = course.load()
    first, second = lessons_[:2]
    questions = course.practice(synced, first)
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0, new_grammar_per_day=9)
    _words(synced)
    for item, eid in questions[:-1]:
        _unaided(synced, item, eid)
    slow = questions[-1]
    _unaided(synced, *slow, text="tanárnőhoz")                        # the last one missed
    asked, right = course.progress(synced, first)
    assert asked == questions and len(right) == len(questions) - 1
    assert course.missed(synced, first) == [slow]
    _answer(synced, *slow, hints=1)                # right with a hint: practice, not proof
    assert course.missed(synced, first) == [slow]
    assert course.update_done(synced, lessons_) == [] and not course.done(synced)
    assert course.next_lesson(synced, lessons_) == first
    # Taken today: no card yet. From tomorrow it says what's left of the lesson.
    assert selector.lesson_due(synced, db.now(), mix) is None
    tomorrow = db.now() + timedelta(days=1)
    due = selector.lesson_due(synced, tomorrow, mix)
    assert due.lesson == first and (due.left, due.total) == (1, len(questions))
    # Hearing the sentence and typing it isn't answering the question.
    heard = lessons.build(synced, slow[0], exercise_id=slow[1])
    heard.shown_at, heard.mode = db.now(), "listen"
    lessons.record(synced, heard, heard.hu, srs.make_scheduler(fuzz=False))
    assert course.missed(synced, first) == [slow]
    # Answered right, as it would be in a lesson that pops up: that counts.
    _answer(synced, *slow)
    assert course.update_done(synced, lessons_) == [first.key]
    assert course.done(synced) == [first.key] and course.passed(synced, lessons_) == {first.key}
    assert course.next_lesson(synced, lessons_) == second
    assert course.update_done(synced, lessons_) == []                 # once
    assert selector.lesson_due(synced, tomorrow, mix).lesson == second


@pytest.mark.parametrize("extra", [False, True])
def test_review_targets_the_last_hinted_question_even_with_extra_exercises(synced, extra):
    first = course.load()[0]
    questions = course.practice(synced, first)
    item, last = questions[-1]
    for pair in questions[:-1]:
        _unaided(synced, *pair)
    if extra:
        synced.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                       "created_at) VALUES(?, 'translation', '{}', 'ready', 'external', 'x')",
                       (item,))
    _answer(synced, item, last, hints=1)
    assert course.missed(synced, first) == [(item, last)]
    assert selector.ready_exercise(synced, item) == last
    mix = selector.Mix(grammar_ratio=1.0, new_grammar_per_day=0)
    choice = selector.next_item(synced, db.now() + timedelta(days=1), mix)
    assert choice.exercise_id == last and choice.needs_recall
    _answer(synced, item, last)
    assert course.update_done(synced, [first]) == [first.key]
    assert selector.ready_exercise(synced, item) != last


def test_pending_review_respects_waiting_words_and_flags(synced):
    first = course.load()[0]
    questions = course.practice(synced, first)
    for pair in questions[:-1]:
        _unaided(synced, *pair)
    item, last = questions[-1]
    _answer(synced, item, last, hints=1)
    synced.execute("UPDATE exercises SET payload=json_set(payload,'$.waits_for', "
                   "json_array('ház')) WHERE id=?", (last,))
    assert selector.ready_exercise(synced, item) == questions[0][1]
    synced.execute("UPDATE exercises SET payload=json_remove(payload,'$.waits_for') WHERE id=?",
                   (last,))
    lessons.flag(synced, None, exercise_id=last)
    assert selector.ready_exercise(synced, item) == questions[0][1]


def test_a_struggling_learner_gets_a_reminder_but_no_new_lesson(synced):
    first = course.load()[0]
    _words(synced)
    mix = selector.Mix()
    for pair in course.practice(synced, first)[:5]:
        _answer(synced, *pair, text="nem tudom")
    assert selector.grammar_accuracy(synced) == 0
    today = db.now()
    tomorrow = today + timedelta(days=1)
    assert selector.lesson_due(synced, today, mix) is None
    due = selector.lesson_due(synced, tomorrow, mix)
    assert (due.lesson, due.left, due.total) == (first, 11, 11)
    course.finish(synced, first.key)
    assert selector.lesson_due(synced, tomorrow, mix) is None  # accuracy gate for new material
    # Marked Known, the point isn't asked again: its misses no longer hold the next back.
    course.set_known(synced, "vowel_harmony", True)
    assert selector.lesson_due(synced, tomorrow, mix).lesson != first


def test_a_partly_attempted_lesson_keeps_its_progress_before_the_next_point(synced):
    first, second = course.load()[:2]
    course.finish(synced, first.key)
    tomorrow = db.now() + timedelta(days=1)
    for count, pair in enumerate(course.practice(synced, second)[:2], 1):
        _answer(synced, *pair)
        # No words met and no "to be" question attempted yet.
        due = selector.lesson_due(synced, tomorrow, selector.Mix())
        assert (due.lesson, due.left, due.total) == (second, 23 - count, 23)


def test_known_credit_is_per_point_and_reversible(window, synced):
    w = window
    first, second, third = course.load()[:3]
    course.finish(synced, first.key)
    present = course.item_for(synced, "present_indefinite")
    questions = course.practice(synced, second)
    verbs = [pair for pair in questions if pair[0] == present]
    to_be = [pair for pair in questions if pair[0] != present]
    w.list.setCurrentRow(1)
    w.known_button.click()
    assert course.missed(synced, second) == to_be
    assert w.practise_button.text() == "Remaining questions"
    _unaided(synced, *to_be[0])
    due = selector.lesson_due(synced, db.now() + timedelta(days=1), selector.Mix())
    assert (due.left, due.total) == (len(to_be) - 1, len(questions))
    for pair in to_be[1:]:
        _unaided(synced, *pair)
    w.refresh()
    assert "(done)" in w.list.item(1).text() and "(next)" in w.list.item(2).text()
    assert course.next_lesson(synced, w.lessons) == third
    assert course.missed(synced, second) == [] and second.key not in course.done(synced)
    w.known_button.click()
    assert "(next)" in w.list.item(1).text()
    assert course.next_lesson(synced, w.lessons) == second
    assert course.missed(synced, second) == verbs
    w.practise_button.click()
    assert w.questions == verbs


def test_a_lesson_whose_grammar_is_all_known_counts_as_done(synced):
    lessons_ = course.load()
    second = lessons_[1]                       # the present tense, and to be
    course.set_known(synced, "present_indefinite", True)
    assert second.key not in course.passed(synced, lessons_)
    course.set_known(synced, "van_nincs", True)
    assert second.key in course.passed(synced, lessons_) and not course.done(synced)
    assert {"present_indefinite", "van_nincs"} <= course.open_points(synced, lessons_)
    course.set_known(synced, "van_nincs", False)                      # for as long as it is
    assert second.key not in course.passed(synced, lessons_)
    assert course.open_points(synced, lessons_) == set()


def test_once_started_new_points_come_only_from_lessons_done(synced):
    _words(synced)
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0, new_grammar_per_day=9)
    first, second = course.load()[:2]
    for item, eid in course.practice(synced, first):                 # lesson 1, answered
        _answer(synced, item, eid)
    course.finish(synced, first.key)
    assert course.started(synced) and course.next_lesson(synced, course.load()) == second
    # vowel_harmony is recalled and the words are there, but present_indefinite is
    # lesson 2's: the course leads.
    assert "vowel_harmony" in selector.recalled_points(synced)
    opened = {selector.next_item(synced, NOW, mix).item_id for _ in range(5)}
    assert course.item_for(synced, "present_indefinite") not in opened
    course.finish(synced, second.key)
    assert selector._new_grammar(synced, NOW, mix, -1) == course.item_for(
        synced, "present_indefinite")


def test_a_known_point_isnt_asked_but_can_be_practised(synced):
    first = course.load()[0]
    for item, eid in course.practice(synced, first):
        _answer(synced, item, eid)
    course.finish(synced, first.key)
    item = course.item_for(synced, "vowel_harmony")
    assert course.point_state(synced, "vowel_harmony") == "learning"
    course.set_known(synced, "vowel_harmony", True)
    assert course.point_state(synced, "vowel_harmony") == "known"
    synced.execute("UPDATE items SET due_at='2000-01-01T00:00:00+00:00' WHERE id=?", (item,))
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    assert all(c is None or c.item_id != item
               for c in [selector.next_item(synced, NOW, mix) for _ in range(5)])
    # The course can still practise it.
    assert course.practice(synced, first)


def test_is_known_follows_the_mark(synced):
    assert not course.is_known(synced, "vowel_harmony")
    course.set_known(synced, "vowel_harmony", True)
    assert course.is_known(synced, "vowel_harmony")
    assert course.point_state(synced, "vowel_harmony") == "known"
    assert not course.is_known(synced, "no_such_point")


def test_learned_by_answers_counts_unless_only_known_counts(synced):
    first = course.load()[0]
    course.finish(synced, first.key)
    item = course.item_for(synced, "vowel_harmony")
    synced.execute("UPDATE items SET fsrs_state=? WHERE id=?",
                   (json.dumps({"stability": 30.0}), item))
    assert course.point_state(synced, "vowel_harmony", "both", 7) == "learning"
    synced.execute("UPDATE items SET fsrs_state=NULL WHERE id=?", (item,))
    for pair in course.practice(synced, first)[:2]:
        _answer(synced, *pair)
    synced.execute("UPDATE items SET fsrs_state=? WHERE id=?",
                   (json.dumps({"stability": 30.0}), item))
    assert course.point_state(synced, "vowel_harmony", "both", 7) == "learned"
    assert course.point_state(synced, "vowel_harmony", "button", 7) == "learning"


def test_known_without_a_review_brings_the_next_lesson_and_undo_restores_the_gate(synced):
    _words(synced, 10)
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    first = course.item_for(synced, "vowel_harmony")
    second = course.item_for(synced, "present_indefinite")
    course.set_known(synced, "vowel_harmony", True)
    # Lesson 1's only point is Known: lesson 2's turn has come. Its grammar still
    # starts there, not in a lesson that pops up.
    assert selector.next_item(synced, NOW, mix) is None
    assert selector.lesson_due(synced, NOW, mix).lesson.number == 2
    assert factory.troubled_points(synced) == []         # and nothing is written ahead
    point = syllabus.point_for_item(synced, second)
    done, _ = generator.learned_grammar(synced, point)
    assert syllabus.point_for_item(synced, first).title in done
    course.set_known(synced, "vowel_harmony", False)
    assert selector.next_item(synced, NOW, mix) is None
    assert selector.lesson_due(synced, NOW, mix).lesson.number == 1
    assert course.item_for(synced, "vowel_harmony") == first


def test_known_point_and_its_drill_leave_the_due_queue_together(synced):
    item, exercise = course.practice(synced, course.load()[0])[0]
    for _ in range(2):
        _answer(synced, item, exercise, "házhoz")
    synced.execute("UPDATE items SET due_at='2000-01-01' WHERE kind IN ('form','grammar')")
    drill = synced.execute("SELECT id FROM items WHERE kind='form'").fetchone()[0]
    assert selector.counts(synced, NOW)["due"] == 2
    course.set_known(synced, "vowel_harmony", True)
    assert selector.counts(synced, NOW)["due"] == 0
    assert not selector.can_resume(synced, drill, "form")
    assert selector.next_item(synced, NOW, selector.Mix(grammar_ratio=1)) is None
    course.set_known(synced, "vowel_harmony", False)
    assert selector.next_item(synced, NOW, selector.Mix(grammar_ratio=1)).item_id == drill


def test_the_setting_is_checked():
    cfg = config.Config()
    cfg.learning.grammar_known = "sometimes"
    assert any("grammar_known" in p for p in cfg.validate())
    assert cfg.learning.grammar_known == "both"


# -- the window -------------------------------------------------------------------------

@pytest.fixture
def window(synced, qtbot):
    from dateacher.gui.grammar_window import GrammarWindow
    w = GrammarWindow(synced, lambda: config.Config(),
                      lambda: srs.make_scheduler(fuzz=False))
    qtbot.addWidget(w)
    w.refresh()
    w.show()
    return w


def test_a_lesson_read_and_practised_is_done(window, synced, qtbot):
    w = window
    assert w.list.currentRow() == 0 and "(next)" in w.list.item(0).text()
    assert w.how.isVisible()                               # how the course works, at first
    assert "Endings match" in w.points.item(0).text() and "not met yet" in w.points.item(0).text()
    w.start_button.click()
    assert w.stack.currentIndex() == 1 and "page 1 of" in w.where.text()
    w.on_button.click()
    assert w.stack.currentIndex() == 1 and w.page_index == 1
    w.on_button.click()
    assert w.stack.currentIndex() == 2 and "question 1 of" in w.progress.text()
    asked = len(w.questions)
    for n in range(asked):
        if n == 0:
            assert not w.rule_area.isVisible()             # already taught in the reading
            qtbot.keyClick(w.answer, Qt.Key.Key_Tab)      # a hint on the first
            assert w.current.hint_text and w.instruction.text().endswith(w.current.hint_text)
            assert w.current.hints == 1
        w.answer.setText(w.current.accepted[0])
        w._enter()
        assert w.result.property("grade") == "correct"
        w._enter()                                         # Next
        if n == 1:
            assert w.stack.currentIndex() == 1 and w.page_index == 2
            assert not course.done(synced)
            w.back_button.click()                         # rereading doesn't repeat a review
            while w.stack.currentIndex() == 1:
                w.on_button.click()
    # The one answered with a hint was practice: it comes back at the end, without.
    assert w.stack.currentIndex() == 2 and not course.done(synced)
    # Counted apart: "question 12 of 12" in a lesson of 11 read as a miscount.
    assert w.progress.text() == "Lesson 1 · trying again: question 1 of 1"
    assert w.current.exercise_id == w.questions[0][1] and not w.rule_area.isVisible()
    w.answer.setText(w.current.accepted[0])
    w._enter()
    w._enter()
    assert w.stack.currentIndex() == 3
    assert (f"You answered {asked} of {asked} right the first time. The one you had help "
            "with came back at the end.") in w.summary_text.text()
    assert "You asked for a hint on 1 question." in w.summary_text.text()
    assert "appeared automatically" not in w.summary_text.text()
    assert w.summary_title.text() == "Lesson 1 done" and "Lesson 2" in w.next_button.text()
    assert not w.missed_button.isVisible()
    assert "(done)" in w.list.item(0).text() and "(next)" in w.list.item(1).text()
    assert course.done(synced) == ["endings_and_vowels"]
    assert synced.execute("SELECT count(*) FROM reviews").fetchone()[0] == asked + 1
    assert synced.execute("SELECT fsrs_state IS NOT NULL FROM items WHERE id=?", (
        course.item_for(synced, "vowel_harmony"),)).fetchone()[0]
    w.next_button.click()
    assert w.list.currentRow() == 1 and not w.how.isVisible()
    assert "(done)" in w.list.item(0).text() and "(next)" in w.list.item(1).text()


def test_a_missed_question_comes_back_at_the_end_with_help_and_then_without(window, synced):
    """A miss used to end the round: "You answered 10 of 11 right", then Remaining
    questions asked it with the reminder (practice), and Remaining questions again
    without. It comes back in the same round, twice, so the lesson can be finished."""
    w = window
    w.practise_button.click()
    questions = list(w.questions)
    for index in range(len(questions)):
        assert not w.rule_area.isVisible() and not w.current.assisted
        w.answer.setText("parkba" if index == 0 else w.current.answer_first)
        w._enter()
        w._enter()
    assert course.missed(synced, w.lesson) == questions[:1]
    # Back at the end: first with the endings (help), then on its own.
    assert w.stack.currentIndex() == 2 and w.questions[-1] == questions[0]
    assert w.progress.text() == "Lesson 1 · trying again: question 1 of 1"
    assert w.rule_area.isVisible() and w.current.assisted
    w.answer.setText(w.current.answer_first)
    w._enter()
    w._enter()
    assert course.missed(synced, w.lesson) == questions[:1]          # practice: not yet
    assert w.stack.currentIndex() == 2 and len(w.questions) == len(questions) + 2
    assert w.progress.text() == "Lesson 1 · trying again: question 2 of 2"
    assert not w.rule_area.isVisible() and not w.current.assisted
    w.answer.setText(w.current.answer_first)
    w._enter()
    w._enter()
    assert w.stack.currentIndex() == 3 and w.summary_title.text() == "Lesson 1 done"
    assert "10 of 11 right the first time. The one you missed" in w.summary_text.text()
    assert "A reminder appeared automatically on 1 question." in w.summary_text.text()
    assert "asked for a hint" not in w.summary_text.text()
    assert not w.missed_button.isVisible() and course.done(synced) == [w.lesson.key]


def test_a_question_missed_every_time_is_left_for_another_round(window, synced):
    """It comes back twice at most: then the summary says what is left."""
    w = window
    w.practise_button.click()
    questions = list(w.questions)
    while w.stack.currentIndex() == 2:
        first = w.questions[w.question] == questions[0]
        w.answer.setText("parkba" if first else w.current.answer_first)
        w._enter()
        w._enter()
    assert len(w.questions) == len(questions) + 2
    assert w.summary_title.text() == "Lesson 1: not done yet"
    assert "10 of 11 right the first time." in w.summary_text.text()
    assert "You have 1 of 11 questions left." in w.summary_text.text()
    assert w.missed_button.text() == "Remaining questions" and w.missed_button.isVisible()


def test_a_lesson_with_a_question_missed_isnt_done_until_its_answered_right(window, synced):
    """Reading a lesson and answering its questions, right or wrong, used to finish it.
    It's done when every question has been answered right without help: the missed ones
    can be tried again at once, and nothing else is asked again."""
    w = window
    questions = course.practice(synced, w.lesson)
    asked, slow = len(questions), questions[3]
    for pair in questions:
        _unaided(synced, *pair, text="nem tudom" if pair == slow else None)
    w.refresh()                                              # back at the lessons
    assert not course.done(synced)
    assert "(next)" in w.list.item(0).text() and "(done)" not in w.list.item(0).text()
    assert f"You have 1 of {asked} questions left." in w.status.text()
    # Its questions are now the missed ones.
    assert w.practise_button.text() == "Remaining questions"
    w.practise_button.click()
    assert w.questions == [slow] and w.stack.currentIndex() == 2
    # After a miss the endings are shown again: answered right with them is practice,
    # and the question comes straight back without them.
    assert w.rule_area.isVisible() and w.current.assisted
    w.answer.setText(w.current.answer_first)
    w._enter()
    w._enter()
    assert w.stack.currentIndex() == 2 and not course.done(synced)
    assert w.questions == [slow, slow]
    assert w.progress.text() == "Lesson 1 · trying again: question 1 of 1"
    assert not w.rule_area.isVisible() and not w.current.assisted
    w.answer.setText(w.current.answer_first)
    w._enter()
    w._enter()
    assert "You answered 1 of 1 right the first time." in w.summary_text.text()
    assert "A reminder appeared automatically on 1 question." in w.summary_text.text()
    assert "asked for a hint" not in w.summary_text.text()
    assert w.summary_title.text() == "Lesson 1 done" and course.done(synced) == [w.lesson.key]
    assert not w.missed_button.isVisible() and "Lesson 2" in w.next_button.text()
    w.refresh()
    assert "(done)" in w.list.item(0).text() and "(next)" in w.list.item(1).text()
    w.list.setCurrentRow(0)
    assert w.practise_button.text() == "Just the questions"


def test_a_lesson_can_be_marked_known_whole(window, synced):
    w = window
    w.list.setCurrentRow(1)                                  # two points: verbs, to be
    assert w.all_known_button.text() == "Mark lesson Known"
    w.all_known_button.click()
    assert course.is_known(synced, "present_indefinite") and course.is_known(synced, "van_nincs")
    assert w.list.currentRow() == 1 and "(done)" in w.list.item(1).text()
    assert w.all_known_button.text() == "Undo lesson Known" and w.status.text().startswith("Done.")
    assert all("(Known)" in w.points.item(n).text() for n in range(w.points.count()))
    assert not course.done(synced)                           # Known, not answered
    w.all_known_button.click()
    assert not course.is_known(synced, "present_indefinite")
    assert "(done)" not in w.list.item(1).text()
    assert w.all_known_button.text() == "Mark lesson Known"
    # One point marked by itself doesn't finish a lesson of two.
    w.points.setCurrentRow(0)
    w.known_button.click()
    assert "(done)" not in w.list.item(1).text()
    assert w.all_known_button.text() == "Mark lesson Known"


def _items(conn, *keys):
    return [conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                         "WHERE i.kind='grammar' AND g.key=?", (k,)).fetchone()[0] for k in keys]


def test_a_lesson_marked_complete_starts_its_reviews_unlike_known(synced):
    """Mark complete: studied, so its points come up for review in the usual lessons
    (Known stops them). A learner who meant that pressed Known and got no grammar."""
    first, second = course.load()[:2]
    verbs, to_be = _items(synced, "present_indefinite", "van_nincs")
    course.set_known(synced, "van_nincs", True)
    now = db.now()
    assert course.mark_complete(synced, second, now) == [verbs]     # not the Known one
    state, due, introduced = synced.execute(
        "SELECT fsrs_state, due_at, introduced_at FROM items WHERE id=?", (verbs,)).fetchone()
    assert state and due == introduced == db.iso(now)
    assert synced.execute("SELECT fsrs_state FROM items WHERE id=?", (to_be,)).fetchone()[0] \
        is None
    assert second.key in course.passed(synced, course.load()) and course.marked(synced)
    assert course.next_lesson(synced, course.load()) == first   # lesson 1 still to do
    # Due now: among the usual lessons, as a review.
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0, words_per_point=0)
    c = selector.next_item(synced, now + timedelta(minutes=1), mix)
    assert (c.item_id, c.reason, c.new) == (verbs, "due", False) and c.exercise_id
    # Undone before anything was answered: not started, and not done.
    course.unmark_complete(synced, second)
    assert tuple(synced.execute("SELECT fsrs_state, due_at, introduced_at FROM items "
                                "WHERE id=?", (verbs,)).fetchone()) == (None, None, None)
    assert second.key not in course.passed(synced, course.load())
    assert not course.marked(synced) and not course.done(synced)
    # Answered since the mark: Undo keeps what was learnt.
    course.mark_complete(synced, second, now)
    _answer(synced, verbs, c.exercise_id)
    course.unmark_complete(synced, second)
    assert synced.execute("SELECT fsrs_state FROM items WHERE id=?", (verbs,)).fetchone()[0]


def test_mark_complete_in_the_window(window, synced):
    w = window
    w.list.setCurrentRow(1)
    assert w.complete_button.isVisible() and w.complete_button.text() == "Mark lesson complete"
    w.complete_button.click()
    assert w.list.currentRow() == 1 and "(done)" in w.list.item(1).text()
    assert w.complete_button.text() == "Undo lesson complete"
    assert w.status.text().startswith("Marked complete: its points come up for review")
    assert not course.is_known(synced, "present_indefinite")
    assert all("(learning)" in w.points.item(n).text() for n in range(w.points.count()))
    w.complete_button.click()
    assert "(done)" not in w.list.item(1).text()
    assert w.complete_button.text() == "Mark lesson complete"
    w.all_known_button.click()                  # done by Known marks: nothing to mark
    assert not w.complete_button.isVisible()


def test_undo_known_starts_the_skipped_point_of_a_completed_lesson(window, synced):
    window.list.setCurrentRow(1)
    window.known_button.click()
    window.complete_button.click()
    assert selector.due_now(synced, db.now()) == 1
    window.known_button.click()
    assert selector.due_now(synced, db.now()) == 2
    window.all_known_button.click()
    assert selector.due_now(synced, db.now()) == 0
    assert "Known" in window.status.text() and "come up for review" not in window.status.text()
    window.all_known_button.click()
    assert selector.due_now(synced, db.now()) == 2
    window.complete_button.click()
    assert all(course.point_state(synced, key) == "new" for key in window.lesson.points)


def test_just_the_questions_is_the_lesson_as_a_test_with_nothing_beside_them(window, synced):
    """Just the questions on a lesson not read showed its pages beside the first question
    of each point, and a later page beside the first question to need it. An answer with
    a page beside it is helped, so the lesson couldn't be finished in one go by someone
    who knew it all. Nothing is shown now: it's the way to show you know the grammar."""
    w = window
    w.list.setCurrentRow(1)
    assert "Skip the reading" in w.practise_button.toolTip()
    w.practise_button.click()
    assert w.instruction.text().startswith("New: Present tense: the plain verb forms.\n")
    asked = len(w.questions)
    while w.current:
        assert not w.rule_area.isVisible() and not w.current.assisted
        w.answer.setText(w.current.answer_first)
        w._enter()
        w._enter()
    assert w.summary_title.text() == "Lesson 2 done" and w.lesson.key in course.done(synced)
    assert f"You answered {asked} of {asked} right." in w.summary_text.text()


def test_an_open_question_keeps_the_dictionary_in_the_grammar_window(window):
    from dateacher.grammar import feedback
    w = window

    def held():
        return id(w) in feedback._server._holders

    assert not held()                                   # reading: nothing is asked
    w.practise_button.click()
    assert w.current is not None and held()
    w.hide()
    assert not held()                                   # closed: it can go
    w.show()
    assert held()                                       # back at the open question
    w.answer.setText(w.current.answer_first)
    w._enter()
    assert not held()                                   # answered and explained
    w._enter()
    assert w.current is not None and held()             # the next question


def test_another_lesson_lets_an_unanswered_questions_dictionary_go(window):
    """A question left unanswered, and another lesson picked in the list: the overview
    showed no question, and the old one kept the dictionary for good. Closing the window
    and opening it again took the hold back."""
    from dateacher.grammar import feedback
    w = window

    def held():
        return id(w) in feedback._server._holders

    w.practise_button.click()
    assert w.current is not None and w.pending is None and held()
    w.list.setCurrentRow(1)
    assert w.stack.currentIndex() == 0 and w.current is None and not held()
    w.hide()
    w.show()
    assert not held()                                   # no question came back with it
    # The same from a question to the lesson's pages.
    w.practise_button.click()
    assert held()
    w.stack.setCurrentIndex(1)
    assert not held()


def test_switching_lessons_keeps_a_checked_answer_even_if_busy(window, synced, monkeypatch):
    w = window
    w.practise_button.click()
    w.answer.setText(w.current.answer_first)
    w._enter()
    assert w.current.submitted_at is not None

    def busy(*args, **kwargs):
        raise sqlite3.OperationalError("busy")

    with monkeypatch.context() as patch:
        patch.setattr(lessons, "record", busy)
        w.list.setCurrentRow(1)
        assert w.pending and w.list.currentRow() == 0
        w._leave_practice()
        assert w.pending and "Not saved" in w.explain.text()
    w.list.setCurrentRow(1)
    assert w.pending is None and synced.execute("SELECT count(*) FROM reviews").fetchone()[0] == 1


def test_completion_can_be_saved_again_without_repeating_the_questions(window, synced, monkeypatch):
    w = window
    w.practise_button.click()

    def busy(*args):
        raise sqlite3.OperationalError("busy")

    with monkeypatch.context() as patch:
        patch.setattr(course, "update_done", busy)
        while w.current:
            w.answer.setText(w.current.answer_first)
            w._enter()
            w._enter()
        assert not course.done(synced) and w.retry_button.isVisible()
        assert "not saved" in w.summary_title.text() and not w.next_button.isVisible()
    w.retry_button.click()
    assert course.done(synced) == [w.lesson.key] and w.next_button.isVisible()
    assert synced.execute("SELECT count(*) FROM reviews").fetchone()[0] == len(w.questions)


def test_grammar_questions_have_the_hungarian_letters(window, qtbot):
    w = window
    w.start_button.click()
    while w.stack.currentIndex() == 1:
        w.on_button.click()
    assert w.stack.currentIndex() == 2 and not w.current.english_answer
    assert w.letters.isVisible() and len(w.letters.buttons) == 9
    assert w.current.started_at is None
    qtbot.keyClicks(w.answer, "h")
    started = w.current.started_at
    assert started is not None
    qtbot.mouseClick(w.letters.buttons[0], Qt.MouseButton.LeftButton)          # á
    qtbot.keyClick(w.answer, Qt.Key.Key_O, Qt.KeyboardModifier.AltModifier)    # ó
    assert w.answer.text() == "háó"
    assert w.current.started_at == started
    w.answer.setText(w.current.accepted[0])
    w._enter()                                         # answered: the letters type nothing
    qtbot.mouseClick(w.letters.buttons[0], Qt.MouseButton.LeftButton)
    assert w.answer.text() == w.current.accepted[0]


def test_every_page_names_points_its_lesson_teaches_and_not_the_last():
    for lesson in course.load():
        assert all(not p.practise or i < len(lesson.pages) - 1
                   for i, p in enumerate(lesson.pages)), lesson.key
        named = [k for p in lesson.pages for k in p.practise]
        assert set(named) <= set(lesson.points) and named, lesson.key
        assert named[0] == lesson.points[0], lesson.key


def test_questions_come_straight_after_the_pages_that_teach_their_point(window, synced):
    w = window
    for row, lesson in enumerate(w.lessons):
        w.list.setCurrentRow(row)
        w.start_button.click()
        assert w.stops, lesson.key
        asked_at: dict[int, set[int]] = {}
        while w.stack.currentIndex() != 3:
            if w.stack.currentIndex() == 1:
                stopping = w._stopping()
                assert (w.on_button.text() == "Try a few questions") == stopping
                page = w.page_index
                w.on_button.click()
                continue
            asked_at.setdefault(page if stopping else -1, set()).add(w.current.item_id)
            w.answer.setText(w.current.accepted[0])
            w._enter()
            w._enter()                                     # Next
        for page, items in asked_at.items():
            if page >= 0:
                wanted = {course.item_for(synced, k) for k in lesson.pages[page].practise}
                assert items <= wanted, (lesson.key, page)
        assert -1 in asked_at or len(w.questions) == sum(
            len(v) for v in asked_at.values()), lesson.key


def test_a_wrong_translation_can_be_counted_right(window, synced):
    w = window
    w.list.setCurrentRow(1)                                    # verbs: translations too
    w.practise_button.click()
    while not w.current.translation:
        w.answer.setText(w.current.accepted[0])
        w._enter()
        w._enter()
    w.answer.setText("Valami egészen más.")
    w._enter()
    assert w.result.property("grade") == "wrong" and w.right_button.isVisible()
    assert w.current.accepted[0] in w.result.text()            # the right one, said once
    w.right_button.click()
    w._enter()
    assert synced.execute("SELECT result, grader_model FROM reviews ORDER BY id DESC "
                          "LIMIT 1").fetchone()[:] == ("correct", "self")


def test_known_can_be_marked_and_undone_in_the_window(window, synced):
    w = window
    w.known_button.click()
    assert course.point_state(synced, "vowel_harmony") == "known"
    assert "(Known)" in w.points.item(0).text() and w.known_button.text() == "Undo point Known"
    w.known_button.click()
    assert course.point_state(synced, "vowel_harmony") == "new"


def test_page_text_is_escaped_and_lists_are_lists():
    from dateacher.gui.grammar_window import page_html
    page = course.Page("t", "One <b>line</b>.\n\n- a\n- b",
                       (course.Example("a <házban>", "in", "note"),))
    out = page_html(page)
    assert "&lt;b&gt;" in out and "<ul><li>a</li><li>b</li></ul>" in out
    assert "a &lt;házban&gt;" in out


def test_both_past_tense_lessons_explain_the_prefixed_form():
    lesson = next(entry for entry in course.load() if entry.key == "past_and_prefixes")
    rule = next(p.rule for p in syllabus.load() if p.key == "past_tense")
    for text in (" ".join(page.text for page in lesson.pages), rule):
        assert all(form in text for form in ("futottam", "elfutottam", "szerettem"))


def test_wrapped_lists_keep_each_example_together_between_paragraphs():
    from dateacher.gui.grammar_window import page_html

    page = course.Page("t", "Examples\n- first\n  <more>\n- second\nAfterwards", ())
    assert page_html(page) == ("<p>Examples</p><ul><li>first &lt;more&gt;</li>"
                               "<li>second</li></ul><p>Afterwards</p>")
    for lesson in course.load():
        for page in lesson.pages:
            count = sum(line.startswith("- ") for line in page.text.splitlines())
            assert page_html(page).count("<li>") == count, page.title


def test_first_lessons_show_the_article_and_all_three_forms_for_going_to():
    first = course.load()[0]
    opening = first.pages[0]
    for example in opening.examples[:2]:
        assert example.hu in opening.text and example.en in opening.text
    forms = " ".join(page.text for page in first.pages)
    assert all(word in forms for word in ("házhoz", "kerthez", "sörhöz"))
    plural = next(lesson for lesson in course.load() if "plural_k" in lesson.points)
    assert "két almát" in plural.pages[0].text


def test_every_course_question_teaches_and_explains_offline(synced):
    cards = [lessons.build(synced, item, exercise_id=eid)
             for lesson in course.load() for item, eid in course.practice(synced, lesson)]
    for card in cards:
        assert card.explanation and card.hint_text, card.hu
        assert card.hint() == card.hint_text
    bare = next(c for c in cards if c.answer_first == "vár")
    assert bare.hint() == "Use vár as it is."
    neighbour = next(c for c in cards if c.answer_first == "szomszédhoz")
    assert [neighbour.hint() for _ in range(3)] == ["-h…", "-ho…", "-hoz"]
    garden = next(c for c in cards if c.answer_first == "kertben")
    assert "-ben" in garden.explanation and "has e" in garden.explanation
    for _ in range(2):
        _answer(synced, garden.item_id, garden.exercise_id, "kertban")
    drill = lessons.build(synced, synced.execute(
        "SELECT id FROM items WHERE kind='form'").fetchone()[0])
    assert drill.explanation == garden.explanation
    assert drill.hint() == garden.hint_text and drill.hint() == "-b…"


def test_opening_questions_apply_the_examples_to_new_words(synced):
    for lesson in course.load():
        for key in lesson.points:
            item = course.item_for(synced, key)
            pages = "\n".join(course.page_plain(p) for p in course.teaching(key)).casefold()
            for n in range(2):
                eid = selector.ready_exercise(synced, item)
                card = lessons.build(synced, item, exercise_id=eid)
                assert card.new_point == (n == 0)
                assert card.answer_first.casefold() not in pages, (key, card.hu)
                assert card.answer_first.casefold() not in card.instruction.casefold()
                _answer(synced, item, eid)
            assert key in selector.recalled_points(synced)


@pytest.mark.parametrize("row,answer,title", [
    (0, "buszhoz", "Mixed words, and endings with three forms"),
    (10, "Kérem, üljön le!", "Your, and polite requests"),
])
def test_just_the_questions_shows_no_later_page_and_a_miss_points_to_the_lesson(
        window, synced, row, answer, title):
    w = window
    w.list.setCurrentRow(row)
    w.practise_button.click()
    while w.current.answer_first != answer:
        w.answer.setText(w.current.answer_first)
        w._enter()
        w._enter()
    # The first question to need the later page: the page isn't put beside it.
    assert not w.rule_area.isVisible() and not w.current.assisted
    w.answer.setText("nem tudom")                            # and this learner needed it
    w._enter()
    w._enter()
    missed = w.questions[w.question - 1]
    while w.current:
        again = w.questions[w.question] == missed            # and still does, each time
        w.answer.setText("nem tudom" if again else w.current.answer_first)
        w._enter()
        w._enter()
    assert "not done yet" in w.summary_title.text() and not course.done(synced)
    assert "start the lesson. Its pages explain each point" in w.summary_text.text()
    # The guided route teaches it: the page is read before its questions.
    assert any(page.title == title for page in w.lesson.pages)


def test_beginner_progression_and_person_coverage(synced):
    first, second = course.load()[:2]
    cards = [lessons.build(synced, i, exercise_id=e) for i, e in course.practice(synced, first)]
    assert all(len(c.hu.split()) <= 4 for c in cards)
    assert [c.answer_first for c in cards[:5]] == [
        "parkban", "liftben", "buszhoz", "kerítéshez", "hölgyhöz"]
    verbs = {lessons.build(synced, i, exercise_id=e).answer_first
             for i, e in course.practice(synced, second)}
    assert {"várok", "kérsz", "vár", "várunk", "vártok", "várnak",
            "ültök", "számolnak", "kérnek"} <= verbs
    # The I form with each of its endings, not -ok alone; an -ik verb's too.
    assert {"tanulok", "beszélek", "ülök", "lakom"} <= verbs


def test_the_pages_show_every_ending_their_questions_ask_for():
    """Segítenénk and kérnének were asked with -nénk and -nének nowhere on the lesson's
    pages: only in the endings shown after a miss. The pages list all six persons."""
    def pages(key):
        return "\n".join(course.page_plain(p) for p in course.teaching(key))

    would = pages("conditional")
    for form in ("várnék", "várnál", "várna", "várnánk", "várnátok", "várnának",
                 "beszélnénk", "beszélnétek", "beszélnének"):
        assert form in would, form
    past = pages("past_tense")
    for form in ("kértek", "kértetek", "tanultak", "tanultatok"):
        assert form in past, form
    hints = {e["blank"]: e["hint"] for p in syllabus.load() for e in p.examples
             if e.get("blank")}
    assert "-nának or -nének" in hints["kérnének"] and "-nánk or -nénk" in hints["segítenénk"]
    assert "-ak or -ek" in hints["vártak"] and "-atok or -etek" in hints["voltatok"]


def test_no_sentence_is_asked_in_two_lessons():
    """A házban vagyok was a question in lesson 1 and again in lesson 4."""
    taught = {p for lesson in course.load() for p in lesson.points}
    seen: dict[str, str] = {}
    for point in syllabus.load():
        if point.key not in taught:
            continue
        for example in point.examples:
            assert example["hu"] not in seen, (example["hu"], seen[example["hu"]], point.key)
            seen[example["hu"]] = point.key


def test_exercises_use_no_word_the_lessons_havent_explained():
    """'Stem' in two hints, and 'prefix' on the past's page, a page before the lesson
    says what grammar books call the little words in front."""
    for point in syllabus.load():
        for example in point.examples:
            for part in ("task", "hint", "why"):
                assert "stem" not in example.get(part, "").casefold(), example["hu"]
    for lesson in course.load():
        named = False
        for page in lesson.pages:
            text = page.text.casefold()
            assert "stem" not in text, page.title
            assert "prefix" not in text or named or "call these verb prefixes" in text, \
                page.title
            named = named or "call these verb prefixes" in text


def test_points_open_by_themselves_in_the_order_the_course_teaches_them():
    """Without the course, 'whose', 'next to' and 'bigger' opened after 'would': their
    order numbers had been added at the end. The course has them in lessons 8, 9, 14."""
    taught = [p for lesson in course.load() for p in lesson.points]
    assert [p.key for p in syllabus.load() if p.key in taught] == taught
    orders = [p.order for p in syllabus.load() if p.key in taught]
    assert orders == sorted(set(orders))                    # no two share a place


def test_the_forms_with_the_are_asked_for_every_person(synced):
    """Lesson 7 teaches six 'the' endings and what s and z do to their j. Its questions
    asked for I and you only."""
    lesson = next(entry for entry in course.load() if "definite_indefinite" in entry.points)
    item = course.item_for(synced, "definite_indefinite")
    asked = {lessons.build(synced, i, exercise_id=e).answer_first
             for i, e in course.practice(synced, lesson) if i == item}
    assert {"Olvasom", "Ismered", "várja", "kéri", "olvassa", "Nézzük", "ismeritek",
            "látják"} <= asked


def test_the_endings_a_lesson_teaches_are_each_asked_once(synced):
    asked = {lessons.build(synced, i, exercise_id=e).answer_first
             for lesson in course.load() for i, e in course.practice(synced, lesson)}
    assert {"vonatot",                       # -ot, the usual object ending after a consonant
            "sörök",                         # -ök
            "kutyájuk",                      # their
            "üljetek",                       # a command to several people
            "vártak", "voltatok",            # the past for they and for you, several
            "jönne", "segítenénk", "kérnének",   # would, beyond I and you
            } <= asked


def test_upgraded_exercises_keep_reviews_and_use_new_order(conn):
    points = syllabus.load()
    old = next(p for p in points if p.key == "vowel_harmony")
    old.examples = [e for e in old.examples if e["blank"] in ("házban", "kertben")]
    old.examples.append(dict(old.examples[0], hu="Most a házban vagyok."))
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    item = course.item_for(conn, old.key)
    retired = conn.execute("SELECT max(id) FROM exercises WHERE item_id=?", (item,)).fetchone()[0]
    _answer(conn, item, retired)
    points = syllabus.load()
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    assert lessons.build(conn, item).answer_first == "parkban"
    for pair in course.practice(conn, course.load()[0]):
        _answer(conn, *pair)
    assert selector.ready_exercise(conn, item) != retired
    assert conn.execute("SELECT 1 FROM reviews WHERE exercise_id=?", (retired,)).fetchone()


def test_popups_introduce_three_forms_before_dictation_even_after_a_flag(synced):
    first = course.load()[0]
    questions = course.practice(synced, first)
    for pair in questions[:2]:
        _answer(synced, *pair)
    item, eid = questions[2]
    lessons.flag(synced, None, exercise_id=eid)
    next_id = selector.ready_exercise(synced, item)
    synced.execute("UPDATE exercises SET audio_hash='clip' WHERE id=?", (next_id,))
    card = lessons.build(synced, item, exercise_id=next_id, listen=True)
    assert card.answer_first == "kerítéshez" and card.mode == "grammar"
    assert "Mixed words" in card.rule_rest and "-höz" in card.rule_rest
    assert card.assisted
    _answer(synced, item, next_id)
    assert not lessons.build(synced, item).rule_rest


def _phrases(conn, n, start=0):
    """Greetings and set phrases met: no nouns or verbs among them."""
    for i in range(start, start + n):
        conn.execute("INSERT INTO vocab(key, hu, en, kind, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', 'phrase', 1, 'x', 'x')", (f"jó nap{i}", f"Jó nap{i}!"))


def test_the_first_lessons_card_comes_after_ten_cards_of_any_kind(synced):
    """It waited for ten nouns, verbs and adjectives, and the tenth of those is the 136th
    card in the order: someone following the pop-ups wasn't sent to a grammar lesson in
    their first six weeks. The lesson's pages give every word with its English."""
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0, new_grammar_per_day=9)
    first, second = course.load()[:2]
    _phrases(synced, 9)
    assert selector.words_met(synced) == 0 and selector.cards_met(synced) == 9
    assert selector.lesson_due(synced, NOW, mix) is None
    _phrases(synced, 1, start=9)
    assert selector.lesson_due(synced, NOW, mix).lesson == first
    # The next lesson's: ten more for each point begun (the first lesson has one).
    for pair in course.practice(synced, first):
        _unaided(synced, *pair)
    course.update_done(synced, course.load())
    assert course.next_lesson(synced, course.load()) == second
    assert selector.lesson_due(synced, NOW, mix) is None
    _phrases(synced, 10, start=10)
    assert selector.lesson_due(synced, NOW, mix).lesson == second


def test_the_syllabus_own_questions_never_wait_for_a_word(synced):
    """Every question of a lesson taken waited for its own word (parkban waited for
    park), so its grammar never came up in the usual lessons: 17 points studied in a
    month, not one of their 118 questions to ask."""
    first = course.load()[0]
    questions = course.practice(synced, first)
    item, asked = questions[0]
    _unaided(synced, item, asked)                                  # used, and marked before
    for _, eid in questions[:3]:
        synced.execute("UPDATE exercises SET payload=json_set(payload, '$.waits_for', "
                       "json_array('park')) WHERE id=?", (eid,))
    written = add_written(synced, item)
    f = factory.Factory(lambda: factory.Settings("", 1))
    f._recheck(synced, 7)
    waiting = [r[0] for r in synced.execute(
        "SELECT id FROM exercises WHERE json_type(payload, '$.waits_for') IS NOT NULL")]
    assert set(waiting) <= {written}                    # only a written one may still wait
    assert selector.ready_exercise(synced, item) == questions[1][1]
    f._recheck(synced, 7)                               # and none is marked again
    assert not synced.execute(
        "SELECT 1 FROM exercises WHERE generator_model='syllabus' AND "
        "json_type(payload, '$.waits_for') IS NOT NULL").fetchone()


def add_written(conn, item):
    """An exercise the AI wrote, on a word the learner hasn't met."""
    payload = {"type": "cloze_suffix", "grammar_id": "vowel_harmony", "base_form": "kórház",
               "prompt_hu": "Az orvos a ___ dolgozik. (kórház)", "task_en": "Put it in.",
               "prompt_en": "The doctor works in the hospital.", "new_words": [],
               "full_sentence_hu": "Az orvos a kórházban dolgozik.",
               "content_words": ["orvos", "kórház", "dolgozik"],
               "accepted_answers": ["kórházban"]}
    return conn.execute(
        "INSERT INTO exercises(item_id, type, payload, status, generator_model, created_at) "
        "VALUES(?, 'cloze_suffix', ?, 'ready', 'anthropic:x', 'x')",
        (item, json.dumps(payload))).lastrowid


def _due_word(conn):
    vocab = conn.execute("INSERT INTO vocab(key, hu, en, pos, created_at, updated_at) "
                         "VALUES('kutya', 'kutya', 'dog', 'noun', 'x', 'x')").lastrowid
    return conn.execute(
        "INSERT INTO items(kind, ref_id, direction, fsrs_state, due_at, introduced_at) "
        "VALUES('vocab', ?, 'hu_en', ?, ?, ?)",
        (vocab, srs.introduce(NOW).to_json(), db.iso(NOW), db.iso(NOW))).lastrowid


def test_a_point_going_well_is_not_practised_ahead_of_its_time(synced):
    """Grammar's draw practised any point begun ahead of its time, before words due and
    new ones: a beginner got the same 14 two-choice greeting questions about six times
    a day, each answered right, and five new words in ten days. Now only a point with
    something to practise: a question not asked yet, or a recent miss."""
    first = course.load()[0]
    questions = course.practice(synced, first)
    item = questions[0][0]
    for pair in questions:
        _unaided(synced, *pair)
    synced.execute("UPDATE items SET due_at='2099-01-01' WHERE id=?", (item,))
    word = _due_word(synced)
    grammar_first = selector.Mix(new_words_per_day=0, grammar_ratio=1.0)
    later = db.now() + timedelta(days=30)       # another day than the answers above
    assert selector.next_item(synced, later, grammar_first).item_id == word
    # A miss: practice is wanted again, until three in a row are right.
    _unaided(synced, *questions[0], text="parkben")
    synced.execute("UPDATE items SET due_at='2099-01-01' WHERE id=?", (item,))
    later += timedelta(days=1)
    choice = selector.next_item(synced, later, grammar_first)
    assert (choice.item_id, choice.reason) == (item, "early")
    for pair in questions[:3]:
        _unaided(synced, *pair)
    synced.execute("UPDATE items SET due_at='2099-01-01' WHERE id=?", (item,))
    later += timedelta(days=1)
    assert selector.next_item(synced, later, grammar_first).item_id == word
    # A question written since, never asked: that is something to practise too.
    written = add_written(synced, item)
    choice = selector.next_item(synced, later, grammar_first)
    assert (choice.item_id, choice.reason) == (item, "early")
    # And with nothing else left, a lesson is never empty.
    synced.execute("DELETE FROM exercises WHERE id=?", (written,))
    synced.execute("DELETE FROM items WHERE id=?", (word,))
    assert selector.next_item(synced, later, grammar_first).item_id == item


def test_after_reading_a_lesson_the_summary_doesnt_say_to_start_it(window, synced):
    """A question still left after the pages were read got "If any of this is new to
    you, start the lesson": the advice for someone who skipped the reading."""
    w = window
    w.start_button.click()
    first = w.questions[0]
    while w.stack.currentIndex() != 3:
        if w.stack.currentIndex() == 1:
            w.on_button.click()
            continue
        missed = w.questions[w.question] == first
        w.answer.setText("nem tudom" if missed else w.current.answer_first)
        w._enter()
        w._enter()
    assert w.summary_title.text() == "Lesson 1: not done yet"
    text = w.summary_text.text()
    assert "You have 1 of 11 questions left." in text and "Remaining questions" in text
    assert "start the lesson. Its pages" not in text and "If any of this is new" not in text
    assert "To read a page again" in text


def test_opened_again_it_moves_on_from_a_lesson_that_is_done(window, synced):
    w = window
    first = course.load()[0]
    w.reopened()
    assert w.list.currentRow() == 0                       # not done: it stays
    for pair in course.practice(synced, first):
        _unaided(synced, *pair)
    w.refresh()
    assert w.list.currentRow() == 0 and "Done." in w.status.text()
    w.reopened()
    assert w.list.currentRow() == 1 and w.status.text() == "This is your next lesson."
    # In the middle of a lesson it stays where it is.
    w.list.setCurrentRow(0)
    w.start_button.click()
    w.reopened()
    assert w.list.currentRow() == 0 and w.stack.currentIndex() == 1


def _grammar_answers(conn, item, n, when, result="correct"):
    for _ in range(n):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result, mode) "
                     "VALUES(?, ?, ?, ?, 'grammar')", (item, db.iso(when), db.iso(when), result))


def test_the_next_lessons_card_comes_when_grammar_has_gone_right_for_a_week(synced):
    """Paced by the words met alone, the next lesson waited 17 days for a learner whose
    new words had slowed, every grammar answer right meanwhile."""
    mix = selector.Mix(new_words_per_day=0, grammar_ratio=1.0, new_grammar_per_day=9)
    first, second = course.load()[:2]
    _phrases(synced, 10)                                   # enough for the first, not more
    item = course.item_for(synced, "vowel_harmony")
    for pair in course.practice(synced, first):
        _unaided(synced, *pair)
    course.update_done(synced, course.load())
    began = db.now()
    synced.execute("UPDATE items SET introduced_at=? WHERE id=?", (db.iso(began), item))
    assert selector.lesson_due(synced, began, mix) is None            # 10 cards, 20 needed
    # A week on, with nothing answered since: no sign of how it's going.
    synced.execute("DELETE FROM reviews WHERE id NOT IN (SELECT min(id) FROM reviews "
                   "UNION SELECT max(id) FROM reviews)")
    week = began + timedelta(days=8)
    assert not selector.grammar_steady(synced, week, mix)
    assert selector.lesson_due(synced, week, mix) is None
    # Five answers in the week, four right: steady at the gate (80%).
    _grammar_answers(synced, item, 4, week - timedelta(days=2))
    _grammar_answers(synced, item, 1, week - timedelta(days=1), "wrong")
    assert selector.grammar_steady(synced, week, mix)
    assert selector.lesson_due(synced, week, mix).lesson == second
    # Not while it's going badly, nor within a week of a point begun.
    _grammar_answers(synced, item, 1, week - timedelta(days=1), "wrong")
    assert not selector.grammar_steady(synced, week, mix)
    synced.execute("DELETE FROM reviews WHERE id=(SELECT max(id) FROM reviews)")
    synced.execute("UPDATE items SET introduced_at=? WHERE id=?",
                   (db.iso(week - timedelta(days=3)), item))
    assert not selector.grammar_steady(synced, week, mix)
    assert selector.lesson_due(synced, week, mix) is None


@pytest.mark.parametrize("inactive", ["known", "suspended"])
def test_weekly_progress_only_counts_points_still_in_review(synced, inactive):
    first, second = course.load()[:2]
    mix = selector.Mix()
    item, = course.mark_complete(synced, first, NOW - timedelta(days=8))
    _grammar_answers(synced, item, 5, NOW - timedelta(days=2))
    other = course.item_for(synced, "van_nincs")
    synced.execute("UPDATE items SET introduced_at=? WHERE id=?", (db.iso(NOW), other))
    _grammar_answers(synced, other, 2, NOW, "wrong")
    assert selector.lesson_due(synced, NOW, mix) is None
    if inactive == "known":
        course.set_known(synced, "van_nincs", True)
    else:
        synced.execute("UPDATE items SET suspended=1 WHERE id=?", (other,))
    # Enough good answers on the active point, even without the usual word count.
    assert selector.grammar_steady(synced, NOW, mix)
    assert selector.lesson_due(synced, NOW, mix).lesson == second


def test_any_page_of_any_lesson_can_be_read_without_its_questions(window, synced):
    """A lesson's pages were reached only through its questions (Start the lesson stops
    for them), even one marked Known: nothing to look a rule up in."""
    w = window
    reviews = synced.execute("SELECT count(*) FROM reviews").fetchone()[0]
    assert [w.pages.item(i).text() for i in range(w.pages.count())] == [
        f"{n}. {page.title}" for n, page in enumerate(w.lesson.pages, 1)]
    assert "without questions, choose Read it" in w.how.text()
    w.all_known_button.click()                         # known already: still readable
    assert w.pages.count() == len(w.lesson.pages)
    w.pages.itemClicked.emit(w.pages.item(1))          # its second page, straight away
    assert w.stack.currentIndex() == 1 and w.page_index == 1 and w.reading_only
    assert w.where.text() == "Lesson 1 · page 2 of 4 · reading only, no questions"
    assert w.page_title.text() == w.lesson.pages[1].title
    assert w.on_button.text() == "Next page"           # page 2 stops for questions otherwise
    w.on_button.click()
    assert w.stack.currentIndex() == 1 and w.page_index == 2
    w.back_button.click()
    assert w.page_index == 1
    w.on_button.click()
    w.on_button.click()
    assert w.page_index == 3 and w.on_button.text() == "Next lesson"
    from PySide6.QtWidgets import QPushButton
    next(b for b in w.stack.widget(1).findChildren(QPushButton) if b.text() == "Lessons").click()
    assert w.stack.currentIndex() == 0 and w.title.text().startswith("Lesson 1:")
    # A lesson not begun, further on: its pages are there to read too.
    w.list.setCurrentRow(9)
    assert "comes first, but you can start here" in w.status.text()
    w.pages.itemActivated.emit(w.pages.item(0))
    assert w.where.text().startswith("Lesson 10 · page 1 of") and w.reading_only
    w.on_button.click()
    assert w.stack.currentIndex() == 1 and w.page_index == 1
    assert synced.execute("SELECT count(*) FROM reviews").fetchone()[0] == reviews  # none counted
    # Starting the lesson afterwards is the guided way, with its questions.
    w._show_overview()
    w.list.setCurrentRow(1)
    w.start_button.click()
    assert not w.reading_only and "reading only" not in w.where.text()
    w.on_button.click()
    assert w.on_button.text() == "Try a few questions"


def test_a_learner_can_read_through_the_lessons_without_answering(window, synced):
    """Read it reads a lesson's pages one after another, and on into the next lessons;
    nothing stops for questions and nothing is counted."""
    w = window
    reviews = synced.execute("SELECT count(*) FROM reviews").fetchone()[0]
    assert w.read_button.isVisible() and "Read it" in w.how.text()
    w.read_button.click()
    assert w.reading_only and w.page_index == 0 and w.lesson.number == 1
    for number in (1, 2):
        lesson = w.lesson
        assert lesson.number == number
        for index in range(len(lesson.pages)):
            assert w.stack.currentIndex() == 1 and w.page_index == index
            assert w.where.text().endswith("reading only, no questions")
            assert not w.read_on_button.isVisible()
            w.on_button.click()
    # Read on into lesson 3, chosen in the list too; the sidebar didn't open its first page.
    assert w.lesson.number == 3 and w.page_index == 0 and w.stack.currentIndex() == 1
    assert w.list.currentRow() == 2
    assert synced.execute("SELECT count(*) FROM reviews").fetchone()[0] == reviews
    # The last lesson's last page goes back to its first page.
    w.list.setCurrentRow(len(w.lessons) - 1)
    w.read_button.click()
    for _ in range(len(w.lesson.pages) - 1):
        w.on_button.click()
    assert w.on_button.text() == "Back to the lesson"
    w.on_button.click()
    assert w.stack.currentIndex() == 0 and w.title.text().startswith(f"Lesson {len(w.lessons)}:")


def test_a_lesson_started_can_be_read_on_past_its_questions(window, synced):
    w = window
    w.start_button.click()
    w.on_button.click()
    assert w.on_button.text() == "Try a few questions" and w.read_on_button.isVisible()
    stop = w.page_index
    w.read_on_button.click()                        # no questions: the next page
    assert w.stack.currentIndex() == 1 and w.page_index == stop + 1 and w.reading_only
    assert not w.read_on_button.isVisible()
    for _ in range(stop + 1, len(w.lesson.pages)):
        assert w.stack.currentIndex() == 1
        w.on_button.click()
    assert w.lesson.number == 2 and w.page_index == 0 and w.stack.currentIndex() == 1
    # Its questions are still there to answer from its first page.
    w.list.setCurrentRow(0)
    assert w.practise_button.isEnabled()
    assert w.start_button.text() == "Start the lesson"


@pytest.mark.parametrize("row", [0, -1])
def test_skip_final_questions_keeps_earlier_answers(window, synced, row):
    w = window
    lesson = w.lessons[row]
    w.list.setCurrentRow(w.lessons.index(lesson))
    w.start_button.click()
    for index in range(len(lesson.pages) - 1):
        assert w.page_index == index
        w.on_button.click()
        for _ in range(w.stops.get(index, 0) - w.question):
            w.answer.setText(w.current.accepted[0])
            w._enter()
            w._enter()
    assert w.on_button.text() == "Finish with questions"
    assert w.read_on_button.isVisible()
    remaining = course.missed(synced, lesson)
    assert 0 < len(remaining) < len(w.questions)
    w.read_on_button.click()
    if row == 0:
        assert w.lesson == w.lessons[1] and w.reading_only and w.page_index == 0
    else:
        assert w.lesson == lesson and w.stack.currentIndex() == 0
    assert course.missed(synced, lesson) == remaining
    assert lesson.key not in course.passed(synced, w.lessons)
