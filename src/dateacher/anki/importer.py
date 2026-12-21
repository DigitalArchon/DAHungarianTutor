# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Import Anki notes into DAHungarianTutor's word list.

Runs in its own process (`dateacher import-anki`, started by the GUI), so it
can be killed at any moment: everything it saves goes in one transaction,
and the media files it copies are named by content, so a half-finished
import leaves nothing behind that a later one would trip over.

Re-importing never deletes and never duplicates. Notes already imported are
matched by their deck and Anki note id and merged again with everything else, so
a word's chosen definition can improve as decks are added. What the user did in
DAHungarianTutor (Known marks, review history, corrections) is never overwritten, and a
word that has any of it is never removed or merged into another by an import,
except through a spelling link a correction made.

Decks come from strangers, so a file can't touch what comes with DAHungarianTutor: its
notes with the ids of the built-in deck's, a course's word list's (negative) or
the FSI course's are left out.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import http.client
import ipaddress
import itertools
import json
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import urlsplit

from .. import corrections, db, netpolicy, paths, shared, srs
from .mapping import Candidate, candidate_from_note, is_remote, key_for, orient_ambiguous
from .merge import Merged, merge, recordings_description
from .model import Card, MediaSource, Note

Progress = Callable[[str, int, int], None]
Cancelled = Callable[[], bool]

