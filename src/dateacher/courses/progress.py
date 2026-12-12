# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the learner is in their courses: how much of each text's vocabulary they know,
which text comes next, and which of its sentences or questions to introduce.

A text opens when the learner knows COVERAGE_GATE of its words (in any form: the same
reading of words as the exercise check). Its sentences come in reading order; its
comprehension questions once every sentence has been met.

Coverage counts the words as they run (a word said five times counts five times), and
leaves out the little words: articles, pronouns, conjunctions, numbers and names. They
are a good four in ten of any text, so counting them as known made a beginner look
halfway there. A word counts as known once it has been met (in a lesson, or reviewed
in Anki) or ticked Known; nothing is assumed.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

from .. import db, srs
from ..grammar import generator, morph

COVERAGE_GATE = 0.75   # of the words that aren't little words: about 85% of all of them
DICTATION_MAX = 12     # words: a longer sentence isn't dictated
TRANSLATION_MAX = 20   # words: a longer one is read once, then left to the player


def met_lemmas(conn: sqlite3.Connection, h: morph.Hunspell) -> set[str]:
    """The dictionary forms of the words the learner has met or ticked Known."""
    entries: set[str] = set()
    for r in conn.execute(
            "SELECT key, hu, hu_variants FROM study_vocab v WHERE kind='word' AND (known=1 OR "
            "EXISTS (SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id AND "
            "i.fsrs_state IS NOT NULL))"):
        entries |= {r["key"].split("#")[0], r["hu"], *json.loads(r["hu_variants"])}
    return generator.known_lemmas(h, entries)


def update_coverage(conn: sqlite3.Connection) -> int:
    """Recompute every text's coverage (see the module's notes). Returns how many texts
    there are. Runs on a worker (the factory): a few seconds for a whole course."""
    h = morph.checker()
    texts = conn.execute("SELECT id FROM texts").fetchall()
    if h is None or not texts:
        return len(texts)
    known = met_lemmas(conn, h)
    counted: dict[str, bool | None] = {}       # None: a little word, or not in the dictionary
    for (text_id,) in texts:
        words = [w for (hu,) in conn.execute("SELECT hu FROM sentences WHERE text_id=?",
                                             (text_id,)) for w in morph.words(hu)]
        met = total = 0
        for word in words:
            if word not in counted:
                counted[word] = None if not morph.unknown_words(h, word, set()) else \
                    not morph.unknown_words(h, word, known, prefixes_ok=True)
            if counted[word] is not None:
                total += 1
                met += counted[word]
        coverage = met / total if total else (1.0 if words else None)
        conn.execute("UPDATE texts SET coverage=? WHERE id=?", (coverage, text_id))
    return len(texts)


def current_texts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Per course, the first text (in reading order) not yet finished: one with a sentence
    to learn or a question not yet met. Headings, a dialogue's introduction and anything
    suspended don't count: they are never introduced, so would hold the text open for good."""
    unfinished = {r["text_id"] for r in conn.execute(
        "SELECT s.text_id, s.hu, s.speaker, t.kind FROM sentences s JOIN texts t ON "
        "t.id=s.text_id JOIN items i ON i.kind='sentence' AND i.ref_id=s.id AND "
        "i.direction='hu_en' WHERE i.fsrs_state IS NULL AND i.suspended=0")
        if teachable(r["kind"], r["hu"], r["speaker"])}
    unfinished |= {r[0] for r in conn.execute(
        "SELECT q.text_id FROM questions q JOIN items i ON i.kind='question' AND "
        "i.ref_id=q.id WHERE i.fsrs_state IS NULL AND i.suspended=0")}
    first: dict[str, sqlite3.Row] = {}
    for r in conn.execute("SELECT * FROM texts ORDER BY course, ord"):
        if r["id"] in unfinished:
            first.setdefault(r["course"], r)
    return list(first.values())


