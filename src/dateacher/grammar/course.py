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
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from itertools import groupby

import yaml

from .. import db, selector

DONE = "grammar_course_done"          # state: the keys of the lessons done, in order
ADVISED = "grammar_course_advised"    # state: the lesson last suggested as next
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


def all_learned(conn: sqlite3.Connection, lessons: list[Lesson], how: str = "both",
                days: float = 7.0) -> bool:
    """Every point of the lessons done is learned or Known (and some lesson is done)."""
    keys = set(done(conn))
    points = [p for lesson in lessons if lesson.key in keys for p in lesson.points]
    if not points:
        return False
    recalled = selector.recalled_points(conn) if how == "both" else set()
    return all(point_state(conn, p, how, days, recalled=recalled) in ("learned", "known")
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


def _questions(conn: sqlite3.Connection, lesson: Lesson, per_point: int | None):
    """Keep the syllabus order even after an edit or a flag. The first examples
    go with the reading. A later one may use a rule on the next page."""
    for point in lesson.points:
        row = conn.execute(
            "SELECT i.id, g.examples FROM items i JOIN grammar_points g ON g.id=i.ref_id "
            "WHERE i.kind='grammar' AND g.key=? AND i.suspended=0", (point,)).fetchone()
        if row is None:
            continue
        item, examples = row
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
        if len(chosen) < limit:
            chosen.extend((item, eid) for (eid,) in conn.execute(
                "SELECT e.id FROM exercises e WHERE e.item_id=? "
                "AND e.generator_model!='syllabus' AND e.type NOT IN ('respond','situation') "
                f"AND {selector.USABLE} ORDER BY e.id LIMIT ?", (item, limit - len(chosen))))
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
           "open_points", "set_known", "is_known", "point_state", "all_learned", "advice",
           "practice", "practice_plan",
           "course_points", "item_for"]