AUDIO_EXT = {".mp3", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".flac"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
IMAGE_MAGIC = {b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png", b"GIF8": ".gif", b"RIFF": ".webp"}
MAX_PICTURE_BYTES = 5 << 20
PICTURE_TIMEOUT = 10.0
# A picture server that doesn't answer this many times running is taken as gone for this
# import: its other pictures wait for the next one. Otherwise a server that's down costs
# the 10 s timeout for every picture, close to an hour for a deck of them.
UNREACHABLE_AFTER = 12


class Cancel(Exception):
    pass


@dataclass
class Result:
    notes: int = 0
    words_new: int = 0
    words_updated: int = 0
    media_copied: int = 0
    seeded: int = 0
    words_removed: int = 0
    skipped: int = 0              # notes with ids no Anki deck has (negative): left out
    refused: list = field(default_factory=list)   # decks that are the built-in FSI course

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _noop(*_a) -> None:
    pass


def origin(note: Note) -> str:
    """What a note's id belongs to: Anki's ids are unique within a collection, so a
    note is known by its top-level deck and its id."""
    return note.deck.split("::")[0]


def deck_of(note: Note) -> str:
    """The deck a note's word belongs to: what comes with DAHungarianTutor (its own cards,
    the FSI course) is all one deck, ours; anything imported is its top-level deck's, and
    keeps its own source data even when the study card is shared."""
    top = origin(note)
    return db.OUR_DECK if top in db.BUILT_IN_ORIGINS else top


def _lends(note: Note) -> bool:
    """A recordings-only add-on's note (the dictionary): it gives recordings, no word."""
    from .. import addons
    found = addons.for_deck(origin(note))
    return found is not None and found.recordings_only


def _rename_ours(note: Note) -> None:
    """An imported deck can't pass for what comes with DAHungarianTutor (a copy of the FSI
    deck changed by someone): its top-level name gets " (imported)", so it is a deck of
    its own and its notes never take the place of ours."""
    for card in note.cards:
        top, sep, rest = card.deck.partition("::")
        if top in db.BUILT_IN_ORIGINS or top == db.OUR_DECK:
            card.deck = f"{top} (imported){sep}{rest}"


def store_media(media_dir: Path, data: bytes, suffix: str, *, bundled: bool = False) -> str:
    return _store_media(media_dir, data, suffix, bundled=bundled)[0]


def _store_media(media_dir: Path, data: bytes, suffix: str, *,
                 bundled: bool = False) -> tuple[str, bool]:
    name = hashlib.sha1(data).hexdigest() + suffix
    target = media_dir / name
    try:
        # A copy supplied with the app must be whole: one cut short by a crash before
        # it reached the disk is made again.
        there = target.stat().st_size == len(data) if bundled else target.exists()
    except OSError:
        there = False
    if not there:
        # Flushing thousands of individual files makes first use very slow (24 of 39
        # seconds on Linux, longer on Windows). Only copies supplied with the app skip
        # it: they can be made again from its files, and whoever installs them flushes
        # the folder once before recording that they're in (paths.flush_folder).
        paths.atomic_write(target, data, mode=0o600, sync=not bundled)
        return name, True
    return name, False


def _stored_notes(conn: sqlite3.Connection, incoming: dict[tuple[str, int], Note],
                  deck: str) -> list[Note]:
    """A deck's notes imported before and not in this import: merged again with the new
    ones. With them, every recordings-only note kept (they lend to any deck)."""
    notes = []
    rows = conn.execute(
        "SELECT s.origin, s.anki_note_id, s.deck, s.notetype, s.fields, s.media "
        "FROM vocab_sources s JOIN vocab v ON v.id=s.vocab_id WHERE v.deck=? "
        "UNION ALL SELECT origin, anki_note_id, deck, notetype, fields, media FROM lent_notes",
        (deck,)).fetchall()
    for row in rows:
        note = incoming.get((row["origin"], row["anki_note_id"]))
        if note is not None:
            # Anki can export without media. Keep verified references for an unchanged note.
            if note.fields == json.loads(row["fields"]):
                note.media = json.loads(row["media"])
            continue
        notes.append(Note(
            note_id=row["anki_note_id"], notetype=row["notetype"],
            fields=json.loads(row["fields"]), tags=[], media=json.loads(row["media"]),
            cards=[Card(0, 0, row["deck"], 0, 0, 0, 0)],
        ))
    return notes


def import_notes(conn: sqlite3.Connection, notes: list[Note], media: MediaSource,
                 media_dir: Path, progress: Progress = _noop,
                 cancelled: Cancelled = lambda: False,
                 now: datetime | None = None, builtin: bool = False,
                 retention: float | None = None, fixes: list[dict] | None = None) -> Result:
    """Import notes from Anki (a file or a running Anki), or with builtin=True the ones
    that come with DAHungarianTutor (its deck, the FSI course, a course's word list).

    Anki's history is replayed at `retention`, by default the one in Settings, so the
    words it brings are scheduled as every other word is."""
    now = now or datetime.now(UTC)
    if retention is None:
        from .. import config
        retention = config.load().learning.desired_retention
    result = Result(notes=len(notes))
    if not builtin:
        # Anki never gives a note a negative id: DAHungarianTutor's own cards have them.
        kept = [n for n in notes if n.note_id >= 0]
        result.skipped = len(notes) - len(kept)
        # The published FSI deck is built in, corrected: it isn't imported again.
        from .. import fsi
        decks: dict[str, list[Note]] = {}
        for n in kept:
            decks.setdefault(origin(n), []).append(n)
        refused = {top for top, group in decks.items() if fsi.is_original(group)}
        result.refused = sorted(refused)
        notes = [n for n in kept if origin(n) not in refused]
        for n in notes:
            _rename_ours(n)
    incoming = {(origin(n), n.note_id): n for n in notes}
    fresh_ids = set(incoming)
    for n in notes:
        n.media = {}
    lent = {k: n for k, n in incoming.items() if _lends(n)}
    decks = sorted({deck_of(n) for k, n in incoming.items() if k not in lent})
    if lent:
        # New recordings to lend: every deck's words are made again with them.
        decks = sorted(set(decks) | {d for (d,) in conn.execute(
            "SELECT DISTINCT deck FROM vocab")})
    version = conn.execute("PRAGMA data_version").fetchone()[0]

    def merged() -> tuple[list[tuple[str, Merged]], list]:
        words, links = [], []
        for deck in decks:
            mine = {k: n for k, n in incoming.items() if k in lent or deck_of(n) == deck}
            found, new = _merge_notes(conn, mine, deck)
            words += [(deck, w) for w in found]
            links += new
        return words, list(dict.fromkeys(links))

    words, new_links = merged()
    if cancelled():
        raise Cancel

    paths.ensure_dir(media_dir)
    files = {}
    _resolve_media([w for _, w in words], fresh_ids, media, media_dir, files, progress,
                   cancelled, result)

    scheduler = srs.make_scheduler(retention, fuzz=False)
    moved: dict[int, Counter] = {}      # word -> the words its notes went to, and how many
    with db.transaction(conn):
        if fixes:
            # A deck's fixes are its own: kept for the words of the deck they came with.
            for deck in decks:
                keys_here = {w.key.partition("#")[0] for d, w in words if d == deck}
                mine = [r for r in fixes if "alias" in r or (
                    "key" in r and r["key"].partition("#")[0] in keys_here)]
                if mine:
                    corrections.store_rows(conn, mine, deck=deck)
        if fixes or conn.execute("PRAGMA data_version").fetchone()[0] != version:
            # Lessons, corrections or another deck may have committed while reading media.
            # Rebuild from the current sources under the write lock before saving any word.
            for note in notes:
                note.media = {}
            words, new_links = merged()
            _resolve_media([w for _, w in words], fresh_ids, media, media_dir, files,
                           progress, cancelled, result)
        linked = conn.execute("SELECT count(*) FROM card_links").fetchone()[0]
        keys = {}
        for deck, w in words:
            keys.setdefault(deck, set()).add(w.key)
        conn.executemany("INSERT OR REPLACE INTO vocab_aliases(key, target, hu) "
                         "VALUES(?, ?, ?)", new_links)
        for n, (deck, w) in enumerate(words, 1):
            if n % 250 == 0:
                if cancelled():
                    raise Cancel
                progress("save", n, len(words))
            _rekey(conn, w, keys[deck], deck)
            _save_word(conn, w, deck, fresh_ids, scheduler, now, result, moved)
        stamp = db.iso(now)
        for (top, nid), note in lent.items():
            conn.execute(
                "INSERT OR REPLACE INTO lent_notes(origin, anki_note_id, deck, notetype, "
                "fields, media, imported_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (top, nid, note.deck, note.notetype, db.dumps(note.fields),
                 db.dumps(note.media), stamp))
        result.words_removed = _absorb_moved(conn, moved) + _drop_orphans(conn)

        def check():
            if cancelled():
                raise Cancel

        shared.rebuild(conn, check)
        extra = conn.execute("SELECT count(*) FROM card_links").fetchone()[0] - linked
        result.words_new = max(0, result.words_new - max(0, extra))
        progress("save", len(words), len(words))
    return result


def _merge_notes(conn, incoming, deck):
    """One deck's words, from its notes (this import's and the stored ones) and every
    recordings-only note (they lend recordings to the deck's words, nothing else)."""
    all_notes = list(incoming.values()) + _stored_notes(conn, incoming, deck)

    cands: list[Candidate] = [c for n in all_notes if (c := candidate_from_note(n))]
    _mark_recordings_only(cands)
    orient_ambiguous(cands)
    aliases, new_links = _aliases(conn, cands)
    for c in cands:
        if c.key in aliases:
            # The misspelt note joins its word, spelt right; its own variants are typos too.
            c.key, hu = aliases[c.key]
            c.hu, c.hu_variants = hu or c.hu, []
    return merge(cands), new_links


def _resolve_media(words, fresh_ids, media, media_dir, files, progress, cancelled, result):
    # Resolve each incoming note against its own collection before combining references.
    # Older notes already carry their own map, including when a new deck reuses a name.
    wanted: dict[str, list[Note]] = {}
    for w in words:
        for c in w.sources:
            if (origin(c.note), c.note.note_id) not in fresh_ids:
                continue
            for name in set(c.audio + ([] if c.audio_only else c.images)):
                suffix = PurePosixPath(name).suffix.lower()
                if not is_remote(name) and suffix in AUDIO_EXT | IMAGE_EXT:
                    wanted.setdefault(name, []).append(c.note)
    for n, (name, sources) in enumerate(sorted(wanted.items()), 1):
        if cancelled():
            raise Cancel
        if name not in files:
            data = media.media_bytes(name)
            files[name] = None
            if data:
                filename, copied = _store_media(media_dir, data, PurePosixPath(name).suffix.lower(),
                                                bundled=getattr(media, "bundled", False))
                files[name] = filename
                result.media_copied += copied
        if filename := files[name]:
            for note in sources:
                note.media[name] = filename
        if n % 50 == 0 or n == len(wanted):
            progress("media", n, len(wanted))


def _local(word: Merged, field: str) -> dict[str, str]:
    """Stored filename -> original name, in the merger's playback or display order."""
    resolved: dict[str, list[str]] = {}
    for c in word.sources:
        if c.audio_only and field == "images":
            continue
        for ref in getattr(c, field):
            name = ref if is_remote(ref) else c.note.media.get(ref)
            if name:
                resolved.setdefault(ref, []).append(name)
    originals = {}
    for ref in getattr(word, field):
        for name in resolved.get(ref, ()):
            originals.setdefault(name, ref)
    return originals


def _aliases(conn: sqlite3.Connection, cands: list[Candidate]
             ) -> tuple[dict[str, tuple[str, str]], list[tuple[str, str, str]]]:
    """Keys a correction showed to belong to another word: a deck's misspelt headword
    (viz) whose corrected Hungarian (víz) is a word of its own. Kept in vocab_aliases,
    so the deck's note joins that word on every import. Returns every link, and the
    new ones: they are saved with the import, in its one transaction."""
    links = {k: (t, hu) for k, t, hu in conn.execute("SELECT key, target, hu FROM vocab_aliases")}
    new: list[tuple[str, str, str]] = []
    kinds = {c.key: c.kind for c in cands}
    for key, fields in conn.execute("SELECT key, fields FROM vocab_overrides").fetchall():
        hu = json.loads(fields).get("hu")
        if not hu or key not in kinds or "#" in key:     # "#verb": a split homograph
            continue
        target = key_for(hu, kinds[key])
        if target != key and target in kinds and links.get(key) != (target, hu):
            links[key] = (target, hu)
            new.append((key, target, hu))
    return links, new


# Something of yours on word v: history, Known, your own correction or a flag.
_YOURS = ("(v.known=1 "
          "OR EXISTS (SELECT 1 FROM vocab_overrides o WHERE o.deck=v.deck AND o.key=v.key "
          "    AND o.source='user') "
          "OR EXISTS (SELECT 1 FROM flags f WHERE f.vocab_id=v.id) "
          "OR EXISTS (SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id "
          "    AND (i.fsrs_state IS NOT NULL "
          "         OR EXISTS (SELECT 1 FROM reviews r WHERE r.item_id=i.id))))")


def _absorb_moved(conn: sqlite3.Connection, moved: dict[int, Counter]) -> int:
    """A word whose notes all went to another word becomes part of it. One with
    something of yours on it does only through a spelling link a correction made
    (viz -> víz): a deck alone can't merge away what you've learnt, so such a word
    stays as it is."""
    gone = 0
    for src, targets in moved.items():
        if conn.execute("SELECT 1 FROM vocab_sources WHERE vocab_id=?", (src,)).fetchone():
            continue                                     # it split: the rest stays itself
        dst = targets.most_common(1)[0][0]
        row = conn.execute(f"SELECT v.key, {_YOURS} AS yours FROM vocab v WHERE v.id=?",
                           (src,)).fetchone()
        if row is None:
            continue
        linked = conn.execute(
            "SELECT 1 FROM vocab_aliases a JOIN vocab v ON v.key=a.target "
            "WHERE a.key=? AND v.id=?", (row["key"], dst)).fetchone()
        if row["yours"] and not linked:
            continue
        absorb(conn, src, dst)
        gone += 1
    return gone


def _last_seen(conn: sqlite3.Connection, item_id: int) -> str:
    row = conn.execute("SELECT max(coalesce(answered_at, shown_at)) FROM reviews "
                       "WHERE item_id=?", (item_id,)).fetchone()
    return row[0] or ""


def absorb(conn: sqlite3.Connection, src: int, dst: int) -> None:
    """Word src is word dst: src's history, Known mark, flags and your own correction
    go to dst (where both have history in one direction, the one seen last decides
    the schedule, and every review is kept), then src goes."""
    for item in conn.execute("SELECT id, direction FROM items WHERE kind='vocab' AND ref_id=?",
                             (src,)).fetchall():
        other = conn.execute("SELECT id FROM items WHERE kind='vocab' AND ref_id=? AND "
                             "direction=?", (dst, item["direction"])).fetchone()
        if other is None:
            conn.execute("UPDATE items SET ref_id=? WHERE id=?", (dst, item["id"]))
            continue
        mine = conn.execute("SELECT fsrs_state FROM items WHERE id=?", (item["id"],)).fetchone()
        keep_src = mine[0] is not None and _last_seen(conn, item["id"]) > _last_seen(
            conn, other["id"])
        keep, drop = (item["id"], other["id"]) if keep_src else (other["id"], item["id"])
        conn.execute("UPDATE reviews SET item_id=? WHERE item_id=?", (keep, drop))
        conn.execute("DELETE FROM items WHERE id=?", (drop,))
        conn.execute("UPDATE items SET ref_id=? WHERE id=?", (dst, keep))
    old = conn.execute("SELECT deck, key, known FROM vocab WHERE id=?", (src,)).fetchone()
    new_deck, new_key = conn.execute("SELECT deck, key FROM vocab WHERE id=?", (dst,)).fetchone()
    if old["known"]:
        conn.execute("UPDATE vocab SET known=1 WHERE id=?", (dst,))
    conn.execute("UPDATE flags SET vocab_id=? WHERE vocab_id=?", (dst, src))
    mine = conn.execute("SELECT source FROM vocab_overrides WHERE deck=? AND key=?",
                        (old["deck"], old["key"])).fetchone()
    if (mine and mine[0] == "user"
            and not conn.execute("SELECT 1 FROM vocab_overrides WHERE deck=? AND key=?",
                                 (new_deck, new_key)).fetchone()):
        conn.execute("UPDATE vocab_overrides SET deck=?, key=? WHERE deck=? AND key=?",
                     (new_deck, new_key, old["deck"], old["key"]))
    else:
        conn.execute("DELETE FROM vocab_overrides WHERE deck=? AND key=?",
                     (old["deck"], old["key"]))
    conn.execute("DELETE FROM vocab WHERE id=?", (src,))


def _mark_recordings_only(cands: list[Candidate]) -> None:
    """Notes of a recordings-only add-on (the dictionary): lent recordings, no words."""
    from .. import addons
    lenders = {a.id for a in addons.catalogue() if a.recordings_only}
    for c in cands:
        addon = addons.for_deck(c.note.deck.split("::")[0])
        c.audio_only = addon is not None and addon.id in lenders


def _drop_orphans(conn: sqlite3.Connection) -> int:
    """Words no deck gives any more (their notes now merge into another word) go,
    unless there is something of yours on them: history, Known, your own
    correction or a flag. (An AI review's fix of such a word fixed what the
    merge now gets right by itself.)"""
    rows = conn.execute(
        "SELECT v.id, v.deck, v.key FROM vocab v "
        "WHERE NOT EXISTS (SELECT 1 FROM vocab_sources s WHERE s.vocab_id=v.id) "
        f"AND NOT {_YOURS}").fetchall()
    for vocab_id, deck, key in rows:
        conn.execute("DELETE FROM items WHERE kind='vocab' AND ref_id=?", (vocab_id,))
        conn.execute("DELETE FROM vocab WHERE id=?", (vocab_id,))
        conn.execute("DELETE FROM vocab_overrides WHERE deck=? AND key=?", (deck, key))
    return len(rows)


def _rekey(conn: sqlite3.Connection, w: Merged, keys: set[str], deck: str) -> None:
    """A word whose key changed (a deck fixed its spelling, or the merge rules did)
    keeps its row, and with it its history, Known mark and correction.

    The row is found through the word's Anki notes. It is taken over only if its
    old key has gone from this import: when a word splits in two, the old row
    stays with the part that kept the key.
    """
    if conn.execute("SELECT 1 FROM vocab WHERE deck=? AND key=?", (deck, w.key)).fetchone():
        return
    own = [c for c in w.sources if not c.audio_only]
    if not own:
        return
    # The rows these notes are on, the one with most of them first. Each note is looked
    # up by its own index entry: one query over all of them walked every word of the
    # deck each time (13 of a first start's 23 seconds).
    found: dict[int, list] = {}
    for pair in dict.fromkeys((origin(c.note), c.note.note_id) for c in own):
        row = conn.execute(
            "SELECT v.id, v.key FROM vocab_sources s JOIN vocab v ON v.id=s.vocab_id "
            "WHERE s.origin=? AND s.anki_note_id=? AND v.deck=?", (*pair, deck)).fetchone()
        if row is not None:
            found.setdefault(row["id"], [row["key"], 0])[1] += 1
    old = [(vid, key) for vid, (key, _n) in sorted(
        found.items(), key=lambda kv: (-kv[1][1], kv[0])) if key not in keys]
    if not old:
        return
    vocab_id, old_key = old[0]
    conn.execute("UPDATE vocab SET key=? WHERE id=?", (w.key, vocab_id))
    if not conn.execute("SELECT 1 FROM vocab_overrides WHERE deck=? AND key=?",
                        (deck, w.key)).fetchone():
        conn.execute("UPDATE vocab_overrides SET key=? WHERE deck=? AND key=?",
                     (w.key, deck, old_key))


def _save_word(conn: sqlite3.Connection, w: Merged, deck: str, fresh: set[tuple[str, int]],
               scheduler, now: datetime, result: Result,
               moved: dict[int, Counter] | None = None) -> None:
    stamp = db.iso(now)
    audio = _local(w, "audio")
    choice = w.choice.copy()
    if audio:
        choice["audio"] = recordings_description(list(audio.values()))
    else:
        choice.pop("audio", None)
    values = dict(
        deck=deck, key=w.key, hu=w.hu, en=w.en, meanings=db.dumps(w.meanings),
        hu_variants=db.dumps(w.hu_variants), pos=w.pos, forms=w.forms,
        examples=db.dumps(w.examples), audio=db.dumps(list(audio)),
        images=db.dumps(list(_local(w, "images"))), kind=w.kind,
        intro_order=w.intro_order, choice=db.dumps(choice), now=stamp, note="",
    )
    # Every import: an approved AI review's correction over the deck's version, in our
    # deck its own card over that, your corrections over everything.
    from .. import deck as ours
    notes = [c.note.note_id for c in w.sources if not c.audio_only]
    over = ((lambda v: ours.overlay(conn, w.key, v, notes)) if deck == db.OUR_DECK else None)
    values = corrections.overlay(conn, deck, w.key, values, over=over)
    row = conn.execute("SELECT * FROM vocab WHERE deck=? AND key=?", (deck, w.key)).fetchone()
    if row:
        vocab_id = row["id"]
        content = ("hu", "en", "meanings", "hu_variants", "pos", "forms", "examples",
                   "audio", "images", "kind", "note")
        if any(row[k] != values[k] for k in content + ("intro_order", "choice")):
            conn.execute(
                "UPDATE vocab SET hu=:hu, en=:en, meanings=:meanings, hu_variants=:hu_variants, "
                "pos=:pos, forms=:forms, examples=:examples, audio=:audio, images=:images, "
                "kind=:kind, intro_order=:intro_order, choice=:choice, note=:note, "
                "updated_at=:now WHERE id=:id", {**values, "id": vocab_id})
        # "Updated" means the word itself changed, not just its place in the queue.
        if any(row[k] != values[k] for k in content):
            result.words_updated += 1
    else:
        vocab_id = conn.execute(
            "INSERT INTO vocab(deck, key, hu, en, meanings, hu_variants, pos, forms, examples, "
            "audio, images, kind, intro_order, choice, note, created_at, updated_at) VALUES("
            ":deck, :key, :hu, :en, :meanings, :hu_variants, :pos, :forms, :examples, :audio, "
            ":images, :kind, :intro_order, :choice, :note, :now, :now)", values).lastrowid
        result.words_new += 1

    for c in w.sources:
        if c.audio_only:
            continue                    # lent recordings: kept in lent_notes, not a source
        where = (origin(c.note), c.note.note_id)
        before = conn.execute("SELECT vocab_id FROM vocab_sources WHERE origin=? AND "
                              "anki_note_id=?", where).fetchone()
        if moved is not None and before and before[0] != vocab_id:
            moved.setdefault(before[0], Counter())[vocab_id] += 1
        conn.execute(
            "INSERT INTO vocab_sources(vocab_id, origin, anki_note_id, deck, notetype, fields, "
            "hu, en, swapped, imported_at, media) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(origin, anki_note_id) DO UPDATE SET vocab_id=excluded.vocab_id, "
            "deck=excluded.deck, notetype=excluded.notetype, fields=excluded.fields, "
            "hu=excluded.hu, en=excluded.en, swapped=excluded.swapped, media=excluded.media, "
            "imported_at=CASE WHEN excluded.fields != vocab_sources.fields "
            "THEN excluded.imported_at ELSE vocab_sources.imported_at END",
            (vocab_id, *where, c.note.deck, c.note.notetype,
             db.dumps(c.note.fields), c.hu, c.en, int(c.swapped), stamp, db.dumps(c.note.media)))

    directions = {"word": ["hu_en", "en_hu"], "phrase": ["hu_en"], "letter": []}[w.kind]
    if w.kind == "phrase" and any(c.note.note_id < 0 and
                                  c.note.fields.get("DATeacher reverse") == "yes"
                                  for c in w.sources):
        directions.append("en_hu")
    for direction in directions:
        conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction) VALUES('vocab', ?, ?)",
                      (vocab_id, direction))
        if direction not in w.seeds and direction not in w.seed_ivl:
            continue
        item = conn.execute(
            "SELECT id FROM items WHERE kind='vocab' AND ref_id=? AND direction=?",
            (vocab_id, direction)).fetchone()
        # DAHungarianTutor's own history wins over Anki's: seed only untouched items.
        if conn.execute("SELECT 1 FROM reviews WHERE item_id=? AND result != 'anki'",
                        (item[0],)).fetchone():
            continue
        card = srs.seed_from_anki(scheduler, w.seeds.get(direction, []),
                                  w.seed_ivl.get(direction, 0), now,
                                  due=w.seed_due.get(direction))
        if card is None:
            continue
        first = w.seeds[direction][0].at_ms if w.seeds.get(direction) else None
        introduced = (db.iso(datetime.fromtimestamp(first / 1000, UTC)) if first
                      else db.iso(card.last_review))
        conn.execute("UPDATE items SET fsrs_state=?, due_at=?, introduced_at=? WHERE id=?",
                     (card.to_json(), db.iso(card.due), introduced, item[0]))
        result.seeded += 1


