# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A useful phrase (design doc §4): one comes by itself in the first lesson after the
morning time, and another whenever the learner asks (tray menu › Learn a useful
phrase). Not graded: a phrase to try on a real person. One marked Known doesn't come
again."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from . import db
from .trigger import parse_hours

MAX_WORDS = 6


def today(now: datetime) -> str:
    return now.astimezone().date().isoformat()


def due(conn: sqlite3.Connection, now: datetime, morning: str) -> bool:
    """Today's phrase is still to come (and there is one: else "owed" would count it)."""
    start, _ = parse_hours(f"{morning}-{morning}")
    local = now.astimezone()
    return (db.get_state(conn, "phrase_day") != today(now)
            and local.time().replace(tzinfo=None) >= start
            and _first(conn, set()) is not None)


def _first(conn: sqlite3.Connection, shown: set[int]) -> int | None:
    best = None
    for vid, hu, audio in conn.execute(
            "SELECT id, hu, audio FROM study_vocab WHERE kind='phrase' AND known=0 "
            "ORDER BY intro_order"):
        if vid in shown or len(hu.split()) > MAX_WORDS:
            continue
        if json.loads(audio):
            return vid                       # the first with a recording
        best = best or vid
    return best


def pick(conn: sqlite3.Connection) -> int | None:
    """The next phrase not shown yet; once every one has been, they come round again."""
    shown = set(json.loads(db.get_state(conn, "phrases_shown", "[]")))
    return _first(conn, shown) or _first(conn, set())


def choose(conn: sqlite3.Connection, now: datetime) -> int | None:
    """The next phrase, counted as shown and as the day's: the morning's doesn't come as
    well once one has been asked for."""
    vid = pick(conn)
    if vid is None:
        return None
    shown = json.loads(db.get_state(conn, "phrases_shown", "[]"))
    if vid in shown:
        shown = []                           # every one shown: a new round starts
    db.set_state(conn, "phrases_shown", db.dumps(shown + [vid]))
    db.set_state(conn, "phrase_day", today(now))
    return vid
