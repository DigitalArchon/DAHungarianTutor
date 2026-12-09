# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The grammar course: lessons the learner chooses to do (tray menu › Grammar lessons),
beside the grammar questions that pop up. Each teaches a handful of syllabus points in
a few pages (resources/grammar_course.yaml), then practises them with the points' own
exercises.

Once a lesson is done, the course leads: new points come only from lessons done, and
the pop-up questions review those. When every point of the lessons done is learned, the
learner is told, once, which lesson is next. Someone who never opens the course gets
new points by themselves, as before. Points made of first steps (polite or informal,
the reply cards) aren't in the course and keep opening by themselves.

A point is learned when marked Known (K on one of its questions, or in the course), or,
with learning.grammar_known = "both", when it's remembered as long as a word must be to
count as known. A Known point isn't asked in the lessons that pop up; the course can
still practise it.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import yaml

from .. import db

DONE = "grammar_course_done"          # state: the keys of the lessons done, in order
ADVISED = "grammar_course_advised"    # state: the lesson last suggested as next
PER_POINT = 3                         # practice questions for each point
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
                 tuple(str(k) for k in p.get("practise") or []))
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


def course_points(lessons: list[Lesson]) -> set[str]:
    return {p for lesson in lessons for p in lesson.points}


def done(conn: sqlite3.Connection) -> list[str]:
    try:
        return list(json.loads(db.get_state(conn, DONE, "[]")))
    except ValueError:
        return []


def started(conn: sqlite3.Connection) -> bool:
    return bool(done(conn))


def finish(conn: sqlite3.Connection, key: str) -> None:
    keys = done(conn)
    if key not in keys:
        db.set_state(conn, DONE, db.dumps(keys + [key]))


def next_lesson(conn: sqlite3.Connection, lessons: list[Lesson]) -> Lesson | None:
    keys = set(done(conn))
    return next((lesson for lesson in lessons if lesson.key not in keys), None)


def open_points(conn: sqlite3.Connection, lessons: list[Lesson] | None = None) -> set[str] | None:
    """The course's points that may open in the pop-up lessons: those of lessons done,
    once the course is started; None (no limit) before."""
    keys = set(done(conn))
    if not keys:
        return None
    return {p for lesson in (lessons or load()) if lesson.key in keys for p in lesson.points}


def set_known(conn: sqlite3.Connection, point: str, known: bool) -> None:
    conn.execute("UPDATE grammar_points SET known=? WHERE key=?", (int(known), point))


def point_state(conn: sqlite3.Connection, point: str, how: str = "both",
                days: float = 7.0) -> str:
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
            return "learned"
    return "learning"


def all_learned(conn: sqlite3.Connection, lessons: list[Lesson], how: str = "both",
                days: float = 7.0) -> bool:
    """Every point of the lessons done is learned or Known (and some lesson is done)."""
    keys = set(done(conn))
    points = [p for lesson in lessons if lesson.key in keys for p in lesson.points]
    return bool(points) and all(point_state(conn, p, how, days) in ("learned", "known")
                                for p in points)


def advice(conn: sqlite3.Connection, lessons: list[Lesson], how: str = "both",
           days: float = 7.0) -> str:
    """Once for each next lesson, when everything done is learned: what to do next."""
    nxt = next_lesson(conn, lessons)
    if nxt is None or not all_learned(conn, lessons, how, days):
        return ""
    if db.get_state(conn, ADVISED) == nxt.key:
        return ""
    db.set_state(conn, ADVISED, nxt.key)
    return (f"You've learned the grammar from your lessons so far. New grammar questions "
            f"come with the next lesson: {nxt.number}. {nxt.title} (tray menu › Grammar "
            "lessons).")


def item_for(conn: sqlite3.Connection, point: str) -> int | None:
    row = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                       "WHERE i.kind='grammar' AND g.key=?", (point,)).fetchone()
    return row[0] if row else None


def practice(conn: sqlite3.Connection, lesson: Lesson,
             per_point: int = PER_POINT) -> list[tuple[int, int]]:
    """(item, exercise) for each question: each point's own examples first (checked by
    hand with the syllabus, used or not), then exercises the AI wrote that are ready."""
    out = []
    for point in lesson.points:
        item = item_for(conn, point)
        if item is None:
            continue
        rows = conn.execute(
            "SELECT id FROM exercises WHERE item_id=? AND type NOT IN ('respond', "
            "'situation') AND ((generator_model='syllabus' AND status IN ('ready','used')) "
            "OR status='ready') ORDER BY (generator_model != 'syllabus'), id LIMIT ?",
            (item, per_point)).fetchall()
        out += [(item, r[0]) for r in rows]
    return out


def practice_plan(conn: sqlite3.Connection, lesson: Lesson, per_point: int = PER_POINT,
                  ) -> tuple[list[tuple[int, int]], dict[int, int]]:
    """The lesson's questions in the order they're asked, and where reading stops for them:
    {page index: how many questions are behind the learner once past that page}. After a
    page that names points under practise, the first few of each one's questions; the
    rest after the last page."""
    left = practice(conn, lesson, per_point)
    ordered: list[tuple[int, int]] = []
    stops: dict[int, int] = {}
    for index, page in enumerate(lesson.pages[:-1]):
        for point in page.practise:
            item = item_for(conn, point)
            taken = [q for q in left if q[0] == item][:ON_THE_PAGE]
            ordered += taken
            left = [q for q in left if q not in taken]
        if len(ordered) > max(stops.values(), default=0):
            stops[index] = len(ordered)
    return ordered + left, stops


__all__ = ["Lesson", "Page", "Example", "load", "done", "started", "finish", "next_lesson",
           "open_points", "set_known", "point_state", "all_learned", "advice", "practice",
           "practice_plan",
           "course_points", "item_for"]