# ---- pictures on the web -------------------------------------------------------
#
# A picture link comes from a deck, so from anyone: it is fetched only over https and
# only from a host on the public internet. Otherwise a deck could make this computer
# send requests to itself or to devices on its network (a router's address that
# reboots it), which the https-or-local rule for addresses you type yourself allows.

class PictureRefused(ValueError):
    pass


def _public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_picture_url(url: str) -> str:
    """Return `url` if a deck's picture may be fetched from it; raise PictureRefused
    otherwise. A host name is checked again where it leads, as it is connected to."""
    try:
        parts = urlsplit(netpolicy.check_url(url))
        host = (parts.hostname or "").rstrip(".")
    except ValueError as exc:
        raise PictureRefused(f"{netpolicy.shown(url)!r}: only https picture links are fetched"
                             ) from exc
    if parts.scheme.lower() != "https" or not host:
        raise PictureRefused(f"{url!r}: only https picture links are fetched")
    try:
        ipaddress.ip_address(host.split("%")[0])
        literal = True
    except ValueError:
        literal = False                 # a name: checked where it leads, on connecting
    if netpolicy.is_local_host(host) or (literal and not _public(host)):
        raise PictureRefused(f"{url!r} is on this computer or its network")
    return url


def public_addresses(host: str, port: int) -> list[tuple]:
    """Where `host` is, if every address it has is on the public internet."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not found or not all(_public(info[4][0]) for info in found):
        raise PictureRefused(f"{host} is on this computer or its network")
    return found


class _PublicHTTPS(http.client.HTTPSConnection):
    """Connects only to an address checked as public, the one just looked up: a name
    can't lead to this computer or its network, nor be switched to one after the check."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = self._connect_public

    def _connect_public(self, address, timeout, source_address=None):
        if self._tunnel_host:
            addresses = public_addresses(self._tunnel_host, self._tunnel_port)
            self._tunnel_address = addresses[0][4][0]
            return socket.create_connection(address, timeout, source_address)
        error: Exception = PictureRefused(f"{address[0]}: no address")
        for family, kind, proto, _, where in public_addresses(*address):
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(timeout)
                sock.connect(where)
                return sock
            except OSError as exc:
                sock.close()
                error = exc
        raise error

    def _tunnel(self):
        # CONNECT to the checked IP, even when the proxy uses a different resolver.
        # TLS and the HTTP request still use the original picture hostname.
        host = self._tunnel_host
        self._tunnel_host = self._tunnel_address
        ip = self._tunnel_address
        authority = f"[{ip}]" if ":" in ip else ip
        self._tunnel_headers["Host"] = f"{authority}:{self._tunnel_port}"
        try:
            super()._tunnel()
        finally:
            self._tunnel_host = host


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPS, req, context=self._context)


