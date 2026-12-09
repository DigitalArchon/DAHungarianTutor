# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Corrections to words: yours, or an AI review's you approved.

A correction is kept apart from the imported data (vocab_overrides, by the word's
deck and key: the same word in another deck is another card) and laid over it: on the
word now, and again after every re-import, which rebuilds the word from its deck.
Undoing a correction gives the deck's version back.

Answers the AI grader accepted (extra_meanings, extra_hu_variants) are kept in the
same row, so they last across re-imports and are never paid for twice. Hungarian
ones join the word's other forms; English ones count as right answers but are
never shown as its meanings (the grader lets typos pass: grader_meanings).
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable

from . import db

FIELDS = ("hu", "en", "meanings", "examples", "note")
EXTRAS = {"extra_meanings": "meanings", "extra_hu_variants": "hu_variants"}


def get(conn: sqlite3.Connection, deck: str, key: str) -> dict | None:
    row = conn.execute("SELECT fields, source FROM vocab_overrides WHERE deck=? AND key=?",
                       (deck, key)).fetchone()
    return {"fields": json.loads(row[0]), "source": row[1]} if row else None


def corrected(found: dict | None) -> list[str]:
    """The fields a stored row corrects (not counting accepted answers)."""
    return [k for k in (found or {}).get("fields", {}) if k in FIELDS]


def _with_extras(current: list[str], extra: list[str]) -> list[str]:
    seen = {c.casefold() for c in current}
    return current + [x for x in extra if x.casefold() not in seen]


def overlay(conn: sqlite3.Connection, deck: str, key: str, values: dict,
            over: Callable[[dict], dict] | None = None) -> dict:
    """The importer's values for a word with any correction laid over them.
    `values` holds JSON text for meanings, hu_variants and examples, as the vocab
    table does.

    `over`, when given, lays a better source over the values (DATeacher's own deck):
    above an AI review's correction, below yours. A review's meanings still count as
    right answers under it."""
    found = get(conn, deck, key)
    fields = found["fields"] if found else {}
    if over is None:
        out = _lay(values, fields)
    elif found and found["source"] == "user":
        out = _lay(over(dict(values)), fields)
    else:
        out = over(_lay(values, fields))
        if fields.get("meanings") and "meanings" in out:
            out["meanings"] = db.dumps(_with_extras(json.loads(out["meanings"]),
                                                    fields["meanings"]))
    if fields.get("extra_hu_variants") and "hu_variants" in out:
        out["hu_variants"] = db.dumps(_with_extras(json.loads(out["hu_variants"]),
                                                   fields["extra_hu_variants"]))
    return out


def grader_meanings(conn: sqlite3.Connection, deck: str, key: str) -> list[str]:
    """English answers the AI grader accepted for a word: right answers next time, but
    not meanings to show (it lets a typo like "hosptial" pass)."""
    found = get(conn, deck, key)
    return list(found["fields"].get("extra_meanings", [])) if found else []


def _lay(values: dict, fields: dict) -> dict:
    out = dict(values)
    for name, value in fields.items():
        if name in ("meanings", "examples"):
            out[name] = db.dumps(value)
        elif name in FIELDS:
            out[name] = value
    return out


def _store(conn: sqlite3.Connection, deck: str, key: str, fields: dict, source: str) -> None:
    stamp = db.iso(db.now())
    conn.execute(
        "INSERT INTO vocab_overrides(deck, key, fields, source, created_at, updated_at) "
        "VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(deck, key) DO UPDATE SET fields=excluded.fields, "
        "source=excluded.source, updated_at=excluded.updated_at",
        (deck, key, db.dumps(fields), source, stamp, stamp))


def accept_answer(conn: sqlite3.Connection, vocab_id: int, answer: str,
                  english: bool) -> None:
    """The AI grader accepted an answer no list had: keep it, now and after re-imports.
    A Hungarian one joins the word's forms (the grader's worker has spell-checked it);
    an English one is kept apart from the meanings shown (grader_meanings)."""
    column = "meanings" if english else "hu_variants"
    row = conn.execute(f"SELECT deck, key, {column} FROM vocab WHERE id=?",
                       (vocab_id,)).fetchone()
    values = json.loads(row[column])
    found = get(conn, row["deck"], row["key"])
    fields = dict(found["fields"]) if found else {}
    kept = fields.get("extra_" + column, [])
    if answer.casefold() in {v.casefold() for v in values + kept}:
        return
    fields["extra_" + column] = kept + [answer]
    _store(conn, row["deck"], row["key"], fields, found["source"] if found else "grader")
    if not english:
        conn.execute("UPDATE vocab SET hu_variants=?, updated_at=? WHERE id=?",
                     (db.dumps(values + [answer]), db.iso(db.now()), vocab_id))


def _apply_now(conn: sqlite3.Connection, vocab_id: int, fields: dict) -> None:
    sets, args = [], []
    for name, value in fields.items():
        if name not in FIELDS:
            continue
        sets.append(f"{name}=?")
        args.append(db.dumps(value) if name in ("meanings", "examples") else value)
    if sets:
        conn.execute(f"UPDATE vocab SET {', '.join(sets)}, updated_at=? WHERE id=?",
                     (*args, db.iso(db.now()), vocab_id))


