# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Gap-fills from a course's own sentences: a word whose form a grammar point teaches
(lakásában: possessive + inessive) becomes a blank, with the book's note on it as the
explanation. Written by people, so no AI and no cross-check; and only from sentences
whose every word the learner knows, so they appear as the vocabulary grows."""

from __future__ import annotations

import json
import re
import sqlite3

from .. import db
from ..grammar import generator, morph
from ..grammar.generator import BLANK

PER_POINT = 3          # course gap-fills kept ready per grammar point
MAX_WORDS = 14         # longer sentences don't fit a quick lesson
# Too common to say anything about the sentence they're in.
SKIP_POINTS = frozenset({"present_indefinite", "definite_indefinite", "vowel_harmony"})


def _point_for(h: morph.Hunspell, word: str, order: list[str]) -> tuple[str, str, str] | None:
    """(point key, dictionary form, exercise type) for the first point, in syllabus order,
    whose form `word` has."""
    analyses = h.analyze(word) or h.analyze(word.lower())
    for key in order:
        pattern = morph.TARGETS.get(key)
        if not pattern or key in SKIP_POINTS or not analyses:
            continue
        # Every reading must be that form: "tudja" is "he knows it" and "let him know
        # it", and only the sentence (which the dictionary can't read) says which.
        if all(re.search(pattern, morph.own_tags(a)) for a in analyses):
            a = analyses[0]
            base = morph._field(a, "sp") + morph._field(a, "st")
            kind = "cloze_verb" if morph._field(a, "po") == "vrb" else "cloze_suffix"
            return key, base, kind
    return None


def make(conn: sqlite3.Connection, known_days: float = 7, limit: int = 20) -> int:
    """Add up to `limit` new course gap-fills. Returns how many."""
    h = morph.checker()
    if h is None:
        return 0
    points = conn.execute("SELECT g.key, i.id FROM grammar_points g JOIN items i ON "
                          "i.kind='grammar' AND i.ref_id=g.id ORDER BY g.ord").fetchall()
    order = [p[0] for p in points]
    item_of = {p[0]: p[1] for p in points}
    ready = dict(conn.execute(
        "SELECT i.ref_id, count(*) FROM exercises e JOIN items i ON i.id=e.item_id "
        "WHERE e.status='ready' AND e.generator_model LIKE 'course:%' GROUP BY i.ref_id"))
    ready_by_key = {k: ready.get(i, 0) for k, i in conn.execute(
        "SELECT g.key, g.id FROM grammar_points g")}
    used = {json.loads(p[0]).get("sentence_id") for p in conn.execute(
        "SELECT payload FROM exercises WHERE generator_model LIKE 'course:%'")}
    known = generator.known_lemmas(h, generator.known_words(conn, known_days))
    made = 0
    for s in conn.execute("SELECT s.*, t.key AS text_key FROM sentences s JOIN texts t ON "
                          "t.id=s.text_id ORDER BY t.ord, s.idx").fetchall():
        if made >= limit:
            break
        if s["id"] in used or len(s["hu"].split()) > MAX_WORDS or not s["en"]:
            continue
        if not re.search(r"[.!?…]\W*$", s["hu"]):
            continue                         # a title or chapter heading, not a sentence
        if morph.unknown_words(h, s["hu"], known, prefixes_ok=True):
            continue
        for g in json.loads(s["glosses"]):
            start, end = _word_at(s["hu"], g["start"])
            word = s["hu"][start:end]
            found = _point_for(h, word, order) if word else None
            if not found or ready_by_key.get(found[0], 0) >= PER_POINT:
                continue
            key, base, kind = found
            if word.casefold() == base.casefold():
                continue                     # the answer would be the word in brackets
            prompt = f"{s['hu'][:start]}{BLANK}{s['hu'][end:]} ({base})"
            payload = {
                "type": kind, "grammar_id": key, "prompt_hu": prompt, "prompt_en": s["en"],
                "full_sentence_hu": s["hu"], "base_form": base, "accepted_answers": [word],
                "hint": "", "explanation": " · ".join(
                    " ".join(x.split()) for x in g["note"].splitlines() if x.strip())[:300],
                "content_words": [], "new_words": [], "register": "te", "person": "",
                "sentence_id": s["id"], "source": s["text_key"]}
            conn.execute(
                "INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                "problems, created_at) VALUES(?, ?, ?, 'ready', ?, '[]', ?)",
                (item_of[key], kind, db.dumps(payload), f"course:{s['text_key']}",
                 db.iso(db.now())))
            ready_by_key[key] = ready_by_key.get(key, 0) + 1
            made += 1
            break                                  # one gap-fill per sentence
    return made


def _word_at(hu: str, offset: int) -> tuple[int, int]:
    """Where the whole word containing character `offset` starts and ends."""
    for m in re.finditer(r"[^\W\d_]+(?:-[^\W\d_]+)*", hu):
        if m.start() <= offset < m.end():
            return m.start(), m.end()
    return 0, 0