def next_new(conn: sqlite3.Connection, skip: int = -1) -> int | None:
    """The next course item to introduce: in the open text that the learner knows best,
    its next sentence, or (all sentences met) its next question. None if no text is open."""
    open_texts = [t for t in current_texts(conn)
                  if t["coverage"] is not None and t["coverage"] >= COVERAGE_GATE]
    for t in sorted(open_texts, key=lambda t: -t["coverage"]):
        row = next((r for r in conn.execute(
            "SELECT i.id, s.hu, s.speaker FROM sentences s JOIN items i ON i.kind='sentence' "
            "AND i.ref_id=s.id AND i.direction='hu_en' WHERE s.text_id=? AND "
            "i.fsrs_state IS NULL AND i.id != ? AND i.suspended=0 ORDER BY s.idx",
            (t["id"], skip)) if teachable(t["kind"], r[1], r[2])), None)
        if row is None:
            row = conn.execute(
                "SELECT i.id FROM questions q JOIN items i ON i.kind='question' AND "
                "i.ref_id=q.id WHERE q.text_id=? AND i.fsrs_state IS NULL AND i.id != ? "
                "AND i.suspended=0 ORDER BY q.idx LIMIT 1", (t["id"], skip)).fetchone()
        if row:
            return row[0]
    return None


def is_heading(hu: str) -> bool:
    """A title or chapter heading: a line without closing punctuation."""
    return not re.search(r"[.!?…]\W*$", hu)


def teachable(text_kind: str, hu: str, speaker: str) -> bool:
    """A sentence to learn: not a title or chapter heading, and not a dialogue's
    introduction (read over music, without a speaker). Those stay in the player."""
    if text_kind == "conversation" and not speaker:
        return False
    return not is_heading(hu)


def introduced_today(conn: sqlite3.Connection, midnight: str) -> int:
    return conn.execute("SELECT count(*) FROM items WHERE kind IN ('sentence','question') "
                        "AND direction != 'listen' AND introduced_at >= ?",
                        (midnight,)).fetchone()[0]


def introduce_siblings(conn: sqlite3.Connection, item_id: int, now: datetime) -> None:
    """A sentence met for the first time can come back for dictation as well (if short
    enough); a very long one is only read."""
    item = conn.execute("SELECT kind, ref_id, direction FROM items WHERE id=?",
                        (item_id,)).fetchone()
    if item is None or item["kind"] != "sentence" or item["direction"] != "hu_en":
        return
    words = len(conn.execute("SELECT hu FROM sentences WHERE id=?",
                             (item["ref_id"],)).fetchone()[0].split())
    if words > TRANSLATION_MAX:
        conn.execute("UPDATE items SET suspended=1 WHERE id=?", (item_id,))
    if words > DICTATION_MAX:
        return
    card = srs.introduce(now)
    conn.execute("UPDATE items SET fsrs_state=?, due_at=?, introduced_at=? WHERE kind='sentence' "
                 "AND ref_id=? AND direction='listen' AND fsrs_state IS NULL",
                 (card.to_json(), db.iso(card.due), db.iso(now), item["ref_id"]))


def speed_for(stability: float | None, speeds: list[str]) -> str:
    """Slow while it's new, then medium, then normal (for recordings that have them)."""
    for speed, below in (("slow", 3), ("medium", 10)):
        if speed in speeds and (stability or 0) < below:
            return speed
    # The fastest there is (normal-speed dialogues are often too quick to cut up).
    return next(sp for sp in ("normal", "medium", "slow", *speeds) if sp in speeds)


def sentence_audio(conn: sqlite3.Connection, sentence_id: int, stability: float | None = None
                   ) -> list[str]:
    """The sentence's own stretch of its text's recording (media#start-end), at the speed
    that suits how well it's known. [] if it hasn't been placed in the recording."""
    row = conn.execute("SELECT s.spans, t.audio FROM sentences s JOIN texts t ON t.id=s.text_id "
                       "WHERE s.id=?", (sentence_id,)).fetchone()
    spans, audio = json.loads(row[0]), json.loads(row[1])
    speeds = [s for s in audio if s in spans]
    if not speeds:
        return []
    speed = speed_for(stability, speeds)
    start, end = spans[speed]
    return [f"{audio[speed]}#{start}-{end}"]
