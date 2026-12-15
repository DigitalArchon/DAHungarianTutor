# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Snooze debt (design doc §3.3).

Each snooze adds that lesson to the debt; Do Not Disturb and a silence add a
placeholder for one held back. The next lesson to pop up is taken from the debt
first. Nothing is dropped: a silence of half a day is caught up on afterwards, and
the tray's badge says how many there are. Kept in the state table, so it survives
a restart.
"""

from __future__ import annotations

import json
import sqlite3

from . import db

KEY = "debt"


def load(conn: sqlite3.Connection, pending: str | None = None) -> list[dict]:
    """An import may still hold the write lock. Use the latest unsaved queue then."""
    try:
        value = json.loads(pending if pending is not None else db.get_state(conn, KEY, "[]"))
    except ValueError:
        return []
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def append(entries: list[dict], item_id: int | None, new: bool,
           exercise: int | None = None, phrase: int | None = None) -> None:
    """`phrase`: a useful phrase (a vocab id), which comes back as itself."""
    # The same lesson snoozed twice is one debt, not two.
    if item_id is None or not any(e.get("item") == item_id for e in entries):
        entry = {"item": item_id, "new": bool(new)}
        if exercise is not None:
            entry["exercise"] = exercise
        if phrase is not None:
            entry["phrase"] = phrase
        entries.append(entry)


def save(conn: sqlite3.Connection, entries: list[dict]) -> None:
    db.set_state(conn, KEY, db.dumps(entries))


def add(conn: sqlite3.Connection, item_id: int | None, new: bool,
        exercise: int | None = None, phrase: int | None = None) -> int:
    """`phrase`: a useful phrase (a vocab id), which comes back as itself."""
    entries = load(conn)
    append(entries, item_id, new, exercise, phrase)
    save(conn, entries)
    return len(entries)


def pop(conn: sqlite3.Connection) -> dict | None:
    entries = load(conn)
    if not entries:
        return None
    first, rest = entries[0], entries[1:]
    save(conn, rest)
    return first


def count(conn: sqlite3.Connection) -> int:
    return len(load(conn))