def set_fields(conn: sqlite3.Connection, vocab_id: int, fields: dict, source: str) -> None:
    """Correct a word: now, and after every re-import."""
    fields = {k: v for k, v in fields.items() if k in FIELDS}
    if "en" in fields:
        # The gloss shown must also count as a right answer, and the one it replaces no
        # longer does (unless the answers are given too).
        old_en, old_meanings = conn.execute("SELECT en, meanings FROM vocab WHERE id=?",
                                            (vocab_id,)).fetchone()
        meanings = list(fields.get("meanings") or [
            m for m in json.loads(old_meanings)
            if m.casefold() != old_en.casefold() or m.casefold() == fields["en"].casefold()])
        if fields["en"] and fields["en"].casefold() not in {m.casefold() for m in meanings}:
            meanings.insert(0, fields["en"])
        fields["meanings"] = meanings
    deck, key = conn.execute("SELECT deck, key FROM vocab WHERE id=?", (vocab_id,)).fetchone()
    existing = get(conn, deck, key)
    mine = existing["fields"] if existing else {}
    if existing and existing["source"] == "user" and source != "user":
        # A review approved over your own correction leaves the word yours: it adds
        # what you didn't correct and changes nothing you did.
        merged, source = {**fields, **mine}, "user"
    else:
        merged = {**mine, **fields}
    _store(conn, deck, key, merged, source)
    # Laid over the word now as every import will (a review's fix under the deck's card),
    # so what shows doesn't change at the next import.
    refresh(conn, deck, key)
    _forget_explanation(conn, vocab_id)


def _forget_explanation(conn: sqlite3.Connection, vocab_id: int) -> None:
    # Imported here: explain needs lessons, which needs this module.
    from . import explain
    explain.forget(conn, f"vocab:{vocab_id}")


def undo(conn: sqlite3.Connection, vocab_id: int) -> bool:
    """Forget a word's correction. The decks' version returns: what the sources say
    is restored here for hu/en/meanings/note, with DATeacher's deck's card over it; a
    re-import restores the rest."""
    word = conn.execute("SELECT deck, key, kind FROM vocab WHERE id=?", (vocab_id,)).fetchone()
    found = get(conn, word["deck"], word["key"])
    if not corrected(found):
        return False
    # Answers the grader accepted stay; only the correction goes, with the spelling link
    # it made (a deck's misspelt word joined to this one).
    extras = {k: v for k, v in found["fields"].items() if k in EXTRAS}
    if extras:
        _store(conn, word["deck"], word["key"], extras, "grader")
    else:
        conn.execute("DELETE FROM vocab_overrides WHERE deck=? AND key=?",
                     (word["deck"], word["key"]))
    if found["fields"].get("hu"):
        conn.execute("DELETE FROM vocab_aliases WHERE target=? AND hu=?",
                     (word["key"], found["fields"]["hu"]))
    from .anki.mapping import split_meanings
    sources = conn.execute("SELECT hu, en FROM vocab_sources WHERE vocab_id=? ORDER BY id",
                           (vocab_id,)).fetchall()
    if sources:
        meanings = list(dict.fromkeys(
            m for s in sources for m in split_meanings(s["en"], phrase=word["kind"] == "phrase")))
        _apply_now(conn, vocab_id, {"hu": sources[0]["hu"], "en": sources[0]["en"],
                                    "meanings": meanings, "note": ""})
    refresh(conn, word["deck"], word["key"])   # our deck's card over them, as on import
    _forget_explanation(conn, vocab_id)
    return True


# -- findings files: corrections to apply (apply-corrections) -----------------------

SEVERITIES = ("wrong", "poor", "minor")


def _finding_word(conn: sqlite3.Connection, finding: dict) -> sqlite3.Row | None:
    """The word a finding is about: by its deck and key (the same in every profile; with
    no deck, ours first), or by its id in the profile it was made in."""
    if finding.get("key"):
        if finding.get("deck"):
            return conn.execute("SELECT * FROM vocab WHERE deck=? AND key=?",
                                (finding["deck"], finding["key"])).fetchone()
        return conn.execute("SELECT * FROM vocab WHERE key=? ORDER BY deck != ?, id",
                            (finding["key"], db.OUR_DECK)).fetchone()
    return conn.execute("SELECT * FROM vocab WHERE id=?", (finding.get("id"),)).fetchone()