class _PictureRedirects(netpolicy.BodylessRedirects):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_picture_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_pictures = netpolicy.plain(urllib.request.build_opener(_PublicHTTPSHandler, _PictureRedirects))


def fetch_picture(url: str) -> bytes:
    """A deck's picture from the web (see above). Raises OSError or ValueError."""
    check_picture_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": netpolicy.USER_AGENT})
    deadline = time.monotonic() + PICTURE_TIMEOUT
    with _pictures.open(request, timeout=PICTURE_TIMEOUT) as response:
        try:
            return netpolicy.read_all(response, deadline, MAX_PICTURE_BYTES)
        except netpolicy.TooLarge as exc:
            raise ValueError(str(exc)) from exc


def picture_suffix(data: bytes) -> str | None:
    for magic, suffix in IMAGE_MAGIC.items():
        if data.startswith(magic):
            if suffix == ".webp" and data[8:12] != b"WEBP":
                continue
            return suffix
    return None


class Pictures(NamedTuple):
    fetched: int
    failed: int                   # the server answered, but with no picture
    unreachable: int              # not tried: their server didn't answer


class _Skipped(Exception):
    pass


def unreachable(exc: BaseException) -> bool:
    """A failure that says the server can't be reached (no answer, no route, no such
    name), not that it answered without a picture."""
    if isinstance(exc, urllib.error.HTTPError):
        return False
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, OSError):
        exc = exc.reason
    return isinstance(exc, OSError) and not isinstance(exc, urllib.error.URLError)


