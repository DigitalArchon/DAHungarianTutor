# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The grammar course: lessons the learner chooses to do (tray menu › Grammar lessons),
beside the grammar questions that pop up. Each teaches a handful of syllabus points in
a few pages (resources/grammar_course.yaml), then practises them with the points' own
exercises.

The course leads: a point is met in its lesson, and the questions that pop up practise
the points met. No point of the course opens by itself. A lesson is done once every one
of its questions has been answered right without help, here or as they pop up, or its
points are marked Known, or the learner marks it complete (its points' reviews start:
mark_complete). When the next lesson's turn comes (selector.lesson_due), a card among
the usual lessons says so. Points made of first steps (polite or informal, the reply cards)
aren't in the course and keep opening by themselves.

A point is learned when marked Known (K on one of its questions, or in the course), or,
with learning.grammar_known = "both", when it's remembered as long as a word must be to
count as known. A Known point isn't asked in the lessons that pop up; the course can
still practise it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from itertools import groupby

import yaml

from .. import db, selector, srs

DONE = "grammar_course_done"          # state: the keys of the lessons done, in order
# state: lessons marked complete by hand, each with the points' items whose reviews the
# mark started (so Undo can stop those it started, if nothing has been answered since)
MARKED = "grammar_course_marked"
CARD_DAY = "grammar_lesson_card_day"  # state: the day the card for the next lesson came
RIGHT = ("correct", "variant")        # a review's result that is a right answer
PER_POINT = 3                         # top up to this many if there are fewer examples
ON_THE_PAGE = 2                       # of them, asked right after the point's pages


@dataclass(frozen=True)
class Example:
    hu: str
    en: str
    note: str = ""


@dataclass(frozen=True)
class Page:
    title: str
    text: str
    examples: tuple[Example, ...] = ()
    practise: tuple[str, ...] = ()            # points asked about straight after it
    key: str = ""                             # named by exercises needing this later page


@dataclass(frozen=True)
class Lesson:
    number: int
    key: str
    title: str
    points: tuple[str, ...]
    pages: tuple[Page, ...]


def _lessons(text: str) -> list[Lesson]:
    out = []
    entries = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or []
    for n, entry in enumerate(entries, start=1):
        pages = tuple(
            Page(str(p["title"]), str(p.get("text") or "").strip(),
                 tuple(Example(str(e["hu"]), str(e["en"]), str(e.get("note") or ""))
                       for e in p.get("examples") or []),
                 tuple(str(k) for k in p.get("practise") or []), str(p.get("key") or ""))
            for p in entry["pages"])
        out.append(Lesson(n, entry["key"], str(entry["title"]), tuple(entry["points"]),
                          pages))
    return out


@lru_cache(maxsize=1)
def _shipped() -> tuple[Lesson, ...]:
    return tuple(_lessons(resources.files("dateacher.resources").joinpath(
        "grammar_course.yaml").read_text("utf-8")))


def load(text: str | None = None) -> list[Lesson]:
    return _lessons(text) if text is not None else list(_shipped())


def teaching(point: str, lessons: list[Lesson] | None = None) -> list[Page]:
    """The pages that teach a point: those after the lesson's previous practice up to the
    one that practises it (the present tense: "The ending says who" and the you-forms);
    for a point with no practice of its own, the pages after the lesson's last practice.
    [] for a point the course doesn't teach."""
    for lesson in lessons or load():
        if point not in lesson.points:
            continue
        start = 0
        for i, page in enumerate(lesson.pages):
            if point in page.practise:
                return list(lesson.pages[start:i + 1])
            if page.practise:
                start = i + 1
        return list(lesson.pages[start:])
    return []


def continuation(point: str, key: str) -> str:
    """A later teaching page, shown with the first question that needs it."""
    for lesson in load():
        if point in lesson.points:
            for page in lesson.pages:
                if page.key == key:
                    return page_plain(page)
    return ""


def blocks(text: str) -> list[tuple[bool, list[str]]]:
    """A page's text as (is a list, its lines): its paragraphs, a list's lines ("- ")
    apart. A list can follow a sentence in the same paragraph; an indented line belongs
    to the item before it (the verb tables)."""
    out = []
    for block in text.split("\n\n"):
        lines = re.sub(r"\n[ \t]+", " ", block.strip()).splitlines()
        for bullets, group in groupby(lines, key=lambda ln: ln.startswith("- ")):
            group = list(group)
            out.append((bullets, [ln[2:] for ln in group] if bullets else [" ".join(group)]))
    return out


