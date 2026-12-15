# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose what the next lesson practises (design doc §5.2).

Debt comes first, in the controller. Then each lesson draws grammar (about
grammar_ratio of the time) or vocabulary to go first:
  grammar first: an overdue point (drills for forms missed before first), else a new
     point, else a point practised ahead of its time (unfinished questions first,
     at most early_grammar_per_day times a day each, and only a point with something
     to practise: NEEDS_PRACTICE); failing all three, as below.
  Before either, a new word when new words have fallen behind their share of the day's
  cards (new_word_share, new_word_owed).
  vocabulary first, in order:
     1. an overdue item: a word, else grammar (one of the most overdue, at random)
     2. something new: a word (fewer than new_words_per_day today), else a point
     3. a review that isn't due yet, so a lesson is never empty: of the EARLY_POOL due
        soonest, one of the EARLY_PICK seen longest ago
A new grammar point needs each prerequisite marked Known or answered right without a hint
after its introduction, fewer than new_grammar_per_day today, recent grammar accuracy above the
gate, and words_per_point words met (nouns, verbs and adjectives, not set phrases) for
each point open, itself included: grammar comes in words the learner knows (design §1),
so someone starting from nothing meets words first, and grammar's share grows with them.
Grammar is only chosen when a checked exercise is ready for it, and never a point marked
Known. The course's points start in their lessons (grammar/course.py), and the card for
the next lesson is paced by the words and phrases met, of any kind (lesson_due). Words marked
Known are never chosen, nor words flagged and not yet decided on in the review
list, nor the item just shown, nor (unless nothing else is left) the other side of what
was just reviewed: a word's other direction, a sentence's dictation, which would be
answered from what was on screen.
"""

from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from . import db, textnorm

OVERDUE_POOL = 5
EARLY_POOL = 20
# ...and of those, one of the few seen longest ago: with a dozen cards met, a random one
# of them came back two cards later and the learner saw each six times in an evening.
EARLY_PICK = 3
ACCURACY_WINDOW = 20
ACCURACY_MIN_REVIEWS = 5


@dataclass
class Mix:
    new_words_per_day: int = 10
    grammar_ratio: float = 0.3
    new_grammar_per_day: int = 2
    accuracy_gate: float = 0.8
    course_ratio: float = 0.25
    new_sentences_per_day: int = 6
    # Words met for each grammar point open: all 30 at 300 words, the few hundred the
    # design assumed a learner starts with.
    words_per_point: int = 10
    # A point practised ahead of its time at most this often a day: more is drilling.
    early_grammar_per_day: int = 3
    # At least this share of the cards answered in a day are new words (while the day's
    # allowance lasts), however many reviews are waiting.
    new_word_share: float = 0.15


@dataclass
class Choice:
    item_id: int
    new: bool
    reason: str
    kind: str = "vocab"
    exercise_id: int | None = None
    notes: list[str] = field(default_factory=list)
    needs_recall: bool = False


# An exercise made of phrases (a reply card, a polite-or-informal situation) is usable once
# they're met, in a lesson or marked Known: payload "needs", every one of these word-list
# keys, and "needs_any", at least one (a reply that doesn't fit, to choose against).
# Any other question waits while it's built on a word the learner doesn't know: payload
# "waits_for", kept up to date by the exercise writer (factory._recheck).
_MET = ("EXISTS (SELECT 1 FROM study_vocab v WHERE v.key={} AND (v.known=1 OR EXISTS (SELECT 1 "
        "FROM items vi WHERE vi.kind='vocab' AND vi.ref_id=v.id AND "
        "vi.fsrs_state IS NOT NULL)))")
_WORDS_READY = ("json_type(e.payload, '$.waits_for') IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM json_each(e.payload, '$.needs') n "
                f"WHERE NOT {_MET.format('n.value')}) AND (coalesce(json_array_length(e.payload, "
                "'$.needs_any'), 0) = 0 OR EXISTS (SELECT 1 FROM json_each(e.payload, "
                f"'$.needs_any') n WHERE {_MET.format('n.value')}))")
USABLE = f"e.status='ready' AND {_WORDS_READY}"

# A word flagged as wrong waits for the review list's decision, like a flagged exercise.
_VOCAB = ("FROM items i JOIN study_vocab v ON v.id = i.ref_id "
          "WHERE i.kind='vocab' AND v.kind!='letter' AND v.known=0 AND i.suspended=0 "
          "AND v.id NOT IN "
          "(SELECT vocab_id FROM flags WHERE resolution IS NULL AND vocab_id IS NOT NULL) ")
_GRAMMAR = ("FROM items i WHERE i.kind='grammar' AND i.suspended=0 AND i.ref_id NOT IN "
            "(SELECT id FROM grammar_points WHERE known=1) AND EXISTS "
            f"(SELECT 1 FROM exercises e WHERE e.item_id=i.id AND {USABLE}) ")
_FORM = ("FROM items i JOIN forms f ON f.id=i.ref_id "
         "JOIN grammar_points g ON g.key=f.grammar_key "
         "WHERE i.kind='form' AND i.suspended=0 AND g.known=0 AND g.in_syllabus=1 ")
# A dictation only once its sentence has a stretch of a recording to play: one that
# couldn't be placed (or isn't yet, during the import) waits rather than ask you to type
# what you can't hear.
_COURSE = ("FROM items i WHERE i.kind IN ('sentence','question') AND i.suspended=0 AND "
           "(i.direction != 'listen' OR EXISTS (SELECT 1 FROM sentences s JOIN texts t ON "
           "t.id=s.text_id, json_each(s.spans) sp WHERE s.id=i.ref_id AND "
           "json_extract(t.audio, '$.\"' || sp.key || '\"') IS NOT NULL)) ")
_BASE = {"vocab": _VOCAB, "grammar": _GRAMMAR, "course": _COURSE}
# A point is practised ahead of its time only while there is something to practise: a
# question it hasn't asked yet (the lesson's, or one written since), or a miss (or an
# answer with help) among its last GOING_WELL answers. One that keeps going right waits
# for its review. Without this, grammar's draw asked a beginner the same two-choice
# greeting questions six times a day for weeks, each one right, ahead of the words due
# and the new ones.
GOING_WELL = 3
NEEDS_PRACTICE = (
    "(EXISTS (SELECT 1 FROM exercises e WHERE e.item_id=i.id AND e.used_at IS NULL "
    f"AND {USABLE}) OR (SELECT count(*) FROM (SELECT r.result, r.hint_used FROM reviews r "
    "WHERE r.item_id=i.id AND r.result IN ('correct','variant','accent','understood','wrong') "
    f"ORDER BY r.id DESC LIMIT {GOING_WELL}) last WHERE last.result IN ('correct','variant') "
    f"AND last.hint_used=0) < {GOING_WELL}) ")
_NOT_TWIN = "AND NOT (i.kind=? AND i.ref_id=?)"


def _midnight(now: datetime) -> str:
    return db.iso(datetime.combine(now.astimezone().date(), time.min).astimezone())


def introduced_today(conn: sqlite3.Connection, now: datetime) -> int:
    """New words met today (a course's new sentences have an allowance of their own)."""
    return conn.execute(
        "SELECT count(*) FROM reviews r JOIN items i ON i.id=r.item_id WHERE i.kind='vocab' "
        "AND r.result='introduced' AND r.answered_at >= ?", (_midnight(now),)).fetchone()[0]


def answered_today(conn: sqlite3.Connection, now: datetime) -> int:
    """Cards answered today, of every kind (a new word's first showing is one)."""
    return conn.execute("SELECT count(*) FROM reviews WHERE answered_at >= ?",
                        (_midnight(now),)).fetchone()[0]


DAYS_COUNTED = 7        # a day's cards: the average of the days answered in the last seven
A_DAY_AT_LEAST = 20     # ...and never taken for fewer (nor for someone just starting)


def a_days_cards(conn: sqlite3.Connection, now: datetime) -> int:
    """How many cards the learner answers in a day, going by the days with any among
    the last DAYS_COUNTED before today."""
    since = _midnight(now - timedelta(days=DAYS_COUNTED))
    days = [n for (n,) in conn.execute(
        "SELECT count(*) FROM reviews WHERE answered_at >= ? AND answered_at < ? "
        "GROUP BY substr(answered_at, 1, 10)", (since, _midnight(now)))]
    return max(A_DAY_AT_LEAST, round(sum(days) / len(days)) if days else 0)


def reviews_waiting(conn: sqlite3.Connection, now: datetime) -> int:
    """How many reviews are due, when that is more than a day's worth of cards (0 when
    it isn't): the learner is behind, and has more to gain from catching up than from
    new words."""
    due = due_now(conn, now)
    return due if due > a_days_cards(conn, now) else 0


def new_word_owed(conn: sqlite3.Connection, now: datetime, mix: Mix) -> bool:
    """The next card should be a new word, to keep new words' share of the day's cards
    (Mix.new_word_share): reviews came first without limit, and a learner doing 35
    cards a day met 10, 9, 6, 0, 3, 0 and 2 new words in their first week, every card
    after the third day being a review. The share gives way while more than a day's
    worth of reviews is waiting: kept regardless, 59 were waiting after two weeks and
    fewer words were remembered."""
    if mix.new_word_share <= 0 or reviews_waiting(conn, now):
        return False
    return int(mix.new_word_share * (answered_today(conn, now) + 1)) > introduced_today(
        conn, now)


def grammar_introduced_today(conn: sqlite3.Connection, now: datetime) -> int:
    return conn.execute(
        "SELECT count(*) FROM items WHERE kind='grammar' AND introduced_at >= ?",
        (_midnight(now),)).fetchone()[0]


_GRAMMAR_RESULTS = (
    "SELECT r.result FROM reviews r JOIN items i ON i.id=r.item_id "
    "JOIN grammar_points g ON g.id=i.ref_id WHERE i.kind='grammar' "
    "AND g.known=0 AND i.suspended=0 "
    "AND r.result IN ('correct','variant','accent','understood','wrong') "
    "AND r.mode NOT IN ('listen', 'respond', 'reply') ")


def grammar_accuracy(conn: sqlite3.Connection) -> float | None:
    """How well recent grammar went. Not counting dictations: a miss there is about
    hearing, not the grammar point. Nor a point marked Known or taken out of lessons: it
    isn't asked again, so its misses could never be made up, and new grammar stayed shut
    for good (a learner's first point, missed twice and then marked Known)."""
    results = [r[0] for r in conn.execute(
        _GRAMMAR_RESULTS + "ORDER BY r.id DESC LIMIT ?", (ACCURACY_WINDOW,))]
    if len(results) < ACCURACY_MIN_REVIEWS:
        return None
    return sum(1 for r in results if r in ("correct", "variant")) / len(results)


# The syllabus's own examples first (checked by hand, and the point's plainest case: a
# parkban / a liftben), then the AI's.
# One answered wrong first (it was asked: used_at), to try it again; then the syllabus's
# own examples, then the rest as they were written.
EXERCISE_ORDER = ("ORDER BY (used_at IS NULL), (generator_model != 'syllabus'), "
                  "json_extract(payload, '$.position'), id")


def ready_exercise(conn: sqlite3.Connection, item_id: int) -> int | None:
    """The point's next exercise: ready, and made of phrases met if it's made of any."""
    return _pick_exercise(conn, item_id)[0]


def _pick_exercise(conn: sqlite3.Connection, item_id: int) -> tuple[int | None, bool]:
    """Prefer outstanding questions of the selected point. A correct answer with
    help can already be 'used', even on profiles from before lesson tracking.
    Keep the usual retries and new examples ahead of revisiting those answers."""
    from .grammar import course
    left = course.remaining_for_review(conn, item_id)
    if left:
        marks = ",".join("?" * len(left))
        row = conn.execute(
            f"SELECT e.id FROM exercises e WHERE e.id IN ({marks}) AND {_WORDS_READY} "
            "ORDER BY (status='used'), (used_at IS NULL), used_at, "
            "json_extract(payload, '$.position'), id LIMIT 1", left).fetchone()
        if row:
            return row[0], True
    row = conn.execute(f"SELECT e.id FROM exercises e WHERE e.item_id=? AND {USABLE} "
                       f"{EXERCISE_ORDER} LIMIT 1", (item_id,)).fetchone()
    return (row[0] if row else None), False


def can_resume(conn: sqlite3.Connection, item_id: int, kind: str) -> bool:
    """A snoozed point or drill may have been marked Known or taken out since."""
    base = _FORM if kind == "form" else _GRAMMAR
    return conn.execute(f"SELECT 1 {base} AND i.id=?", (item_id,)).fetchone() is not None


CONTENT_POS = {"noun", "verb", "adjective"}


def words_met(conn: sqlite3.Connection) -> int:
    """Words met in a lesson (or ticked Known) that exercises are written in: nouns,
    verbs and adjectives. Not greetings and set phrases (ten of those met said nothing
    about being ready for a házban / kertben). A word with no part of speech (some decks
    give none) counts, unless it's one of the first steps."""
    from . import frequency
    steps = {textnorm.normalize_answer(s["hu"]) for s in frequency.first_steps()}
    count = 0
    for hu, pos in conn.execute(
            "SELECT v.hu, v.pos FROM study_vocab v WHERE v.kind='word' AND (v.known=1 OR "
            "EXISTS (SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id AND "
            "i.fsrs_state IS NOT NULL))"):
        if set(pos.split("/")) & CONTENT_POS or (
                not pos and textnorm.normalize_answer(hu) not in steps):
            count += 1
    return count


def cards_met(conn: sqlite3.Connection) -> int:
    """Words and phrases met in a lesson or ticked Known, of any kind (not letters): what
    the card for the next grammar lesson is paced by. A lesson's pages give every word
    they use with its English, so it needs no stock of nouns and verbs first (words_met:
    the 10th of those is the 136th card in the order, and a beginner following the
    pop-ups wasn't sent to the first lesson in six weeks)."""
    return conn.execute(
        "SELECT count(*) FROM study_vocab v WHERE v.kind!='letter' AND (v.known=1 OR EXISTS "
        "(SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id AND "
        "i.fsrs_state IS NOT NULL))").fetchone()[0]


STEADY_DAYS = 7         # the grammar begun has "gone right for a while" after this long


def grammar_steady(conn: sqlite3.Connection, now: datetime, mix: Mix) -> bool:
    """The grammar begun has gone right for a week: no point was begun in the last
    STEADY_DAYS, and of the grammar answers in them (ACCURACY_MIN_REVIEWS at least, not
    dictations or reply cards) the gate's share were right. Then the next lesson's turn
    has come whatever the words met: paced by them alone, a learner whose new words had
    slowed waited 17 days for the next lesson with every grammar answer right."""
    since = db.iso(now - timedelta(days=STEADY_DAYS))
    if conn.execute(
            "SELECT 1 FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE "
            "i.kind='grammar' AND g.known=0 AND i.suspended=0 AND g.opens_with='[]' "
            "AND i.introduced_at > ? LIMIT 1",
            (since,)).fetchone():
        return False
    results = [r[0] for r in conn.execute(
        _GRAMMAR_RESULTS + "AND r.answered_at > ?", (since,))]
    if len(results) < ACCURACY_MIN_REVIEWS:
        return False
    return sum(r in ("correct", "variant") for r in results) / len(results) >= mix.accuracy_gate


def recalled_points(conn: sqlite3.Connection) -> set[str]:
    """Grammar points answered right at least once after their introduction (whose first
    exercise comes with the rule), without a hint: only these are prerequisites met. An
    answer finished with Tab's letters shows it can be done with help; the next point
    waits for one done alone."""
    return {r[0] for r in conn.execute(
        "SELECT g.key FROM items i JOIN grammar_points g ON g.id=i.ref_id "
        "WHERE i.kind='grammar' AND EXISTS (SELECT 1 FROM reviews r WHERE r.item_id=i.id "
        "AND r.result IN ('correct','variant') AND r.hint_used=0 "
        "AND r.mode NOT IN ('listen', 'respond', 'reply') "
        "AND r.id > (SELECT min(r0.id) FROM reviews r0 WHERE r0.item_id=i.id))")}


def _new_grammar(conn: sqlite3.Connection, now: datetime, mix: Mix, skip: int) -> int | None:
    if grammar_introduced_today(conn, now) >= mix.new_grammar_per_day:
        return None
    accuracy = grammar_accuracy(conn)
    if accuracy is not None and accuracy < mix.accuracy_gate:
        return None
    # A point made of first steps (polite or informal, the reply cards) doesn't wait for
    # words, nor make the next point wait for more: it opens with its first exercise
    # whose phrases are met (USABLE, in the query).
    introduced = {r[0] for r in conn.execute(
        "SELECT g.key FROM items i JOIN grammar_points g ON g.id=i.ref_id "
        "WHERE i.kind='grammar' AND i.suspended=0 AND g.known=0 "
        "AND i.introduced_at IS NOT NULL AND g.opens_with='[]'")}
    words_ready = words_met(conn) >= mix.words_per_point * (len(introduced) + 1)
    prerequisites_met = recalled_points(conn) | {
        r[0] for r in conn.execute("SELECT key FROM grammar_points WHERE known=1")}
    from .grammar import course
    lessons = course.load()
    in_course, allowed = course.course_points(lessons), course.open_points(conn, lessons)
    for item_id, prereqs, opens_with, key in conn.execute(
            "SELECT i.id, g.prereqs, g.opens_with, g.key FROM items i JOIN grammar_points g "
            "ON g.id=i.ref_id WHERE i.kind='grammar' AND i.suspended=0 AND g.known=0 "
            "AND i.fsrs_state IS NULL AND i.id != ? "
            f"AND EXISTS (SELECT 1 FROM exercises e WHERE e.item_id=i.id AND {USABLE}) "
            "ORDER BY g.ord", (skip,)):
        if key in in_course and key not in allowed:
            continue                     # the course leads: this comes with its lesson
        if not json.loads(opens_with) and not words_ready:
            continue
        if prerequisites_met.issuperset(json.loads(prereqs)):
            return item_id
    return None


@dataclass
class LessonDue:
    """The grammar lesson whose turn has come. `left` of its `total` questions are still
    to answer right; total 0: it hasn't been taken yet."""
    lesson: object                      # grammar.course.Lesson
    left: int = 0
    total: int = 0


def lesson_due(conn: sqlite3.Connection, now: datetime, mix: Mix) -> LessonDue | None:
    """The grammar lesson to send the learner to, or None.

    The course's grammar starts in its lessons (tray menu › Grammar lessons), so when a
    new point's turn would have come here, the next lesson's has: once words_per_point
    words and phrases are met (cards_met) for each of the course's points begun, this
    one included, so the first lesson's card comes after the first ten cards; or once
    the grammar begun has gone right for a week (grammar_steady). The limits
    on introducing new grammar don't prevent a reminder to finish a lesson already
    attempted, even if the learner hasn't reached all of its points yet."""
    from .grammar import course
    lessons = course.load()
    lesson = course.next_lesson(conn, lessons)
    if lesson is None:
        return None
    started = course.first_attempt(conn, lesson)
    if started is not None:
        if started >= _midnight(now):
            return None
        asked, covered = course.progress(conn, lesson)
        left = len(asked) - len(covered)
        return LessonDue(lesson, left, len(asked)) if left else None
    accuracy = grammar_accuracy(conn)
    if accuracy is not None and accuracy < mix.accuracy_gate:
        return None
    today = grammar_introduced_today(conn, now)
    marks = ",".join("?" * len(lesson.points))
    rows = {r[0]: r for r in conn.execute(
        "SELECT g.key, i.fsrs_state, g.prereqs FROM grammar_points g JOIN items i ON "
        f"i.kind='grammar' AND i.ref_id=g.id WHERE g.key IN ({marks}) AND g.known=0 "
        "AND i.suspended=0", lesson.points)}
    unmet = [key for key in lesson.points if key in rows and rows[key][1] is None]
    if not unmet or today >= mix.new_grammar_per_day:
        return None
    introduced = conn.execute(
        "SELECT count(*) FROM items i JOIN grammar_points g ON g.id=i.ref_id "
        "WHERE i.kind='grammar' AND i.suspended=0 AND g.known=0 "
        "AND i.introduced_at IS NOT NULL AND g.opens_with='[]'").fetchone()[0]
    if (cards_met(conn) < mix.words_per_point * (introduced + 1)
            and not grammar_steady(conn, now, mix)):
        return None
    met = recalled_points(conn) | {
        r[0] for r in conn.execute("SELECT key FROM grammar_points WHERE known=1")}
    if not met.issuperset(json.loads(rows[unmet[0]][2])):
        return None
    return LessonDue(lesson)


def steps_met(conn: sqlite3.Connection, phrases: list[str]) -> bool:
    """Every one of these (first steps, by their Hungarian) met in a lesson or Known."""
    for hu in phrases:
        if not conn.execute(
                "SELECT 1 FROM study_vocab v WHERE v.key=? AND (v.known=1 OR EXISTS (SELECT 1 "
                "FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id AND "
                "i.fsrs_state IS NOT NULL))", (textnorm.normalize_answer(hu),)).fetchone():
            return False
    return True


def least_recent(conn: sqlite3.Connection, item_ids: list[int]) -> list[int]:
    """These items, the one seen longest ago first (never seen first of all). Seeing a
    word either way round counts, and a sentence's dictation: its twin was on screen."""
    if not item_ids:
        return []
    marks = ",".join("?" * len(item_ids))
    seen = dict(conn.execute(
        "SELECT i.id, (SELECT max(r.answered_at) FROM items j JOIN reviews r ON "
        "r.item_id=j.id WHERE j.kind=i.kind AND j.ref_id=i.ref_id) "
        f"FROM items i WHERE i.id IN ({marks})", item_ids))
    return sorted(item_ids, key=lambda i: (seen.get(i) is not None, seen.get(i) or ""))


def _new_course(conn: sqlite3.Connection, now: datetime, mix: Mix, skip: int) -> int | None:
    from .courses import progress
    if progress.introduced_today(conn, _midnight(now)) >= mix.new_sentences_per_day:
        return None
    return progress.next_new(conn, skip)


def next_item(conn: sqlite3.Connection, now: datetime, mix: Mix | int,
              exclude: int | None = None, rng: random.Random | None = None) -> Choice | None:
    """The next lesson: something due (catching up comes first), else something new
    (within the day's limits), else practice ahead of time."""
    if isinstance(mix, int):
        mix = Mix(new_words_per_day=mix)
    rng = rng or random.Random()
    skip = exclude if exclude is not None else -1
    stamp = db.iso(now)
    grammar_first = rng.random() < mix.grammar_ratio
    # (kind, ref_id) of the item just reviewed: its twin waits. Not after a word's first
    # meeting: then its recall comes next on purpose.
    twin: list = ["", -1]
    row = conn.execute("SELECT kind, ref_id FROM items WHERE id=?", (skip,)).fetchone()
    last = conn.execute("SELECT result FROM reviews WHERE item_id=? ORDER BY id DESC LIMIT 1",
                        (skip,)).fetchone()
    if row and not (last and last[0] == "introduced"):
        twin = [row[0], row[1]]
    relaxed = False                     # the last try: see the end

    def overdue(kind: str) -> Choice | None:
        if kind == "grammar":
            # Drills for forms missed before come first among grammar.
            drill = conn.execute(
                f"SELECT i.id {_FORM} AND i.due_at <= ? "
                "AND i.id != ? ORDER BY i.due_at LIMIT 1", (stamp, skip)).fetchone()
            if drill:
                return Choice(drill[0], False, "drill", "form")
        base = _BASE[kind]
        rows = conn.execute(
            f"SELECT i.id {base} AND i.fsrs_state IS NOT NULL AND i.due_at <= ? AND i.id != ? "
            f"{_NOT_TWIN} ORDER BY i.due_at LIMIT ?",
            (stamp, skip, *twin, OVERDUE_POOL)).fetchall()
        return Choice(rng.choice(rows)[0], False, "due", kind) if rows else None

    def new(kind: str) -> Choice | None:
        if kind == "grammar":
            item = _new_grammar(conn, now, mix, skip)
            return Choice(item, True, "new", "grammar") if item else None
        if kind == "course":
            item = _new_course(conn, now, mix, skip)
            return Choice(item, True, "new", "course") if item else None
        if introduced_today(conn, now) >= mix.new_words_per_day:
            return None
        # A word known one way (from Anki, say) is learnt the other way first.
        half = conn.execute(
            f"SELECT i.id {_VOCAB} AND i.fsrs_state IS NULL "
            "AND EXISTS (SELECT 1 FROM items j WHERE j.kind='vocab' AND j.ref_id=v.id "
            "            AND j.id != i.id AND j.fsrs_state IS NOT NULL) "
            f"AND i.id != ? {_NOT_TWIN} ORDER BY v.intro_order LIMIT 1",
            (skip, *twin)).fetchone()
        if half:
            return Choice(half[0], True, "new", "vocab")
        row = conn.execute(
            f"SELECT i.id {_VOCAB} AND i.direction='hu_en' "
            "AND NOT EXISTS (SELECT 1 FROM items j WHERE j.kind='vocab' AND j.ref_id=v.id "
            "                AND j.fsrs_state IS NOT NULL) "
            "AND i.id != ? ORDER BY v.intro_order LIMIT 1",
            (skip,)).fetchone()
        return Choice(row[0], True, "new", "vocab") if row else None

    def early(kind: str) -> Choice | None:
        base = _BASE[kind]
        cap, args = "", ()
        if kind == "grammar" and not relaxed:
            # A point already practised enough today waits, and so does one with nothing
            # to practise.
            cap = ("AND (SELECT count(*) FROM reviews r WHERE r.item_id=i.id AND "
                   f"r.answered_at >= ?) < ? AND {NEEDS_PRACTICE}")
            args = (_midnight(now), mix.early_grammar_per_day)
        rows = conn.execute(
            f"SELECT i.id {base} AND i.fsrs_state IS NOT NULL AND i.id != ? {_NOT_TWIN} "
            f"{cap}ORDER BY i.due_at LIMIT ?", (skip, *twin, *args, EARLY_POOL)).fetchall()
        if not rows:
            return None
        stale = least_recent(conn, [r[0] for r in rows])[:EARLY_PICK]
        return Choice(rng.choice(stale), False, "early", kind)

    order: tuple[str, ...] = ("grammar", "vocab") if grammar_first else ("vocab", "grammar")
    if conn.execute("SELECT 1 FROM texts LIMIT 1").fetchone():
        # Courses take about course_ratio of the lessons, and the rest when nothing else
        # is due. (No course: no extra draw, so the rest is chosen as before.)
        order = ("course", *order) if rng.random() < mix.course_ratio else (*order, "course")
    plan = [(step, kind) for step in (overdue, new, early) for kind in order]
    if order[0] == "grammar":
        # Grammar's draw: grammar at every step before anything else, so its share is
        # about grammar_ratio whenever there is grammar to practise.
        plan = [(step, "grammar") for step in (overdue, new, early)] + [
            p for p in plan if p[1] != "grammar"]
    if new_word_owed(conn, now, mix):
        plan = [(new, "vocab"), *plan]       # (None once the day's allowance is used)
    # Nothing found: once more without the twin's wait and the daily limit on a point
    # ahead of its time (early() reads `relaxed`), so a lesson is never empty while
    # anything is left.
    for relaxed in (False, True):
        if relaxed:
            twin[:] = ["", -1]
        for step, kind in plan:
            choice = step(kind)
            if choice:
                if choice.kind == "grammar":
                    choice.exercise_id, choice.needs_recall = _pick_exercise(conn, choice.item_id)
                return choice
    return None


def due_now(conn: sqlite3.Connection, now: datetime) -> int:
    """How many lessons' time has come: reviews due, grammar due with an exercise
    ready, drills due."""
    stamp = db.iso(now)
    total = sum(conn.execute(f"SELECT count(*) {base} AND i.fsrs_state IS NOT NULL "
                             "AND i.due_at <= ?", (stamp,)).fetchone()[0]
                for base in _BASE.values())
    return total + conn.execute(f"SELECT count(*) {_FORM} AND i.due_at <= ?",
                                (stamp,)).fetchone()[0]


def next_due(conn: sqlite3.Connection) -> datetime | None:
    """When the next of what due_now counts comes due (None: nothing studied yet)."""
    stamps = [conn.execute(f"SELECT min(i.due_at) {base} AND i.fsrs_state IS NOT NULL"
                           ).fetchone()[0] for base in _BASE.values()]
    stamps.append(conn.execute(f"SELECT min(i.due_at) {_FORM}").fetchone()[0])
    times = [datetime.fromisoformat(s) for s in stamps if s]
    return min(times) if times else None


def practice_only(conn: sqlite3.Connection, now: datetime, mix: Mix,
                  exclude: int | None = None) -> bool:
    """Only early reviews can follow. Grammar and course material have their own
    daily limits, and with no eligible card Next would just close the window."""
    if introduced_today(conn, now) < mix.new_words_per_day or due_now(conn, now):
        return False
    skip = exclude if exclude is not None else -1
    # Even on the last try, next_item skips the last item and never drills a form early.
    if not any(conn.execute(f"SELECT 1 {base} AND i.fsrs_state IS NOT NULL "
                            "AND i.id != ? LIMIT 1", (skip,)).fetchone()
               for base in _BASE.values()):
        return False
    if conn.execute("SELECT 1 FROM texts LIMIT 1").fetchone() and (
            _new_course(conn, now, mix, skip) is not None):
        return False
    return _new_grammar(conn, now, mix, skip) is None


def counts(conn: sqlite3.Connection, now: datetime) -> dict[str, int]:
    due = due_now(conn, now)
    words = conn.execute("SELECT count(*) FROM study_vocab WHERE kind != 'letter'").fetchone()[0]
    known = conn.execute("SELECT count(*) FROM study_vocab WHERE known=1").fetchone()[0]
    learning = conn.execute(
        "SELECT count(DISTINCT i.ref_id) FROM items i JOIN study_vocab v ON v.id=i.ref_id "
        "WHERE i.kind='vocab' AND i.fsrs_state IS NOT NULL"
    ).fetchone()[0]
    grammar = conn.execute(
        "SELECT count(*) FROM items WHERE kind='grammar' AND fsrs_state IS NOT NULL").fetchone()[0]
    ready = conn.execute("SELECT count(*) FROM exercises e JOIN items i ON i.id=e.item_id "
                         "JOIN grammar_points g ON g.id=i.ref_id "
                         f"WHERE i.suspended=0 AND g.known=0 AND {USABLE}").fetchone()[0]
    return {"due": due, "words": words, "known": known, "learning": learning,
            "new_today": introduced_today(conn, now), "grammar": grammar, "ready": ready}
