# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One sound when the learner first needs it.

The first new card whose Hungarian has a spelling English readers get wrong (sz, s, cs,
gy, ...) says how it sounds, and underlines it. Where it is easily mistaken for another
already met (s and sz), it names that word, and Ctrl+Space plays it beside this one.
Which spellings have been met, and in which word, is kept in the state table."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable

from . import db

STATE = "sounds_met"
MAX_NOTES = 2               # on one card; the rest come with later words

# spelling, how it sounds (plain words), the spelling it is easily mistaken for
SOUNDS: list[tuple[str, str, str]] = [
    ("dzs", "dzs sounds like the j in 'jam'", ""),
    ("sz", "sz sounds like the s in 'see'", "s"),
    ("zs", "zs sounds like the s in 'measure'", ""),
    ("cs", "cs sounds like the ch in 'church'", "c"),
    ("gy", "gy is a soft d with the middle of your tongue against the roof of your mouth", ""),
    ("ny", "ny sounds like the ny in 'canyon'", ""),
    ("ty", "ty is a soft t with the middle of your tongue against the roof of your mouth", ""),
    ("ly", "ly sounds like the y in 'yes', the same as j", ""),
    ("dz", "dz sounds like the ds in 'adds'", ""),
    ("s", "s sounds like the sh in 'shop'", "sz"),
    ("c", "c sounds like the ts in 'cats'", "cs"),
    ("j", "j sounds like the y in 'yes'", ""),
    ("á", "á is a long, open 'ah', as in 'father'", "a"),
    ("a", "a is short and rounded, like the o in British 'hot'", "á"),
    ("é", "é is a long 'ay', as in 'they', without the y at the end", ""),
    ("ö", "ö is like the e in 'her' said with rounded lips", ""),
    ("ő", "ő is ö held longer", "ö"),
    ("ü", "ü is like 'ee' said with rounded lips", ""),
    ("ű", "ű is ü held longer", "ü"),
]
_BY_SPELLING = {s: (how, like) for s, how, like in SOUNDS}
# A doubled multi-letter consonant repeats just its first character (ssz in
# dzsessz is a long sz). Match those before looking for a single s or c.
_DOUBLED = {s[0] + s: s for s in _BY_SPELLING if len(s) > 1}
_PATTERN = re.compile("|".join([*_DOUBLED, *_BY_SPELLING]), re.IGNORECASE)


def first_occurrences(hu: str) -> dict[str, tuple[int, int]]:
    """Where to underline each sound, keeping multi-letter spellings together."""
    spans = {}
    for match in _PATTERN.finditer(hu):
        spelling = match.group().lower()
        spans.setdefault(_DOUBLED.get(spelling, spelling), match.span())
    return spans


def spellings(hu: str) -> list[str]:
    """The SOUNDS spellings in a word, in order, each once (longest first: sz is not s)."""
    return list(first_occurrences(hu))


def met(conn: sqlite3.Connection) -> dict[str, str]:
    """Spelling -> the Hungarian of the first card that taught it."""
    try:
        value = json.loads(db.get_state(conn, STATE, "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def new_ones(conn: sqlite3.Connection, hu: str) -> list[str]:
    known = met(conn)
    return [s for s in spellings(hu) if s not in known][:MAX_NOTES]


def notes(conn: sqlite3.Connection, hu: str,
          recording: Callable[[str], list[str]] | None = None) -> tuple[list[str], list[str]]:
    """Sound notes and one recording to compare, if both words can be played."""
    known = met(conn)
    lines, compare = [], []
    for s in new_ones(conn, hu):
        how, like = _BY_SPELLING[s]
        line = f"Sound: {how}."
        if like and like in known:
            line = f"Sound: {how}. Compare {like} in {known[like]}"
            if not line.endswith((".", "!", "?")):
                line += "."
            if recording and not compare:
                compare = recording(known[like])[:1]
                if compare:
                    line += " Press Ctrl+Space to hear it, then again to hear this word."
        lines.append(line)
    return lines, compare


def mark(conn: sqlite3.Connection, hu: str) -> None:
    """The card's new spellings are met now (as the card shows them: MAX_NOTES)."""
    known = met(conn)
    for s in new_ones(conn, hu):
        known[s] = hu
    db.set_state(conn, STATE, json.dumps(known, ensure_ascii=False))
