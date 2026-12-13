# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The FSI Hungarian Basic Course's words and basic sentences with their recordings,
built in (resources/fsi.jsonl and resources/fsi_audio/, made by tools/build_fsi.py).

The course is a work of the US government's Foreign Service Institute, so in the
public domain, and its sentences make lessons of their own. Items that sound dated in
today's Hungarian are left out when it is built.

Installed like DATeacher's own deck: as the FSI Anki deck's own notes (the same ids,
fields and recording names), so importing that deck as well changes nothing, with
DATeacher's fixes for them laid over (addons.apply_fixes). A new version installs
itself (state fsi_version), on the factory's worker, and retires the items it no longer
has as DATeacher's deck does (deck.retire). Which notes were the built-in ones is kept
(state fsi_notes): the FSI Anki deck imported from a file has the same ids, and its
other items are yours.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from importlib import resources
from pathlib import Path

from . import corrections, db, deck, paths

DECK = "Hungarian FSI I Vocab and Basic Sentences"
NOTETYPE = "Basic Audio"


def data_file() -> Path:
    return Path(__file__).parent / "resources" / "fsi.jsonl"


def audio_dir() -> Path:
    return Path(__file__).parent / "resources" / "fsi_audio"


# -- the published FSI deck: refused as an import (it is built in, with corrections) -----

def _original() -> dict:
    """resources/fsi_original.json (tools/build_fsi.py): the published deck's file hash,
    and each of its notes' id with a hash of its fields."""
    try:
        text = resources.files("dateacher.resources").joinpath(
            "fsi_original.json").read_text("utf-8")
    except FileNotFoundError:
        return {}
    return json.loads(text)


def note_hash(fields: dict) -> str:
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True)
                          .encode()).hexdigest()[:16]


def is_original(notes: list) -> bool:
    """These notes are the published FSI deck's, unchanged (all of it, or a part): the
    course DAHungarianTutor already has, corrected. One changed or added note makes them
    a deck of someone's own, imported apart like any other."""
    known = _original().get("notes", {})
    return bool(notes) and all(known.get(str(n.note_id)) == note_hash(n.fields)
                               for n in notes)


def is_original_file(path: Path) -> bool:
    """The published FSI deck's own file, byte for byte."""
    want = _original().get("apkg_sha256")
    if not want:
        return False
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest() == want


REFUSED = ("This is the FSI course, which DAHungarianTutor already includes, corrected: "
           "importing it would only give you its words twice, so it wasn't imported.")


def load() -> tuple[dict, list[dict]]:
    path = data_file()
    if not path.exists():
        return {}, []
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return (rows[0], rows[1:]) if rows and "deck" in rows[0] else ({}, rows)


def needs_install(conn: sqlite3.Connection) -> bool:
    # Asked at every step of the background work, all day: the first line only (the
    # version), not the whole file.
    head = deck.first_line(data_file())
    return bool(head) and db.get_state(conn, "fsi_version") != head.get("version", "")


class _Media:
    bundled = True
    MAX = 2_000_000

    def media_bytes(self, name: str) -> bytes | None:
        path = audio_dir() / name
        if "/" in name or not path.is_file() or path.stat().st_size > self.MAX:
            return None
        return path.read_bytes()


def _keys(rows: list[dict]) -> list[tuple[dict, str]]:
    """(row, its word's key) for each item."""
    from .anki.mapping import candidate_from_note
    out = []
    for r, n in zip(rows, notes(rows), strict=True):
        c = candidate_from_note(n)
        if c:
            out.append((r, c.key))
    return out


def card_id(note_id: int) -> str:
    """An FSI item's card in our deck (deck_cards), when it has one."""
    return f"fsi-{note_id}"


def notes(rows: list[dict]) -> list:
    from .anki.model import Card, Note
    return [Note(note_id=r["id"], notetype=NOTETYPE, fields=dict(r["fields"]), tags=[],
                 cards=[Card(r["id"], 0, DECK, 0, 0, 0, 0)]) for r in rows]


def install(conn: sqlite3.Connection) -> int:
    """Put the built-in course in. Returns how many items."""
    from .anki import importer
    head, rows = load()
    if not rows:
        return 0
    batch = notes(rows)
    shipped = {n.note_id for n in batch}
    before = db.get_state(conn, "fsi_notes")
    was: set[int] = set(json.loads(before)) if before else set()
    if not before and db.get_state(conn, "fsi_version"):
        # Installed before the list was kept: take the deck's notes as the built-in ones.
        was = {nid for (nid,) in conn.execute(
            "SELECT anki_note_id FROM vocab_sources WHERE origin=?", (DECK,))}
    retired = deck.retire(conn, DECK, was - shipped)
    # An item whose Hungarian is misspelt joins the word it is ("joins": a spelling link,
    # as a correction makes one), before the import that makes the words.
    with db.transaction(conn):
        conn.executemany("INSERT OR REPLACE INTO vocab_aliases(key, target, hu) VALUES(?, ?, ?)",
                         [(key, r["joins"]["target"], r["joins"]["hu"])
                          for r, key in _keys(rows) if r.get("joins")])
    importer.import_notes(conn, batch, _Media(), paths.media_dir(), builtin=True)
    paths.flush_folder(paths.media_dir())      # its recordings, before it's recorded as in
    with db.transaction(conn):
        deck.suspend_retired(conn, retired)
        # Its items' corrected content ("card"), kept and laid over now as every later
        # import will (our own card for the same word wins: deck.overlay).
        conn.execute("DELETE FROM deck_cards WHERE card LIKE 'fsi-%'")
        for r in rows:
            if not r.get("card"):
                continue
            word = conn.execute(
                "SELECT v.* FROM vocab_sources s JOIN vocab v ON v.id=s.vocab_id "
                "WHERE s.origin=? AND s.anki_note_id=?", (DECK, r["id"])).fetchone()
            if word is None:
                continue
            conn.execute("INSERT OR IGNORE INTO deck_cards(key, card, fields, version) "
                         "VALUES(?, ?, ?, ?)", (word["key"], card_id(r["id"]),
                                                db.dumps(r["card"]), head.get("version", "")))
            corrections.refresh(conn, db.OUR_DECK, word["key"])
        db.set_state(conn, "fsi_notes", db.dumps(sorted(shipped)))
        db.set_state(conn, "fsi_version", head.get("version", ""))
    return len(batch)
