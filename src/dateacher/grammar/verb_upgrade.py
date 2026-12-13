# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Upgrade the trainer's B4 cards without changing other sources' drills."""
from __future__ import annotations

import json
import sqlite3

from .. import db
from .verb_practice import STATE, review_prompts
from .verbs import forms, read_forms


def update_drills(conn: sqlite3.Connection) -> None:
    # Called inside the database upgrade transaction, after the profile backup.
    saved = db.get_state(conn, STATE)
    if not saved and not conn.execute("SELECT 1 FROM forms LIMIT 1").fetchone():
        return
    old = read_forms("verb_endings_b4.tsv")
    current = {(f.point, f.base, f.word): f for f in forms()}
    updated = retired = 0
    for f in old:
        # A grammar exercise can independently schedule the very same word.
        key = (f.point, f.base, f.word)
        row = conn.execute(
            "SELECT id FROM forms WHERE grammar_key=? AND base=? AND form=? "
            "AND prompt_hu=? AND prompt_en=? AND accepted=?",
            (*key, *review_prompts(f), db.dumps(list(f.words)))).fetchone()
        if row is None:
            continue
        if f.base == "felel":
            retired += conn.execute(
                "UPDATE items SET suspended=1 WHERE kind='form' AND ref_id=? AND suspended=0",
                (row[0],)).rowcount
        elif key in current:
            # Other cards may still use the old recording. Only unlink it here.
            updated += conn.execute(
                "UPDATE forms SET prompt_hu=?, prompt_en=?, audio=NULL WHERE id=?",
                (*review_prompts(current[key]), row[0])).rowcount

    # Retain actual scores, recall history and dates. Only an outstanding miss
    # would require the learner to type a word the trainer can no longer ask.
    cleared = False
    if saved:
        # Leave damaged practice state alone. It mustn't block opening the app.
        try:
            data = json.loads(saved)
            records = data.get("records", {})
            for f in old:
                if f.base == "felel":
                    trouble = records.get(f.skill, {}).get("trouble", {})
                    if isinstance(trouble, dict) and f.base in trouble:
                        del trouble[f.base]
                        cleared = True
        except (ValueError, AttributeError):
            cleared = False
        if cleared:
            db.set_state(conn, STATE, db.dumps(data))

    changes = []
    if updated:
        changes.append("Updated the examples on saved verb cards.")
    if retired:
        changes.append("Paused the old felel cards in regular lessons.")
    if cleared:
        changes.append("Cleared outstanding mistakes on felel, which has left the trainer.")
    if changes:
        db.set_state(conn, db.VERB_NOTE, " ".join(changes))
