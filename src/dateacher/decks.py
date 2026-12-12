# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The decks in the word list: ours (what comes with DAHungarianTutor: its own cards and
the FSI course) and each one you imported, every one apart. A deck you imported can be
removed again; ours can't."""

from __future__ import annotations

import json
import sqlite3

from . import addons, db, paths, shared

# State: what the last retirement of add-ons took out, for the app to say once (JSON).
RETIRED_NOTE = "retired_addons_note"
RETIRED_FOR = "retired_addons_for"       # the built-in deck's version it was done for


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


def _replaced() -> list[addons.Addon]:
    """The retired add-ons the shipped deck says its own cards have made unneeded (its
    first line's "replaces": we wrote our own cards for their words): until it does,
    their decks stay, so no progress is lost before our cards for their words are in."""
    from . import deck
    head = deck.first_line(deck.cards_file())
    ids = set(head.get("replaces", []))
    return [a for a in addons.catalogue() if a.retired and a.id in ids]


def retire_due(conn: sqlite3.Connection) -> bool:
    """Whether retire_add_ons has work to look at: once for each version of our deck
    (asked at every step of the background work: a state read and the deck's first
    line, nothing more)."""
    from . import deck
    version = deck.first_line(deck.cards_file()).get("version", "")
    return (bool(version) and db.get_state(conn, "deck_version") == version
            and db.get_state(conn, RETIRED_FOR) != version and bool(_replaced()))


def retire_add_ons(conn: sqlite3.Connection) -> dict | None:
    """Take out the decks and course texts of the add-ons DAHungarianTutor's own cards
    have made unneeded (MagyarOK's deck, the verbs PDF), once our cards for their words
    are in.
    A word our deck also has keeps its progress (it is our card's already); a word only
    they had goes, with its history. The word list is copied aside first, and what went
    is kept in RETIRED_NOTE for the app to say once. Returns that, or None."""
    from . import deck
    version = deck.first_line(deck.cards_file()).get("version", "")
    gone = _replaced()
    names = {d for (d,) in conn.execute("SELECT DISTINCT deck FROM vocab")
             if any(a.has_deck(d) or (a.course and d == a.course) for a in gone)}
    retired = sorted({a.course for a in gone if a.course})
    marks = ",".join("?" * len(retired))
    found = conn.execute(f"SELECT id, course FROM texts WHERE course IN ({marks})",
                         retired).fetchall() if retired else []
    texts = [r[0] for r in found]
    courses = {r[1] for r in found}
    if not names and not texts:
        db.set_state(conn, RETIRED_FOR, version)
        return None
    # Lost: a word studied on a card of theirs that no other deck's copy keeps (a copy
    # that stays takes the card's progress over, shared.before_removal).
    name_marks = ",".join("?" * len(names))
    lost = sum(conn.execute(
        "SELECT count(*) FROM vocab v WHERE v.deck=? AND NOT EXISTS (SELECT 1 FROM "
        "card_links l WHERE l.member=v.id) AND NOT EXISTS (SELECT 1 FROM card_links l "
        f"JOIN vocab m ON m.id=l.member WHERE l.card=v.id AND m.deck NOT IN ({name_marks})) "
        "AND (v.known=1 OR EXISTS (SELECT 1 FROM items i "
        "WHERE i.kind='vocab' AND i.ref_id=v.id AND i.fsrs_state IS NOT NULL))",
        (name, *names)).fetchone()[0] for name in names)
    backup = db.backup(conn, paths.backups_dir() / "before-retired-add-ons", keep=1000)
    try:
        return _retire(conn, version, gone, names, texts, courses, lost, backup)
    except BaseException:
        # Not taken out (the database was busy: tried again later): no copy for it, or
        # every try would leave one, never rotated away.
        backup.unlink(missing_ok=True)
        raise


def _retire(conn, version, gone, names, texts, courses, lost, backup) -> dict:
    with db.transaction(conn):                   # all of it or none (remove's nest in it)
        words = sum(remove(conn, name) for name in sorted(names))
        if texts:
            text_marks = ",".join("?" * len(texts))
            for kind, table in (("sentence", "sentences"), ("question", "questions")):
                conn.execute(f"DELETE FROM items WHERE kind=? AND ref_id IN (SELECT id FROM "
                             f"{table} WHERE text_id IN ({text_marks}))", (kind, *texts))
            conn.execute(f"DELETE FROM texts WHERE id IN ({text_marks})", texts)
        files = addons.imported_files(conn)
        for records in files.values():
            for a in gone:
                records.pop(a.id, None)
        db.set_state(conn, "addons_files",
                     json.dumps({p: r for p, r in files.items() if r}, ensure_ascii=False))
        note = {"addons": [a.name for a in gone if any(
                    a.has_deck(n) or n == a.course for n in names) or a.course in courses],
                "words": words, "lost": lost, "texts": len(texts), "backup": str(backup)}
        db.set_state(conn, RETIRED_NOTE, json.dumps(note, ensure_ascii=False))
        db.set_state(conn, RETIRED_FOR, version)
    return note
