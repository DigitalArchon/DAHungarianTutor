# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""DATeacher's own deck (resources/deck.jsonl, CC BY-SA 4.0): the first steps, then
cards written for DATeacher from open sources (tools/build_deck.py: Wiktionary's
meanings, Tatoeba's sentences, an AI's notes, checked by the dictionary and a second
model).

`install` puts its cards in as notes of their own (stable negative ids, deck
"DATeacher"), so they merge with the same words from other decks and stay over every
re-import, and keeps each card's content (meaning, answers, forms, note, examples) in
deck_cards. That content is laid over the decks' version of the word at every import
(`overlay`, which the importer calls), under the learner's own corrections. A word's
recordings and pictures from other decks stay.

The factory installs the deck when the one shipped is new or changed (its version is
in its first line): a few seconds, on its worker. A card a newer version no longer has
(dropped, or renamed: a card's id comes from its headword) is retired: its word goes if
untouched, and is kept but no longer asked if studied (`retire`, which FSI uses too).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from . import corrections, db, paths

# Persistent import origin and note-ID hash prefix used by every existing profile.
DECK = "DATeacher"
NOTETYPE = "DATeacher deck"
CONTENT = ("hu", "en", "meanings", "pos", "forms", "note", "examples", "frame")


def cards_file() -> Path:
    return Path(__file__).parent / "resources" / "deck.jsonl"


def audio_dir() -> Path:
    """The deck's recordings (Wiktionary's, from Wikimedia Commons; credits in
    resources/deck_audio_credits.txt)."""
    return Path(__file__).parent / "resources" / "deck_audio"


def voices_dir() -> Path:
    """The computer voices made for the deck (tools/build_voices.py: MAI-Voice 2.1): its
    words without a person's recording, and its examples. Named tts-<voice>-<hash>.mp3,
    so they come after people's recordings (anki.mapping.is_tts)."""
    return Path(__file__).parent / "resources" / "deck_voices"


def pictures_dir() -> Path:
    """The deck's pictures (Noto Emoji drawings, Apache License 2.0; credits and licence
    in the folder)."""
    return Path(__file__).parent / "resources" / "deck_pictures"


def first_line(path: Path) -> dict:
    """A shipped .jsonl's header (its first line: deck, version, …), or {} if it has none
    or there is no file."""
    try:
        with path.open(encoding="utf-8") as f:
            head = json.loads(f.readline() or "{}")
    except (OSError, ValueError):
        return {}
    return head if isinstance(head, dict) and "deck" in head else {}


def load() -> tuple[dict, list[dict]]:
    """(the deck's header: version, licence, credits; its cards, in order)."""
    path = cards_file()
    if not path.exists():
        return {}, []
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return (rows[0], rows[1:]) if rows and "deck" in rows[0] else ({}, rows)


def note_id(card: str) -> int:
    """A card's note id: negative (no Anki note has one) and stable."""
    return -int(hashlib.sha1(f"{DECK}\0{card}".encode()).hexdigest()[:13], 16) - 1


def notes(cards: list[dict]) -> list:
    from .anki.model import Card, Note
    out = []
    for card in cards:
        nid = note_id(card["id"])
        fields = {"Hungarian": card["hu"], "English": card["en"]}
        if card.get("pos"):
            fields["Part of speech"] = card["pos"]
        if card.get("audio"):
            fields["Audio"] = "".join(f"[sound:{name}]" for name in card["audio"])
        if card.get("images"):
            fields["Picture"] = "".join(f'<img src="{name}">' for name in card["images"])
        out.append(Note(note_id=nid, notetype=NOTETYPE, fields=fields, tags=[],
                        cards=[Card(nid, 0, DECK, 0, 0, 0, 0)]))
    return out


_BY_NOTE: dict[tuple, dict[int, str]] = {}  # (files' stamps) -> {note id: card id}


def _cards_by_note() -> dict[int, str]:
    """note id -> card id, for our deck: its own cards, then the FSI course's (an FSI
    item's card is "fsi-<note id>"). Kept while the shipped files are unchanged."""
    from . import fsi
    stamp = []
    for path in (cards_file(), fsi.data_file()):
        try:
            stamp.append((str(path), path.stat().st_mtime_ns))
        except OSError:
            stamp.append((str(path), None))
    key = tuple(stamp)
    if key not in _BY_NOTE:
        _BY_NOTE.clear()
        by = {r["id"]: fsi.card_id(r["id"]) for r in fsi.load()[1] if r.get("card")}
        by.update({note_id(c["id"]): c["id"] for c in load()[1]})
        _BY_NOTE[key] = by
    return _BY_NOTE[key]


def overlay(conn: sqlite3.Connection, key: str, values: dict,
            note_ids: list[int] | None = None) -> dict:
    """The importer's values for a word with the deck's card laid over them. `values`
    holds JSON text for meanings and examples, as the vocab table does.

    The card is the one whose note the word is made of (`note_ids`: the word's notes;
    by default, the ones it has now), not one found by key: a later import can give a
    word a new key (vár, "castle" and "to wait", splits into vár and vár#verb), and
    the card must stay with its own meaning."""
    if note_ids is None:
        note_ids = [r[0] for r in conn.execute(
            "SELECT s.anki_note_id FROM vocab_sources s JOIN vocab v ON v.id=s.vocab_id "
            "WHERE v.deck=? AND v.key=?", (db.OUR_DECK, key))]
    by_note = _cards_by_note()
    row = None
    # Our own card first (its note id is negative), then an FSI item's.
    for nid in sorted(note_ids, key=lambda n: n >= 0):
        if nid in by_note:
            row = conn.execute("SELECT fields FROM deck_cards WHERE card=?",
                               (by_note[nid],)).fetchone()
            if row:
                break
    if not row:
        return values
    card = json.loads(row[0])
    out = dict(values)
    for name in ("hu", "en", "pos", "forms", "note"):
        if card.get(name):
            out[name] = card[name]
    for name in ("meanings", "examples"):
        if card.get(name):
            out[name] = db.dumps(card[name])
    return out


def needs_install(conn: sqlite3.Connection) -> bool:
    # Asked at every step of the background work, all day: the first line only (the
    # version), not the whole file.
    head = first_line(cards_file())
    return bool(head) and db.get_state(conn, "deck_version") != head.get("version", "")


class _DeckMedia:
    """The deck's own recordings and pictures, from the app's resources."""
    bundled = True
    MAX = 2_000_000

    def media_bytes(self, name: str) -> bytes | None:
        folder = (pictures_dir() if name.endswith(".png")
                  else voices_dir() if name.startswith("tts-") else audio_dir())
        path = folder / name
        if "/" in name or not path.is_file() or path.stat().st_size > self.MAX:
            return None
        return path.read_bytes()


def retire(conn: sqlite3.Connection, origin: str, gone: set[int]) -> list[int]:
    """Before a newer built-in deck goes in: the notes of the cards it no longer has
    are taken out, so the import that follows rebuilds their words without them and
    removes a word nothing else gives that has nothing of yours on it (history, Known,
    your correction, a flag). Returns the words those notes were on, for
    `suspend_retired` once the import is done."""
    if not gone:
        return []
    words: set[int] = set()
    with db.transaction(conn):
        for nid in gone:
            row = conn.execute("SELECT vocab_id FROM vocab_sources WHERE origin=? AND "
                               "anki_note_id=?", (origin, nid)).fetchone()
            if row:
                words.add(row[0])
                conn.execute("DELETE FROM vocab_sources WHERE origin=? AND anki_note_id=?",
                             (origin, nid))
    return sorted(words)


def suspend_retired(conn: sqlite3.Connection, words: list[int]) -> None:
    """Retired words the import kept without any note: studied, so kept with their
    history, but no longer asked. Call inside a transaction."""
    for vid in words:
        if not conn.execute("SELECT 1 FROM vocab_sources WHERE vocab_id=?", (vid,)).fetchone():
            conn.execute("UPDATE items SET suspended=1 WHERE kind='vocab' AND ref_id=?", (vid,))


def _with_recordings(examples: list[dict], stored: dict[str, str]) -> list[dict]:
    """The examples with their recordings (each "audio" a file of voices_dir) put in the
    media folder, as a word's are, and named as stored there; one that can't be read is
    left off (the example is still shown)."""
    from .anki.importer import store_media
    out = []
    for ex in examples:
        name = ex.get("audio")
        if name:
            if name not in stored:
                data = _DeckMedia().media_bytes(name)
                stored[name] = (store_media(paths.media_dir(), data, ".mp3", bundled=True)
                                if data else "")
            ex = {**ex, "audio": stored[name]} if stored[name] else {
                k: v for k, v in ex.items() if k != "audio"}
        out.append(ex)
    return out


def _unsure_names(cards: list[dict]) -> set[str]:
    """The media names (as stored: the file's sha1) of the word recordings the deck
    marks unsure ("audio_unsure": computer voices no person has checked yet)."""
    out = set()
    for card in cards:
        for name in card.get("audio_unsure", []):
            data = _DeckMedia().media_bytes(name)
            if data:
                out.add(hashlib.sha1(data).hexdigest() + Path(name).suffix.lower())
    return out


def install(conn: sqlite3.Connection) -> int:
    """Put the shipped deck in (see the module's notes). Returns how many cards."""
    from .anki import importer
    head, cards = load()
    if not cards:
        return 0
    batch = notes(cards)
    shipped = {n.note_id for n in batch}
    # Every negative id of the deck "DATeacher" is the built-in deck's own.
    retired = retire(conn, DECK, {nid for (nid,) in conn.execute(
        "SELECT anki_note_id FROM vocab_sources WHERE origin=? AND anki_note_id < 0", (DECK,))
        if nid not in shipped})
    importer.import_notes(conn, batch, _DeckMedia(), paths.media_dir(), builtin=True)
    installed = 0
    # The examples' recordings into the media folder first, outside the transaction: a
    # few thousand files, and the write lock is held only for the database's work.
    stored: dict[str, str] = {}               # a shipped recording -> its name in media
    for card in cards:
        _with_recordings(card.get("examples") or [], stored)
    unsure = _unsure_names(cards)
    # The copies were written without a flush each: on the disk now, before the deck is
    # recorded as in. (Cut short before this, the next start installs again, and a
    # copy that isn't whole is made again.)
    paths.flush_folder(paths.media_dir())
    with db.transaction(conn):
        suspend_retired(conn, retired)
        conn.execute("DELETE FROM deck_cards WHERE card NOT LIKE 'fsi-%'")   # FSI's: fsi.py
        conn.execute("DELETE FROM unsure_audio")
        conn.executemany("INSERT OR IGNORE INTO unsure_audio(name) VALUES(?)",
                         [(n,) for n in unsure])
        for card in cards:
            row = conn.execute(
                "SELECT v.* FROM vocab_sources s JOIN vocab v ON v.id=s.vocab_id "
                "WHERE s.origin=? AND s.anki_note_id=?", (DECK, note_id(card["id"]))).fetchone()
            if row is None:
                continue
            content = {k: card.get(k) for k in CONTENT}
            content["examples"] = _with_recordings(card.get("examples") or [], stored)
            conn.execute("INSERT OR REPLACE INTO deck_cards(key, card, fields, version) "
                         "VALUES(?, ?, ?, ?)", (row["key"], card["id"], db.dumps(content),
                                                head.get("version", "")))
            # Over the word now, as every later import will: the deck's card over an
            # AI review's correction, yours over both.
            key = row["key"]
            values = corrections.overlay(conn, db.OUR_DECK, key, dict(row),
                                         over=lambda v, key=key: overlay(conn, key, v))
            conn.execute("UPDATE vocab SET hu=?, en=?, meanings=?, pos=?, forms=?, note=?, "
                         "examples=?, updated_at=? WHERE id=?",
                         (values["hu"], values["en"], values["meanings"], values["pos"],
                          values["forms"], values["note"], values["examples"],
                          db.iso(db.now()), row["id"]))
            if card.get("frame"):
                # A phrase to say from English too (lessons.py: with its frame first).
                conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction) "
                             "VALUES('vocab', ?, 'en_hu')", (row["id"],))
            installed += 1
        db.set_state(conn, "deck_version", head.get("version", ""))
    return installed
