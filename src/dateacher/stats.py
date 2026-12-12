# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers for the stats window: progress, accuracy, streak, what's coming up."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import db, textnorm

GRADED = ("correct", "variant", "accent", "understood", "wrong")


@dataclass
class PointStats:
    title: str
    reviews: int
    accuracy: float | None
    due: str | None


@dataclass
class Summary:
    words: int
    known: int
    learning: int
    grammar_started: int
    grammar_total: int
    reviews_today: int
    reviews_week: int
    accuracy_week: float | None
    streak: int
    forecast: list[tuple[str, int]] = field(default_factory=list)
    points: list[PointStats] = field(default_factory=list)
    skills: list[tuple[str, int, int]] = field(default_factory=list)   # what, right, of


# Each skill the last week's answers practised, by the review's mode: counts, not a
# percentage, so five answers read as five.
# A reply card read off the screen (mode reply) isn't understanding speech.
SKILLS = (
    ("respond", "Understood what was said and answered"),
    ("listen", "Typed what you heard"),
    ("reply", "Read and answered"),
    ("hu_en", "Hungarian into English"),
    ("en_hu", "English into Hungarian"),
    ("grammar", "Grammar"),
)


def skills(conn: sqlite3.Connection, since: str) -> list[tuple[str, int, int]]:
    """(what, right, answered) for each skill practised since then."""
    out = []
    for mode, what in SKILLS:
        results = [r[0] for r in conn.execute(
            f"SELECT result FROM reviews WHERE answered_at >= ? AND mode=? "
            f"AND result IN {GRADED}", (since, mode))]
        if results:
            out.append((what, sum(r in ("correct", "variant") for r in results),
                        len(results)))
    return out