def page_plain(page: Page) -> str:
    """A page as plain text: its title, paragraphs, lists ("• ") and examples."""
    parts = [page.title]
    for bullets, lines in blocks(page.text):
        parts.append("\n".join(f"• {ln}" for ln in lines) if bullets else lines[0])
    if page.examples:
        parts.append("\n".join(f"{e.hu} — {e.en}" + (f" ({e.note})" if e.note else "")
                               for e in page.examples))
    return "\n\n".join(parts)


def course_points(lessons: list[Lesson]) -> set[str]:
    return {p for lesson in lessons for p in lesson.points}


def done(conn: sqlite3.Connection) -> list[str]:
    try:
        return list(json.loads(db.get_state(conn, DONE, "[]")))
    except ValueError:
        return []


def started(conn: sqlite3.Connection) -> bool:
    """A lesson has been taken: one of the course's points has been met."""
    return bool(done(conn)) or conn.execute(
        "SELECT 1 FROM reviews r JOIN items i ON i.id=r.item_id JOIN grammar_points g "
        "ON g.id=i.ref_id WHERE i.kind='grammar' AND g.opens_with='[]' LIMIT 1"
    ).fetchone() is not None


def finish(conn: sqlite3.Connection, key: str) -> None:
    keys = done(conn)
    if key not in keys:
        db.set_state(conn, DONE, db.dumps(keys + [key]))