def download_pictures(conn: sqlite3.Connection, media_dir: Path, progress: Progress = _noop,
                      cancelled: Cancelled = lambda: False, fetch=fetch_picture,
                      workers: int = 6) -> Pictures:
    """Fetch the decks' pictures that are only web links: the ones not fetched yet, and
    the ones that failed before. A server that stops answering is left for next time
    (UNREACHABLE_AFTER)."""
    urls = sorted({ref for (images,) in conn.execute("SELECT images FROM vocab")
                   for ref in json.loads(images) if is_remote(ref)})
    done = {u for (u,) in conn.execute("SELECT url FROM media_remote WHERE file IS NOT NULL")}
    todo = [u for u in urls if u not in done]
    fetched = failed = skipped = 0
    if not todo:
        return Pictures(0, 0, 0)
    paths.ensure_dir(media_dir)
    progress("pictures", 0, len(todo))
    # Kept by the workers themselves, which can run well ahead of this loop.
    silent: Counter = Counter()           # host: its failures to answer, running
    gone: set[str] = set()                # hosts given up on
    lock = threading.Lock()

    def record(url: str, file: str | None, error: str) -> None:
        conn.execute(
            "INSERT INTO media_remote(url, file, error, tried_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(url) DO UPDATE SET file=excluded.file, error=excluded.error, "
            "tried_at=excluded.tried_at", (url, file, error, db.iso(db.now())))

    def get(url: str) -> bytes:
        host = urlsplit(url).hostname
        if host in gone:
            raise _Skipped
        try:
            data = fetch(url)
        except Exception as exc:
            with lock:
                if unreachable(exc):
                    silent[host] += 1
                    if silent[host] >= UNREACHABLE_AFTER:
                        gone.add(host)
                else:
                    silent[host] = 0
                if host in gone:
                    raise _Skipped from exc   # not a verdict on it: tried next time
            raise
        with lock:
            silent[host] = 0
        return data

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)

    def completed():
        urls = iter(todo)
        pending = {pool.submit(get, url): url for url in itertools.islice(urls, workers)}
        while pending:
            ready, _ = concurrent.futures.wait(pending,
                                               return_when=concurrent.futures.FIRST_COMPLETED)
            for future in ready:
                yield pending.pop(future), future
                if (url := next(urls, None)) is not None:
                    pending[pool.submit(get, url)] = url

    said = time.monotonic()
    try:
        for n, (url, future) in enumerate(completed(), 1):
            if cancelled():
                raise Cancel
            try:
                data = future.result()
                suffix = picture_suffix(data)
                if suffix is None:
                    raise ValueError("not a picture")
                record(url, store_media(media_dir, data, suffix), "")
                fetched += 1
            except _Skipped:
                skipped += 1
            except (OSError, ValueError, http.client.HTTPException) as exc:
                record(url, None, str(exc)[:200])
                failed += 1
            # Often enough to show it's moving, even on a slow line.
            if n % 20 == 0 or n == len(todo) or time.monotonic() - said >= 1.0:
                progress("pictures", n, len(todo))
                said = time.monotonic()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return Pictures(fetched, failed, skipped)