def finding_fields(conn: sqlite3.Connection, finding: dict) -> dict:
    """What a finding changes, against the word as it is now."""
    v = _finding_word(conn, finding)
    if v is None:
        return {}                     # not a word of this profile
    fields: dict = {}
    if finding.get("hu") and finding["hu"] != v["hu"]:
        fields["hu"] = finding["hu"]
    if finding.get("en") and finding["en"] != v["en"]:
        fields["en"] = finding["en"]
    meanings = [m for m in finding.get("meanings", []) if m.strip()]
    if meanings and meanings != json.loads(v["meanings"]):
        fields["meanings"] = meanings
    if finding.get("examples"):
        examples = json.loads(v["examples"])
        changed = False
        for fix in finding["examples"]:
            i = fix.get("index", -1)
            new = {"hu": fix.get("hu", ""), "en": fix.get("en", "")}
            if 0 <= i < len(examples) and new["hu"] and examples[i] != new:
                examples[i] = new
                changed = True
        if changed:
            fields["examples"] = examples
    if finding.get("note") and finding["note"] != v["note"]:
        fields["note"] = finding["note"]
    return fields


def apply_findings(conn: sqlite3.Connection, findings: list[dict],
                   severities: tuple[str, ...] = SEVERITIES, dry_run: bool = False
                   ) -> list[tuple[int, dict]]:
    """Apply findings of the given severities. Returns (vocab id, fields) applied (or,
    with dry_run, that would be)."""
    chosen = []
    for f in findings:
        word = _finding_word(conn, f) if f.get("severity") in severities else None
        fields = finding_fields(conn, f) if word is not None else {}
        found = get(conn, word["deck"], word["key"]) if fields else None
        if found and found["source"] == "user":
            # What you corrected yourself stays yours: not counted as applied.
            fields = {k: v for k, v in fields.items() if k not in found["fields"]}
        if fields:
            chosen.append((word["id"], fields))
    if not dry_run:
        with db.transaction(conn):
            for vid, fields in chosen:
                set_fields(conn, vid, fields, "ai-review")
    return chosen


# -- moving corrections to another profile (export-corrections, apply-corrections) -----

def export_rows(conn: sqlite3.Connection) -> list[dict]:
    """Every correction (by deck and word key) and alias: they mean the same in any
    profile."""
    rows = [{"deck": d, "key": k, "fields": json.loads(f), "source": src}
            for d, k, f, src in conn.execute(
                "SELECT deck, key, fields, source FROM vocab_overrides ORDER BY deck, key")]
    rows += [{"alias": k, "target": t, "hu": hu} for k, t, hu in conn.execute(
        "SELECT key, target, hu FROM vocab_aliases ORDER BY key")]
    return rows


def store_rows(conn: sqlite3.Connection, rows: list[dict], dry_run: bool = False,
               deck: str = db.OUR_DECK) -> tuple[int, int, int]:
    """Corrections kept by deck and word key (exported from another profile, or a
    deck's fixes: `deck` for a row that names none): laid over the words here now, and
    over words imported later as they arrive. Your own corrections here win over an AI
    review's. Returns (corrections new or changed, of them on words here now, aliases
    new or changed)."""
    changed = present = aliases = 0
    with (contextlib.nullcontext() if dry_run else db.transaction(conn)):
        for row in rows:
            if "alias" in row:
                have = conn.execute("SELECT target, hu FROM vocab_aliases WHERE key=?",
                                    (row["alias"],)).fetchone()
                if have is None or tuple(have) != (row["target"], row["hu"]):
                    aliases += 1
                    if not dry_run:
                        conn.execute("INSERT OR REPLACE INTO vocab_aliases(key, target, hu) "
                                     "VALUES(?, ?, ?)", (row["alias"], row["target"], row["hu"]))
                continue
            here_deck, key, fields = row.get("deck", deck), row["key"], dict(row["fields"])
            existing = get(conn, here_deck, key)
            mine = existing["fields"] if existing else {}
            yours = bool(existing) and existing["source"] == "user"
            merged = {**fields, **mine} if yours and row["source"] != "user" else {**mine,
                                                                                **fields}
            for name in EXTRAS:
                if mine.get(name) or fields.get(name):
                    merged[name] = list(dict.fromkeys(mine.get(name, []) + fields.get(name, [])))
            source = "user" if yours else row["source"]
            if existing and (merged, source) == (mine, existing["source"]):
                continue
            changed += 1
            here = conn.execute("SELECT 1 FROM vocab WHERE deck=? AND key=?",
                                (here_deck, key)).fetchone()
            present += bool(here)
            if not dry_run:
                _store(conn, here_deck, key, merged, source)
                refresh(conn, here_deck, key)
    return changed, present, aliases


def refresh(conn: sqlite3.Connection, deck: str, key: str) -> bool:
    """Lay a word's correction (and, in our deck, its card) over it now, as the next
    import would."""
    from . import deck as ours
    row = conn.execute("SELECT * FROM vocab WHERE deck=? AND key=?", (deck, key)).fetchone()
    if row is None:
        return False
    over = ((lambda values: ours.overlay(conn, key, values)) if deck == db.OUR_DECK
            else None)
    v = overlay(conn, deck, key, dict(row), over=over)
    conn.execute("UPDATE vocab SET hu=?, en=?, meanings=?, hu_variants=?, note=?, examples=?, "
                 "updated_at=? WHERE id=?", (v["hu"], v["en"], v["meanings"], v["hu_variants"],
                                             v["note"], v["examples"], db.iso(db.now()),
                                             row["id"]))
    _forget_explanation(conn, row["id"])
    return True
