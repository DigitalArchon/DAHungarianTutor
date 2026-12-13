# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Drills for forms missed again and again (design doc §5.1, `form` items).

When the same word + form (ló -> lovat) has been missed MISSES_FOR_DRILL times in
grammar clozes, it gets an item of its own, with its own FSRS schedule, drilled
in the sentence it was missed in.
"""

from __future__ import annotations

import json
import sqlite3

from .. import db, srs

MISSES_FOR_DRILL = 2


def note_miss(conn: sqlite3.Connection, exercise_id: int, now=None) -> int | None:
    """After a wrong or accent-only cloze answer: make a drill if this form keeps being
    missed. Returns the new item's id, or None."""
    e = conn.execute("SELECT e.type, e.payload, g.key FROM exercises e JOIN items i "
                     "ON i.id=e.item_id JOIN grammar_points g ON g.id=i.ref_id WHERE e.id=?",
                     (exercise_id,)).fetchone()
    if e is None or e["type"] not in ("cloze_suffix", "cloze_verb"):
        return None
    p = json.loads(e["payload"])
    base, form = p.get("base_form", ""), (p.get("accepted_answers") or [""])[0]
    if not base or not form:
        return None
    # Gap-fill misses of this very form; a listening miss is a hearing slip.
    misses = conn.execute(
        "SELECT count(*) FROM reviews r JOIN exercises x ON x.id=r.exercise_id "
        "WHERE r.result IN ('wrong','accent') AND r.mode != 'listen' "
        "AND x.type IN ('cloze_suffix','cloze_verb') "
        "AND json_extract(x.payload, '$.base_form')=? "
        "AND json_extract(x.payload, '$.accepted_answers[0]')=?", (base, form)).fetchone()[0]
    if misses < MISSES_FOR_DRILL:
        return None
    return schedule(conn, e["key"], base, p.get("prompt_hu", ""), p.get("prompt_en", ""),
                    p["accepted_answers"], now)


def schedule(conn: sqlite3.Connection, point: str, base: str, hu: str, en: str,
             accepted: list[str], now=None) -> int | None:
    """One review card per point, verb or noun, and target form."""
    form = accepted[0]
    if conn.execute("SELECT 1 FROM forms WHERE grammar_key=? AND base=? AND form=?",
                    (point, base, form)).fetchone():
        return None
    now = now or db.now()      # the lesson's time: a drill is due from the miss
    form_id = conn.execute(
        "INSERT INTO forms(grammar_key, base, form, prompt_hu, prompt_en, accepted, created_at) "
        "VALUES(?, ?, ?, ?, ?, ?, ?)",
        (point, base, form, hu, en, db.dumps(accepted), db.iso(now))).lastrowid
    card = srs.introduce(now)
    return conn.execute(
        "INSERT INTO items(kind, ref_id, direction, fsrs_state, due_at, introduced_at) "
        "VALUES('form', ?, '', ?, ?, ?)",
        (form_id, card.to_json(), db.iso(card.due), db.iso(now))).lastrowid
