# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One study card per Hungarian headword, with independently removable sources.

The importer still owns one vocab row per deck and key. Lessons and the word list
read study_vocab instead. Only the chosen row is scheduled. Rebuild the links and
media inside the import/removal transaction, never while displaying a lesson.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from itertools import groupby

from . import db, deck
from .anki.mapping import is_remote, is_tts
from .anki.merge import recordings_description

NOTICE = "shared_words_note"


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS card_links (
        member INTEGER PRIMARY KEY REFERENCES vocab(id) ON DELETE CASCADE,
        card INTEGER NOT NULL REFERENCES vocab(id) ON DELETE CASCADE)""")
    conn.execute("CREATE INDEX IF NOT EXISTS links_card ON card_links(card)")
    conn.execute("""CREATE TABLE IF NOT EXISTS card_media (
        card INTEGER PRIMARY KEY REFERENCES vocab(id) ON DELETE CASCADE,
        audio TEXT, images TEXT, choice TEXT, forms TEXT, examples TEXT)""")
    conn.execute("""CREATE VIEW IF NOT EXISTS study_vocab AS
        SELECT v.id, v.deck, v.key, v.hu, v.en, v.meanings, v.hu_variants, v.pos,
               coalesce(nullif(v.forms,''),m.forms,'') AS forms,
               coalesce(nullif(v.examples,'[]'),m.examples,'[]') AS examples,
               v.kind, v.known, v.intro_order, v.created_at,
               v.updated_at, v.note, coalesce(m.audio,v.audio) AS audio,
               coalesce(m.images,v.images) AS images, coalesce(m.choice,v.choice) AS choice
        FROM vocab v LEFT JOIN card_media m ON m.card=v.id
        WHERE NOT EXISTS (SELECT 1 FROM card_links l WHERE l.member=v.id)""")
    factory = conn.row_factory
    try:
        conn.row_factory = sqlite3.Row
        changed = rebuild(conn)
    finally:
        conn.row_factory = factory
    if changed:
        db.set_state(conn, NOTICE, str(changed))


def _last_local(conn: sqlite3.Connection, item: int) -> str:
    return conn.execute(
        "SELECT max(coalesce(answered_at,shown_at)) FROM reviews WHERE item_id=? "
        "AND result!='anki'", (item,)).fetchone()[0] or ""


def _carry(conn: sqlite3.Connection, member: int, card: int, *, removing: bool = False) -> None:
    """Keep local reviews together. The latest local review decides the schedule.
    An Anki seed can start an untouched direction but never reset local practice."""
    conn.execute("UPDATE flags SET vocab_id=? WHERE vocab_id=?", (card, member))
    for item in conn.execute(
            "SELECT * FROM items WHERE kind='vocab' AND ref_id=?", (member,)).fetchall():
        target = conn.execute(
            "SELECT * FROM items WHERE kind='vocab' AND ref_id=? AND direction=?",
            (card, item["direction"])).fetchone()
        if target is None:
            # A phrase might have an extra direction in another deck. Keep any
            # local practice, but don't add a prompt just because Anki had one.
            if _last_local(conn, item["id"]):
                conn.execute("UPDATE items SET ref_id=? WHERE id=?", (card, item["id"]))
            continue
        if removing or item["suspended"]:
            conn.execute("UPDATE items SET suspended=? WHERE id=?",
                         (item["suspended"], target["id"]))
            if not removing:
                # Passed on once: the card holds it now. Left on the copy, it would come
                # back after the learner brought the word back, whenever the word's card
                # changed again.
                conn.execute("UPDATE items SET suspended=0 WHERE id=?", (item["id"],))
        if item["fsrs_state"] is not None and (
                removing or target["fsrs_state"] is None
                or _last_local(conn, item["id"]) > _last_local(conn, target["id"])):
            conn.execute("UPDATE items SET fsrs_state=?, due_at=?, introduced_at=? WHERE id=?",
                         (item["fsrs_state"], item["due_at"], item["introduced_at"], target["id"]))
        conn.execute("UPDATE reviews SET item_id=? WHERE item_id=?", (target["id"], item["id"]))


def _pool(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> None:
    # Stored names are hashes. Only the original names tell us which are TTS.
    originals = {}
    audio, images = {}, {}
    for row in rows:
        audio.update(dict.fromkeys(json.loads(row["audio"])))
        images.update(dict.fromkeys(json.loads(row["images"])))
        if row["audio"] != "[]":
            for (media,) in conn.execute("SELECT media FROM vocab_sources WHERE vocab_id=?",
                                         (row["id"],)):
                for original, stored in json.loads(media).items():
                    originals.setdefault(stored, original)
    ordered = sorted(audio, key=lambda a: is_tts(originals.get(a, a)))
    primary = rows[0]
    audio_text = choice_text = image_text = forms = examples = None
    if ordered != json.loads(primary["audio"]):
        audio_text = db.dumps(ordered)
        choice = json.loads(primary["choice"])
        choice["audio"] = recordings_description([originals.get(a, a) for a in ordered])
        choice_text = db.dumps(choice)
    pictures = sorted(images, key=is_remote)
    if pictures != json.loads(primary["images"]):
        image_text = db.dumps(pictures)
    if primary["deck"] != db.OUR_DECK:
        forms = next((r["forms"] for r in rows[1:] if r["forms"]), None)
        examples = next((r["examples"] for r in rows[1:] if r["examples"] != "[]"), None)
    if audio_text or image_text or forms or examples:
        conn.execute("INSERT INTO card_media VALUES(?,?,?,?,?,?)",
                     (primary["id"], audio_text, image_text, choice_text, forms, examples))


def rebuild(conn: sqlite3.Connection, check: Callable[[], None] | None = None) -> int:
    """One study card per spelling, even if a deck kept its verb separately.
    Follow the shipped card's source note: a split can change its key before
    deck_cards is updated. Among imports keep the first source. Return the number
    of new or changed links so upgrades only announce changes."""
    previous = dict(conn.execute("SELECT member, card FROM card_links"))
    changed = 0
    conn.execute("DELETE FROM card_links")
    conn.execute("DELETE FROM card_media")
    # A linked deck can bring its first Anki history on a later import.
    started = {r[0] for r in conn.execute(
        "SELECT DISTINCT ref_id FROM items WHERE kind='vocab' AND fsrs_state IS NOT NULL")}
    rows = conn.execute(
        "WITH heads AS (SELECT id, CASE WHEN key GLOB '*#verb' THEN substr(key,1,length(key)-5) "
        "ELSE key END AS head FROM vocab) "
        "SELECT v.id, deck, known, audio, images, choice, forms, examples, head "
        "FROM heads JOIN vocab v ON v.id=heads.id "
        "WHERE head IN (SELECT head FROM heads GROUP BY head HAVING count(*)>1) "
        "ORDER BY head, NOT EXISTS (SELECT 1 FROM vocab_sources s WHERE s.vocab_id=v.id), "
        # Listed once, not looked up per row: a lookup per row went through the index on
        # (origin, anki_note_id) and read every shipped source for each of thousands of
        # words (half a minute with every add-on, at startup).
        "deck!=?, v.id NOT IN (SELECT vocab_id FROM vocab_sources "
        "WHERE origin=? AND anki_note_id<0), v.id", (db.OUR_DECK, deck.DECK))
    for index, (_, same) in enumerate(groupby(rows, key=lambda r: r["head"])):
        if check and index % 100 == 0:
            check()
        group = list(same)
        card = group[0]["id"]
        for row in group[1:]:
            member = row["id"]
            conn.execute("INSERT INTO card_links VALUES(?,?)", (member, card))
            if previous.get(member) != card:
                changed += 1
                _carry(conn, member, card)
            elif member in started:
                conn.execute(
                    "UPDATE items AS t SET (fsrs_state,due_at,introduced_at)="
                    "(SELECT i.fsrs_state,i.due_at,i.introduced_at FROM items i WHERE "
                    "i.kind='vocab' AND i.ref_id=? AND i.direction=t.direction) "
                    "WHERE t.kind='vocab' AND t.ref_id=? AND t.fsrs_state IS NULL",
                    (member, card))
        if any(row["known"] for row in group):
            conn.execute("UPDATE vocab SET known=1 WHERE id=?", (card,))
        _pool(conn, group)
    return changed


def before_removal(conn: sqlite3.Connection, deck: str) -> None:
    """Pass progress to a surviving source before deleting a card's original deck."""
    for card, other, known in conn.execute(
            "SELECT l.card, min(l.member), v.known FROM card_links l JOIN vocab v ON v.id=l.card "
            "JOIN vocab m ON m.id=l.member WHERE v.deck=? AND m.deck!=v.deck "
            "GROUP BY l.card", (deck,)).fetchall():
        _carry(conn, card, other, removing=True)
        conn.execute("UPDATE vocab SET known=? WHERE id=?", (known, other))
        _carry_edit(conn, card, other)


def _carry_edit(conn: sqlite3.Connection, card: int, other: int) -> None:
    """The learner's own correction of the card (and the answers the grader accepted)
    stays with the word when the copy it was made on goes, unless the surviving copy
    has a correction of its own."""
    from . import corrections
    was, now = (conn.execute("SELECT deck, key FROM vocab WHERE id=?", (v,)).fetchone()
                for v in (card, other))
    found = corrections.get(conn, was[0], was[1])
    if not found or corrections.get(conn, now[0], now[1]):
        return
    conn.execute(
        "INSERT INTO vocab_overrides(deck, key, fields, source, created_at, updated_at) "
        "SELECT ?, ?, fields, source, created_at, updated_at FROM vocab_overrides "
        "WHERE deck=? AND key=?", (now[0], now[1], was[0], was[1]))
    corrections.refresh(conn, now[0], now[1])
