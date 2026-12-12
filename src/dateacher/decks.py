# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The decks in the word list: ours (what comes with DAHungarianTutor: its own cards and
the FSI course) and each one you imported, every one apart. A deck you imported can be
removed again; ours can't."""

from __future__ import annotations

import json
import sqlite3

from . import addons, db, shared


def listed(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    """(deck, how many words), ours first, then the rest by name."""
    rows = conn.execute("SELECT deck, count(*) FROM vocab GROUP BY deck").fetchall()
    return sorted(((d, n) for d, n in rows), key=lambda r: (r[0] != db.OUR_DECK, r[0].casefold()))


def studied(conn: sqlite3.Connection, deck: str) -> int:
    """How many of a deck's words have something of yours on them (history or Known)."""
    return conn.execute(
        "SELECT count(*) FROM vocab v WHERE v.deck=? AND (v.known=1 OR EXISTS ("
        "SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id "
        "AND i.fsrs_state IS NOT NULL))", (deck,)).fetchone()[0]


def remove(conn: sqlite3.Connection, deck: str) -> int:
    """Take a deck you imported out of the word list, with its words' history, Known
    marks, corrections and flags (the caller backs the word list up first). An add-on's
    file is no longer counted as imported, so importing it again brings it back. Ours
    can't be removed. Returns how many words went."""
    if deck == db.OUR_DECK:
        raise ValueError("DAHungarianTutor's own deck can't be removed")
    ids = [r[0] for r in conn.execute("SELECT id FROM vocab WHERE deck=?", (deck,))]
    with db.transaction(conn):
        shared.before_removal(conn, deck)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            conn.execute(f"DELETE FROM items WHERE kind='vocab' AND ref_id IN ({marks})",
                         chunk)                                    # and their reviews
            conn.execute(f"DELETE FROM explanations WHERE key IN ({marks})",
                         [f"vocab:{v}" for v in chunk])
        conn.execute("DELETE FROM vocab WHERE deck=?", (deck,))   # its sources and flags
        conn.execute("DELETE FROM vocab_overrides WHERE deck=?", (deck,))
        shared.rebuild(conn)
        addon = addons.for_deck(deck)
        if addon is not None:
            files = addons.imported_files(conn)
            for records in files.values():
                records.pop(addon.id, None)
            db.set_state(conn, "addons_files",
                         json.dumps({p: r for p, r in files.items() if r}, ensure_ascii=False))
    return len(ids)
