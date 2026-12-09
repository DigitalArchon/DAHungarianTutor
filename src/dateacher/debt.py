# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Snooze debt (design doc §3.3).

Each snooze adds that lesson to the debt; Do Not Disturb adds a placeholder
for one held back. The next lesson to pop up is taken from the debt first.
Above the cap, the oldest is dropped quietly: debt nags, it never becomes a
wall. Kept in the state table, so it survives a restart.
"""

from __future__ import annotations

import json
import sqlite3

from . import db

KEY = "debt"


def load(conn: sqlite3.Connection) -> list[dict]:
    try:
        value = json.loads(db.get_state(conn, KEY, "[]"))
    except ValueError:
        return []
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def save(conn: sqlite3.Connection, entries: list[dict]) -> None:
    db.set_state(conn, KEY, db.dumps(entries))


def add(conn: sqlite3.Connection, item_id: int | None, new: bool, cap: int,
        exercise: int | None = None, phrase: int | None = None) -> int:
    """`phrase`: a useful phrase (a vocab id), which comes back as itself."""
    entries = load(conn)
    # The same lesson snoozed twice is one debt, not two.
    if item_id is None or not any(e.get("item") == item_id for e in entries):
        entry = {"item": item_id, "new": bool(new)}
        if exercise is not None:
            entry["exercise"] = exercise
        if phrase is not None:
            entry["phrase"] = phrase
        entries.append(entry)
    entries = entries[-cap:] if cap > 0 else []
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