def marked(conn: sqlite3.Connection) -> dict[str, list[int]]:
    """The lessons marked complete by hand (Mark complete), and the items it started."""
    try:
        value = json.loads(db.get_state(conn, MARKED, "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def mark_complete(conn: sqlite3.Connection, lesson: Lesson, now) -> list[int]:
    """The learner has studied this lesson (Mark complete): it counts as done, and each of
    its points not yet met and not Known starts its reviews, due now, so its questions
    come up among the usual lessons and keep coming back, as a point met in the lesson
    does. Unlike Known, which stops them. Returns the items started."""
    started = []
    marks = ",".join("?" * len(lesson.points))
    for (item,) in conn.execute(
            "SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
            f"WHERE i.kind='grammar' AND g.key IN ({marks}) AND g.known=0 "
            "AND i.suspended=0 AND i.fsrs_state IS NULL ORDER BY g.ord",
            lesson.points).fetchall():
        card = srs.introduce(now)
        conn.execute("UPDATE items SET fsrs_state=?, due_at=?, introduced_at=? WHERE id=?",
                     (card.to_json(), db.iso(card.due), db.iso(now), item))
        started.append(item)
    finish(conn, lesson.key)
    # Undo Known can start another point later. Undo complete must still know
    # which reviews the original mark started.
    hand = marked(conn)
    hand.setdefault(lesson.key, []).extend(started)
    db.set_state(conn, MARKED, db.dumps(hand))
    return started


def unmark_complete(conn: sqlite3.Connection, lesson: Lesson) -> None:
    """Undo Mark complete: the lesson isn't done any more (unless its questions say so,
    update_done), and a point whose reviews the mark started, not answered since, is
    back to not met."""
    hand = marked(conn)
    for item in hand.pop(lesson.key, []):
        conn.execute("UPDATE items SET fsrs_state=NULL, due_at=NULL, introduced_at=NULL "
                     "WHERE id=? AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.item_id=?)",
                     (item, item))
    db.set_state(conn, MARKED, db.dumps(hand))
    db.set_state(conn, DONE, db.dumps([k for k in done(conn) if k != lesson.key]))


def first_attempt(conn: sqlite3.Connection, lesson: Lesson) -> str | None:
    """When the learner first tried a grammar question on any point of this lesson."""
    marks = ",".join("?" * len(lesson.points))
    return conn.execute(
        "SELECT min(r.answered_at) FROM grammar_points g JOIN items i ON i.ref_id=g.id "
        "JOIN reviews r ON r.item_id=i.id WHERE i.kind='grammar' AND i.suspended=0 "
        f"AND g.key IN ({marks}) AND r.mode='grammar' AND r.exercise_id IS NOT NULL",
        lesson.points).fetchone()[0]


def progress(conn: sqlite3.Connection, lesson: Lesson, *, credit_known: bool = True
             ) -> tuple[list[tuple[int, int]], set[int]]:
    """The questions and the IDs that count towards completion. An independent
    correct answer counts permanently. A Known mark covers its own point only
    while the mark is set, so keep that credit out of the saved completion list."""
    asked = practice(conn, lesson)
    if not asked:
        return asked, set()
    items = list({item for item, _ in asked})
    marks = ",".join("?" * len(items))
    # Use the reviews_item index even on a profile with years of vocabulary reviews.
    right = {r[0] for r in conn.execute(
        f"SELECT DISTINCT exercise_id FROM reviews WHERE item_id IN ({marks}) "
        "AND result IN (?, ?) AND hint_used=0 AND mode NOT IN ('listen', 'respond', 'reply')",
        (*items, *RIGHT))}
    known = set()
    if credit_known:
        known = {r[0] for r in conn.execute(
            "SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
            f"WHERE i.id IN ({marks}) AND g.known=1", items)}
    return asked, {eid for item, eid in asked if eid in right or item in known}


def missed(conn: sqlite3.Connection, lesson: Lesson) -> list[tuple[int, int]]:
    """The lesson's questions still to answer right, in the order they're asked."""
    asked, right = progress(conn, lesson)
    return [q for q in asked if q[1] not in right]


def remaining_for_review(conn: sqlite3.Connection, item_id: int) -> list[int]:
    """Outstanding questions for a point the learner has already met."""
    point = conn.execute(
        "SELECT g.key FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE i.id=? "
        "AND i.kind='grammar' AND i.fsrs_state IS NOT NULL AND g.known=0", (item_id,)).fetchone()
    if not point:
        return []
    lesson = next((lesson for lesson in load() if point[0] in lesson.points), None)
    if not lesson or lesson.key in done(conn):
        return []
    return [eid for item, eid in missed(conn, lesson) if item == item_id]


def update_done(conn: sqlite3.Connection, lessons: list[Lesson]) -> list[str]:
    """Lessons whose every question has now been answered right without help join the lessons done,
    and stay there (a question added to one later doesn't undo it). Returns their keys."""
    keys = done(conn)
    new = []
    for lesson in lessons:
        if lesson.key in keys:
            continue
        asked, right = progress(conn, lesson, credit_known=False)
        if asked and all(q[1] in right for q in asked):
            new.append(lesson.key)
    if new:
        db.set_state(conn, DONE, db.dumps(keys + new))
    return new


def passed(conn: sqlite3.Connection, lessons: list[Lesson]) -> set[str]:
    """Include lessons finished by a mix of independent answers and Known marks."""
    known = {r[0] for r in conn.execute("SELECT key FROM grammar_points WHERE known=1")}
    keys = set(done(conn))
    for lesson in lessons:
        if lesson.key in keys or known.isdisjoint(lesson.points):
            continue
        if known.issuperset(lesson.points):
            keys.add(lesson.key)
        else:
            asked, covered = progress(conn, lesson)
            if asked and len(covered) == len(asked):
                keys.add(lesson.key)
    return keys


def next_lesson(conn: sqlite3.Connection, lessons: list[Lesson]) -> Lesson | None:
    keys = passed(conn, lessons)
    return next((lesson for lesson in lessons if lesson.key not in keys), None)


def open_points(conn: sqlite3.Connection, lessons: list[Lesson] | None = None) -> set[str]:
    """The course's points that may open in the pop-up lessons: those of lessons done.
    (Their points have all been met in the lesson, so in practice none is left to open:
    the course's grammar starts in its lessons.)"""
    lessons = lessons or load()
    keys = passed(conn, lessons)
    return {p for lesson in lessons if lesson.key in keys for p in lesson.points}


def set_known(conn: sqlite3.Connection, point: str, known: bool) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE grammar_points SET known=? WHERE key=?", (int(known), point))
        if not known:
            # A point already Known when Mark complete was pressed had no schedule.
            hand = marked(conn)
            for lesson in load():
                if lesson.key in hand and point in lesson.points:
                    mark_complete(conn, lesson, db.now())
                    break


def is_known(conn: sqlite3.Connection, point: str) -> bool:
    row = conn.execute("SELECT known FROM grammar_points WHERE key=?", (point,)).fetchone()
    return bool(row and row[0])


def point_state(conn: sqlite3.Connection, point: str, how: str = "both",
                days: float = 7.0, *, recalled: set[str] | None = None) -> str:
    """new (not met), learning, learned (remembered `days`, with how = "both") or
    known (marked Known)."""
    row = conn.execute(
        "SELECT g.known, i.fsrs_state FROM grammar_points g LEFT JOIN items i ON "
        "i.kind='grammar' AND i.ref_id=g.id WHERE g.key=?", (point,)).fetchone()
    if row is None:
        return "new"
    if row[0]:
        return "known"
    if row[1] is None:
        return "new"
    if how == "both":
        try:
            stability = float(json.loads(row[1]).get("stability") or 0)
        except (ValueError, TypeError, AttributeError):
            stability = 0.0
        if stability >= days:
            if recalled is None:
                recalled = selector.recalled_points(conn)
            if point in recalled:
                return "learned"
    return "learning"


def item_for(conn: sqlite3.Connection, point: str) -> int | None:
    row = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                       "WHERE i.kind='grammar' AND g.key=?", (point,)).fetchone()
    return row[0] if row else None


def _questions(conn: sqlite3.Connection, lesson: Lesson, per_point: int | None):
    """Keep the syllabus order even after an edit or a flag. The first examples
    go with the reading. A later one may use a rule on the next page."""
    for point in lesson.points:
        row = conn.execute(
            "SELECT i.id, g.examples, i.fsrs_state IS NOT NULL FROM items i "
            "JOIN grammar_points g ON g.id=i.ref_id "
            "WHERE i.kind='grammar' AND g.key=? AND i.suspended=0", (point,)).fetchone()
        if row is None:
            continue
        item, examples, met = row
        # The pages teach their own examples even before the learner knows
        # the vocabulary. Extra questions still need all their words.
        own = dict(conn.execute(
            "SELECT json_extract(payload, '$.full_sentence_hu'), id FROM exercises "
            "WHERE item_id=? AND generator_model='syllabus' AND status IN ('ready','used') "
            "AND type NOT IN ('respond','situation')", (item,)))
        sentences = list(dict.fromkeys(e['hu'] for e in json.loads(examples)))
        limit = per_point if per_point is not None else max(PER_POINT, len(sentences))
        chosen = [(item, own[s]) for s in sentences if s in own][:limit]
        early = {own[s] for s in sentences[:ON_THE_PAGE] if s in own}
        # A point with hardly any examples of its own (someone's own syllabus) is topped
        # up with written ones, once it has been met: a point starts with its own.
        short = min(limit, PER_POINT) - len(chosen)
        if short > 0 and met:
            chosen.extend((item, eid) for (eid,) in conn.execute(
                "SELECT e.id FROM exercises e WHERE e.item_id=? "
                "AND e.generator_model!='syllabus' AND e.type NOT IN ('respond','situation') "
                f"AND {selector.USABLE} ORDER BY e.id LIMIT ?", (item, short)))
        yield point, chosen, early


def practice(conn: sqlite3.Connection, lesson: Lesson,
             per_point: int | None = None) -> list[tuple[int, int]]:
    """All the lesson's examples, then usable extra questions for short points."""
    return [q for _, chosen, _ in _questions(conn, lesson, per_point) for q in chosen]


def practice_plan(conn: sqlite3.Connection, lesson: Lesson, per_point: int | None = None,
                  ) -> tuple[list[tuple[int, int]], dict[int, int]]:
    """The lesson's questions in the order they're asked, and where reading stops for them:
    {page index: how many questions are behind the learner once past that page}. After a
    page that names points under practise, the first few of each one's questions; the
    rest after the last page."""
    points = list(_questions(conn, lesson, per_point))
    left = [q for _, chosen, _ in points for q in chosen]
    early = {key: ids for key, _, ids in points}
    ordered: list[tuple[int, int]] = []
    stops: dict[int, int] = {}
    for index, page in enumerate(lesson.pages[:-1]):
        for point in page.practise:
            taken = [q for q in left if q[1] in early.get(point, ())]
            ordered += taken
            left = [q for q in left if q not in taken]
        if len(ordered) > max(stops.values(), default=0):
            stops[index] = len(ordered)
    return ordered + left, stops


__all__ = ["Lesson", "Page", "Example", "load", "done", "started", "finish", "next_lesson",
           "open_points", "set_known", "is_known", "point_state", "first_attempt",
           "progress", "missed",
           "update_done", "passed", "practice", "practice_plan",
           "course_points", "item_for"]