def _local_day(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone().date().isoformat()


def summary(conn: sqlite3.Connection, now: datetime) -> Summary:
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    week_ago = db.iso(now - timedelta(days=7))
    days = {_local_day(r[0]) for r in conn.execute(
        "SELECT answered_at FROM reviews WHERE answered_at IS NOT NULL")}
    today = now.astimezone().date()
    streak = 0
    day = today if today.isoformat() in days else today - timedelta(days=1)
    while day.isoformat() in days:
        streak += 1
        day -= timedelta(days=1)
    graded_week = [r[0] for r in conn.execute(
        f"SELECT result FROM reviews WHERE answered_at >= ? AND result IN {GRADED}",
        (week_ago,))]
    accuracy = (sum(r in ("correct", "variant") for r in graded_week) / len(graded_week)
                if graded_week else None)
    forecast = []
    for offset in range(7):
        # Midnight to midnight in local time (a day is 23 or 25 hours at a DST change).
        start = datetime.combine(today + timedelta(days=offset), datetime.min.time()).astimezone()
        end = datetime.combine(today + timedelta(days=offset + 1),
                               datetime.min.time()).astimezone()
        lo = db.iso(start) if offset else "0000"
        n = q("SELECT count(*) FROM items i WHERE fsrs_state IS NOT NULL AND suspended=0 "
              "AND due_at >= ? AND due_at < ? AND NOT (i.kind='vocab' AND i.ref_id IN "
              "(SELECT id FROM vocab WHERE known=1 OR kind='letter' "
              "UNION SELECT member FROM card_links))", lo, db.iso(end))
        forecast.append(((today + timedelta(days=offset)).strftime("%a"), n))
    points = []
    for gid, title, due in conn.execute(
            "SELECT i.id, g.title, i.due_at FROM items i JOIN grammar_points g ON g.id=i.ref_id "
            "WHERE i.kind='grammar' AND i.fsrs_state IS NOT NULL ORDER BY g.ord"):
        results = [r[0] for r in conn.execute(
            f"SELECT result FROM reviews WHERE item_id=? AND result IN {GRADED}", (gid,))]
        acc = (sum(r in ("correct", "variant") for r in results) / len(results)
               if results else None)
        points.append(PointStats(title, len(results), acc, due))
    return Summary(
        words=q("SELECT count(*) FROM study_vocab WHERE kind != 'letter'"),
        known=q("SELECT count(*) FROM study_vocab WHERE known=1"),
        # Letters are practised in the alphabet window, never in timed lessons.
        learning=q("SELECT count(DISTINCT i.ref_id) FROM items i JOIN study_vocab v ON "
                   "v.id=i.ref_id WHERE i.kind='vocab' AND i.fsrs_state IS NOT NULL "
                   "AND v.kind != 'letter'"),
        grammar_started=q("SELECT count(*) FROM items WHERE kind='grammar' "
                          "AND fsrs_state IS NOT NULL"),
        grammar_total=q("SELECT count(*) FROM items WHERE kind='grammar' AND suspended=0"),
        reviews_today=q("SELECT count(*) FROM reviews WHERE answered_at >= ?",
                        db.iso(datetime.combine(today, datetime.min.time()).astimezone())),
        reviews_week=len(graded_week), accuracy_week=accuracy, streak=streak,
        forecast=forecast, points=points, skills=skills(conn, week_ago))


def new_words(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Words exercises glossed as new that aren't in the word list yet."""
    have = {r[0] for r in conn.execute("SELECT key FROM vocab")}
    found: dict[str, str] = {}
    for (payload,) in conn.execute("SELECT payload FROM exercises WHERE status IN "
                                   "('ready','used')"):
        for w in json.loads(payload).get("new_words", []):
            key = textnorm.normalize_answer(w.get("hu", ""))
            if key and key not in have and key not in found:
                found[key] = w.get("en", "")
    return sorted((k, v) for k, v in found.items())


ADDED_DECK = "Your added words"
ADDED_NOTETYPE = "Added word"


def added_note_id(hu: str) -> int:
    """An added word's note id: negative (no Anki note has one) and stable, apart from
    DAHungarianTutor's deck's and the courses' (they hash other names)."""
    digest = hashlib.sha1(f"{ADDED_DECK}\0{hu}".encode()).hexdigest()
    return -int(digest[:13], 16) - 1


def add_words(conn: sqlite3.Connection, words: list[tuple[str, str]],
              source: str = "glossed in a DAHungarianTutor exercise") -> int:
    """Add glossed words to the word list, in a deck of their own (ADDED_DECK), unless
    you have the word already in any deck. Each gets a note of its own, as a course's
    word list does: every import rebuilds the words from the notes, and would remove
    one without any."""
    stamp = db.iso(db.now())
    top = conn.execute("SELECT coalesce(max(intro_order), 0) FROM vocab").fetchone()[0]
    added = 0
    with db.transaction(conn):
        for i, (hu, en) in enumerate(words, 1):
            key = textnorm.normalize_answer(hu)
            if conn.execute("SELECT 1 FROM vocab WHERE key=?", (key,)).fetchone():
                continue
            vid = conn.execute(
                "INSERT INTO vocab(deck, key, hu, en, meanings, kind, intro_order, choice, "
                "created_at, updated_at) VALUES(?, ?, ?, ?, ?, 'word', ?, ?, ?, ?)",
                (ADDED_DECK, key, hu, en, db.dumps([en]), top + i,
                 db.dumps({"definition": source}), stamp,
                 stamp)).lastrowid
            conn.execute(
                "INSERT OR IGNORE INTO vocab_sources(vocab_id, origin, anki_note_id, deck, "
                "notetype, fields, hu, en, imported_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (vid, ADDED_DECK, added_note_id(hu), ADDED_DECK, ADDED_NOTETYPE,
                 db.dumps({"Hungarian": hu, "English": en}), hu, en, stamp))
            for direction in ("hu_en", "en_hu"):
                conn.execute("INSERT INTO items(kind, ref_id, direction) VALUES('vocab', ?, ?)",
                             (vid, direction))
            added += 1
    return added
