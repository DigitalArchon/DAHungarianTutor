# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The SQLite database: schema, migrations and small helpers.

Times are stored as ISO 8601 UTC strings. JSON columns hold lists or objects
as text. Schema changes go in MIGRATIONS, in order; PRAGMA user_version says
how many have run.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger(__name__)


def _added_words_keep_a_note(conn: sqlite3.Connection) -> None:
    """Words added from Stats or a conversation before they got a note of their own
    (stats.add_words): every import rebuilds words from their notes and would remove
    one without any, so each gets its note now."""
    from . import stats
    rows = conn.execute(
        "SELECT v.id, v.hu, v.en, v.created_at FROM vocab v WHERE v.kind='word' "
        "AND json_extract(v.choice, '$.definition') IN (?, ?) "
        "AND NOT EXISTS (SELECT 1 FROM vocab_sources s WHERE s.vocab_id=v.id)",
        ("glossed in a DATeacher exercise", "met in a conversation")).fetchall()
    for vid, hu, en, created in rows:
        conn.execute(
            "INSERT OR IGNORE INTO vocab_sources(vocab_id, origin, anki_note_id, deck, "
            "notetype, fields, hu, en, imported_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, stats.ADDED_DECK, stats.added_note_id(hu), stats.ADDED_DECK,
             stats.ADDED_NOTETYPE, dumps({"Hungarian": hu, "English": en}), hu, en, created))


def _exercises_in_plain_words(conn: sqlite3.Connection) -> None:
    """Exercises written before their hints and explanations had to be in plain words
    ("the allative ending with rounded front harmony"): the unused ones go, and the
    factory writes new ones (ai/plain.py). A course's gap-fills, written by DAHungarianTutor,
    stay."""
    import json

    from .ai.plain import JARGON
    for eid, payload in conn.execute(
            "SELECT id, payload FROM exercises WHERE status IN ('ready', 'checking') "
            "AND generator_model NOT LIKE 'course:%'").fetchall():
        try:
            p = json.loads(payload)
        except ValueError:
            continue
        if JARGON.search(f"{p.get('hint', '')} {p.get('explanation', '')}"):
            conn.execute("UPDATE exercises SET status='rejected' WHERE id=?", (eid,))


def _grammar_points_open_with_steps(conn: sqlite3.Connection) -> None:
    """A grammar point that opens once some first steps are met, not after a number of
    words (grammar/syllabus.py: opens_with)."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(grammar_points)")}
    if "opens_with" not in columns:
        conn.execute("ALTER TABLE grammar_points ADD COLUMN opens_with TEXT NOT NULL "
                     "DEFAULT '[]'")


def _reviews_count_replays(conn: sqlite3.Connection) -> None:
    """How often the learner played a card again before answering: a listening card
    answered after one hearing says more than one heard four times."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(reviews)")}
    if "replays" not in columns:
        conn.execute("ALTER TABLE reviews ADD COLUMN replays INTEGER NOT NULL DEFAULT 0")


def _grammar_points_known(conn: sqlite3.Connection) -> None:
    """A grammar point marked Known (K on one of its questions, or in Grammar lessons):
    not asked again in the lessons that pop up; the course can still practise it."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(grammar_points)")}
    if "known" not in columns:
        conn.execute("ALTER TABLE grammar_points ADD COLUMN known INTEGER NOT NULL "
                     "DEFAULT 0")


def _grammar_points_remind(conn: sqlite3.Connection) -> None:
    """A grammar point's reminder: its endings, one line for each person or form, shown
    when a card for it comes back after a miss (grammar/syllabus.py: reminder)."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(grammar_points)")}
    if "reminder" not in columns:
        conn.execute("ALTER TABLE grammar_points ADD COLUMN reminder TEXT NOT NULL "
                     "DEFAULT '[]'")


def _checker_flags_thrown_away(conn: sqlite3.Connection) -> None:
    """Exercises the checker turned down are thrown away now, not left for the learner to
    judge (grammar/review.py): those waiting in the list, never shown, go the same way."""
    rows = conn.execute(
        "SELECT f.id, f.exercise_id FROM flags f JOIN exercises e ON e.id=f.exercise_id "
        "WHERE f.reason='validator' AND f.resolution IS NULL AND e.used_at IS NULL "
        "AND NOT EXISTS(SELECT 1 FROM reviews r WHERE r.exercise_id=e.id)").fetchall()
    for flag_id, exercise_id in rows:
        conn.execute("UPDATE exercises SET status='rejected' WHERE id=?", (exercise_id,))
        conn.execute("UPDATE flags SET resolution='deleted' WHERE id=?", (flag_id,))


def _reviews_understood(conn: sqlite3.Connection) -> None:
    """A review's result can be "understood": the AI grader's middle verdict."""
    sql = conn.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND "
                       "name='reviews'").fetchone()[0]
    if "'understood'" not in sql:
        _widen_check(
            conn, "reviews", "('correct','accent','variant','wrong','skipped','introduced','anki')",
            "('correct','accent','variant','wrong','skipped','introduced','anki','understood')")


UPGRADE_NOTE = "upgrade_media_note"     # state: what migration 19 took off, to say once


def _note_media(conn: sqlite3.Connection) -> None:
    """Keep legacy media only where the old index can identify the word it belonged to."""
    from . import textnorm
    if "media" in {r[1] for r in conn.execute("PRAGMA table_info(vocab_sources)")}:
        return
    conn.execute("ALTER TABLE vocab_sources ADD COLUMN media TEXT NOT NULL DEFAULT '{}'")
    old = dict(conn.execute("SELECT anki_name, file FROM media_anki"))
    if not old:
        conn.execute("DROP TABLE media_anki")
        return
    owners: dict[str, set[tuple[int, str]]] = {}
    refs = {}
    for sid, vid, origin, fields in conn.execute(
            "SELECT id, vocab_id, origin, fields FROM vocab_sources"):
        names = {name for field in json.loads(fields).values()
                 for name in textnorm.sounds(field) + textnorm.images(field) if name in old}
        refs[sid] = (vid, names)
        for name in names:
            owners.setdefault(name, set()).add((vid, origin))
    uncertain: dict[int, set] = {}
    confirmed: dict[int, set] = {}
    for sid, (vid, names) in refs.items():
        known = {n: old[n] for n in names if len(owners[n]) == 1}
        if known:
            conn.execute("UPDATE vocab_sources SET media=? WHERE id=?", (dumps(known), sid))
            confirmed.setdefault(vid, set()).update(known.values())
        if names - known.keys():
            uncertain.setdefault(vid, set()).update(old[n] for n in names - known.keys())
    lost = {"recordings": 0, "pictures": 0}
    for vid, files in uncertain.items():
        remove = files - confirmed.get(vid, set())
        audio, images = conn.execute(
            "SELECT audio, images FROM vocab WHERE id=?", (vid,)).fetchone()
        audio, images = json.loads(audio), json.loads(images)
        kept_audio = [n for n in audio if n not in remove]
        kept_images = [n for n in images if n not in remove]
        lost["recordings"] += len(audio) - len(kept_audio)
        lost["pictures"] += len(images) - len(kept_images)
        conn.execute("UPDATE vocab SET audio=?, images=? WHERE id=?",
                     (dumps(kept_audio), dumps(kept_images), vid))
    conn.execute("DROP TABLE media_anki")
    if uncertain:
        # A normal folder rescan must be able to repair old ambiguous references.
        conn.execute("DELETE FROM state WHERE key IN "
                     "('addons_files', 'fsi_version', 'deck_version')")
    if any(lost.values()):
        # Said once in the app (gui/app.py: UPGRADE_NOTE), not only in the README.
        set_state(conn, UPGRADE_NOTE, dumps(lost))


VERB_NOTE = "verb_endings_b5_note"


def _verb_drills(conn: sqlite3.Connection) -> None:
    from .grammar.verb_upgrade import update_drills
    update_drills(conn)


MIGRATIONS: list = [
    # 1: vocabulary, its Anki sources, learning items and reviews (M1)
    """
    CREATE TABLE vocab (
        id            INTEGER PRIMARY KEY,
        key           TEXT NOT NULL UNIQUE,      -- dedupe key: normalised Hungarian
        hu            TEXT NOT NULL,             -- display form
        en            TEXT NOT NULL,             -- chosen definition
        meanings      TEXT NOT NULL DEFAULT '[]',-- every English meaning, all sources
        hu_variants   TEXT NOT NULL DEFAULT '[]',-- other accepted Hungarian forms
        pos           TEXT NOT NULL DEFAULT '',
        forms         TEXT NOT NULL DEFAULT '',  -- e.g. MagyarOK's "~ok, ~t, ~ja"
        examples      TEXT NOT NULL DEFAULT '[]',-- [{"hu": .., "en": ..}]
        audio         TEXT NOT NULL DEFAULT '[]',-- media names, best first
        images        TEXT NOT NULL DEFAULT '[]',-- media names or https URLs, best first
        kind          TEXT NOT NULL DEFAULT 'word' CHECK (kind IN ('word','phrase','letter')),
        known         INTEGER NOT NULL DEFAULT 0,
        intro_order   INTEGER NOT NULL DEFAULT 0,
        choice        TEXT NOT NULL DEFAULT '{}',-- why each winner won (shown in the word list)
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );
    CREATE TABLE vocab_sources (
        id            INTEGER PRIMARY KEY,
        vocab_id      INTEGER NOT NULL REFERENCES vocab(id) ON DELETE CASCADE,
        anki_note_id  INTEGER NOT NULL UNIQUE,
        deck          TEXT NOT NULL,
        notetype      TEXT NOT NULL,
        fields        TEXT NOT NULL,             -- the raw note fields, {name: html}
        hu            TEXT NOT NULL,
        en            TEXT NOT NULL,
        swapped       INTEGER NOT NULL DEFAULT 0,-- Hungarian was in the other field
        imported_at   TEXT NOT NULL
    );
    CREATE INDEX vocab_sources_vocab ON vocab_sources(vocab_id);
    CREATE TABLE items (
        id            INTEGER PRIMARY KEY,
        kind          TEXT NOT NULL CHECK (kind IN ('vocab','grammar','form')),
        ref_id        INTEGER NOT NULL,
        direction     TEXT NOT NULL DEFAULT '',  -- hu_en | en_hu for vocab
        fsrs_state    TEXT,                      -- NULL until introduced
        due_at        TEXT,
        introduced_at TEXT,
        suspended     INTEGER NOT NULL DEFAULT 0,
        UNIQUE (kind, ref_id, direction)
    );
    CREATE INDEX items_due ON items(due_at) WHERE fsrs_state IS NOT NULL;
    CREATE TABLE reviews (
        id            INTEGER PRIMARY KEY,
        item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
        exercise_id   INTEGER,
        shown_at      TEXT NOT NULL,
        answered_at   TEXT,
        user_answer   TEXT NOT NULL DEFAULT '',
        result        TEXT NOT NULL CHECK (result IN
                        ('correct','accent','variant','wrong','skipped','introduced','anki')),
        rating        INTEGER,
        latency_ms    INTEGER,
        grader_model  TEXT,
        hint_used     INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX reviews_item ON reviews(item_id);
    CREATE TABLE flags (
        id            INTEGER PRIMARY KEY,
        vocab_id      INTEGER REFERENCES vocab(id) ON DELETE CASCADE,
        exercise_id   INTEGER,
        reason        TEXT NOT NULL CHECK (reason IN ('user','validator','morph')),
        note          TEXT NOT NULL DEFAULT '',
        created_at    TEXT NOT NULL,
        resolution    TEXT CHECK (resolution IN ('approved','edited','deleted'))
    );
    CREATE TABLE media_anki (
        anki_name     TEXT PRIMARY KEY,          -- the file's name inside Anki
        file          TEXT NOT NULL              -- its copy in media/, by content hash
    );
    CREATE TABLE media_remote (
        url           TEXT PRIMARY KEY,
        file          TEXT,                      -- media name once downloaded
        error         TEXT NOT NULL DEFAULT '',
        tried_at      TEXT
    );
    CREATE TABLE state (
        key           TEXT PRIMARY KEY,
        value         TEXT NOT NULL
    );
    """,
    # 2: grammar points (a mirror of syllabus.yaml) and generated exercises (M3)
    """
    CREATE TABLE grammar_points (
        id             INTEGER PRIMARY KEY,
        key            TEXT NOT NULL UNIQUE,       -- the syllabus id, e.g. case_inessive
        title          TEXT NOT NULL,
        ord            INTEGER NOT NULL,
        prereqs        TEXT NOT NULL DEFAULT '[]',
        rule           TEXT NOT NULL,
        examples       TEXT NOT NULL DEFAULT '[]',
        pitfalls       TEXT NOT NULL DEFAULT '',
        exercise_types TEXT NOT NULL DEFAULT '[]',
        verified_by    TEXT NOT NULL DEFAULT '',
        in_syllabus    INTEGER NOT NULL DEFAULT 1,
        updated_at     TEXT NOT NULL
    );
    CREATE TABLE exercises (
        id               INTEGER PRIMARY KEY,
        item_id          INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
        type             TEXT NOT NULL,
        payload          TEXT NOT NULL,
        status           TEXT NOT NULL CHECK (status IN
                           ('ready','flagged','used','rejected','checking')),
        generator_model  TEXT NOT NULL DEFAULT '',
        validator_model  TEXT NOT NULL DEFAULT '',
        validator_result TEXT NOT NULL DEFAULT '{}',
        morph_ok         INTEGER,
        problems         TEXT NOT NULL DEFAULT '[]',
        created_at       TEXT NOT NULL,
        used_at          TEXT,
        audio_hash       TEXT
    );
    CREATE INDEX exercises_item ON exercises(item_id, status);
    """,
    # 3: rendered speech, by hash(text + voice) (M5)
    """
    CREATE TABLE audio_cache (
        hash          TEXT PRIMARY KEY,
        text          TEXT NOT NULL,
        voice         TEXT NOT NULL,
        path          TEXT NOT NULL,            -- media name, e.g. tts/<hash>.wav
        created_at    TEXT NOT NULL
    );
    """,
    # 4: drills for word forms missed repeatedly (M6)
    """
    CREATE TABLE forms (
        id            INTEGER PRIMARY KEY,
        grammar_key   TEXT NOT NULL,
        base          TEXT NOT NULL,             -- e.g. ló
        form          TEXT NOT NULL,             -- e.g. lovat
        prompt_hu     TEXT NOT NULL,             -- the cloze it was missed in
        prompt_en     TEXT NOT NULL DEFAULT '',
        accepted      TEXT NOT NULL DEFAULT '[]',
        audio         TEXT,
        created_at    TEXT NOT NULL,
        UNIQUE (grammar_key, base, form)
    );
    """,
    # 5: corrections that survive re-imports, and a learner's note per word
    """
    ALTER TABLE vocab ADD COLUMN note TEXT NOT NULL DEFAULT '';
    CREATE TABLE vocab_overrides (
        key           TEXT PRIMARY KEY,          -- vocab.key
        fields        TEXT NOT NULL,             -- {"hu", "en", "meanings", "examples", "note"}
        source        TEXT NOT NULL,             -- user | ai-review
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );
    """,
    # 6: how a lesson was given (a listening miss isn't a missed form)
    """
    ALTER TABLE reviews ADD COLUMN mode TEXT NOT NULL DEFAULT '';
    """,
    # 7: a deck's misspelt headword that a correction showed to be another word
    """
    CREATE TABLE vocab_aliases (
        key           TEXT PRIMARY KEY,          -- what the deck's note maps to (viz)
        target        TEXT NOT NULL,             -- the word it is (víz)
        hu            TEXT NOT NULL DEFAULT ''   -- the corrected Hungarian
    );
    """,
    # 8: courses (stories and conversations you own) and learning their sentences
    lambda conn: _courses(conn),
    # 9: the AI's fuller explanation of a card ("I don't know", Explain), kept
    """
    CREATE TABLE explanations (
        key           TEXT PRIMARY KEY,          -- vocab:12, exercise:7, sentence:40
        body          TEXT NOT NULL,             -- {meaning, structure, examples, watch_out}
        model         TEXT NOT NULL,
        created_at    TEXT NOT NULL
    );
    """,
    # 10: DAHungarianTutor's own deck: each card's content, laid over the decks' every import
    """
    CREATE TABLE deck_cards (
        key           TEXT PRIMARY KEY,          -- vocab.key
        card          TEXT NOT NULL,             -- its id in resources/deck.jsonl
        fields        TEXT NOT NULL,             -- {hu, en, meanings, pos, forms, note, examples}
        version       TEXT NOT NULL
    );
    """,
    # 11: a deck card is found by its note (a word's key can change: hat -> hat#verb)
    """
    CREATE INDEX deck_cards_card ON deck_cards(card);
    """,
    # 12: a note is known by its deck and its id: another deck's file can't take a
    # note over by giving one of its own the same id
    """
    CREATE TABLE vocab_sources_new (
        id            INTEGER PRIMARY KEY,
        vocab_id      INTEGER NOT NULL REFERENCES vocab(id) ON DELETE CASCADE,
        origin        TEXT NOT NULL,             -- the note's top-level deck
        anki_note_id  INTEGER NOT NULL,
        deck          TEXT NOT NULL,
        notetype      TEXT NOT NULL,
        fields        TEXT NOT NULL,             -- the raw note fields, {name: html}
        hu            TEXT NOT NULL,
        en            TEXT NOT NULL,
        swapped       INTEGER NOT NULL DEFAULT 0,-- Hungarian was in the other field
        imported_at   TEXT NOT NULL,
        UNIQUE (origin, anki_note_id)
    );
    INSERT INTO vocab_sources_new(id, vocab_id, origin, anki_note_id, deck, notetype, fields,
                                  hu, en, swapped, imported_at)
        SELECT id, vocab_id,
               CASE WHEN instr(deck, '::') THEN substr(deck, 1, instr(deck, '::') - 1)
                    ELSE deck END,
               anki_note_id, deck, notetype, fields, hu, en, swapped, imported_at
        FROM vocab_sources;
    DROP TABLE vocab_sources;
    ALTER TABLE vocab_sources_new RENAME TO vocab_sources;
    CREATE INDEX vocab_sources_vocab ON vocab_sources(vocab_id);
    """,
    # 13: words you added before they kept a note of their own
    _added_words_keep_a_note,
    # 14: exercises that explained in grammar-book words go (new ones are written plainly)
    _exercises_in_plain_words,
    # 15: a grammar point that opens once some first steps are met (polite or informal)
    _grammar_points_open_with_steps,
    # 16: how often a card was played again before it was answered
    _reviews_count_replays,
    # 17: a grammar point marked Known
    _grammar_points_known,
    # 18: the checker's turned-down exercises thrown away, not listed
    _checker_flags_thrown_away,
    # 19: recordings and pictures belong to individual source notes
    _note_media,
    # 20: an answer a Hungarian would understand, mistakes and all (the AI grader)
    _reviews_understood,
    # 21: each deck's words apart (the same word in two decks is two cards)
    lambda conn: _words_by_deck(conn),
    # 22: keep the deck sources, share one card and its progress.
    lambda conn: _shared_cards(conn),
    # 23: recordings no person has checked yet (the deck's computer voices a transcriber
    # couldn't confirm): shown with a mark until reviewed.
    "CREATE TABLE IF NOT EXISTS unsure_audio (name TEXT PRIMARY KEY)",
    # 24: combine spellings that earlier versions kept on separate study cards.
    lambda conn: _shared_cards(conn),
    # 25: a grammar point's reminder of its endings, for a card missed before
    _grammar_points_remind,
    # 26: refresh saved verb prompts and retire the drills no longer taught.
    _verb_drills,
]

_COURSES = """
    CREATE TABLE texts (
        id            INTEGER PRIMARY KEY,
        key           TEXT NOT NULL UNIQUE,      -- short-stories/1.1, audio-course/01
        course        TEXT NOT NULL,
        kind          TEXT NOT NULL,             -- story | conversation | examples
        title         TEXT NOT NULL,
        ord           INTEGER NOT NULL,          -- reading order within its course
        audio         TEXT NOT NULL DEFAULT '{}',-- {"normal"|"medium"|"slow": media name}
        summary_hu    TEXT NOT NULL DEFAULT '',
        coverage      REAL,                      -- share of its words the learner knows
        imported_at   TEXT NOT NULL
    );
    CREATE TABLE sentences (
        id            INTEGER PRIMARY KEY,
        text_id       INTEGER NOT NULL REFERENCES texts(id) ON DELETE CASCADE,
        idx           INTEGER NOT NULL,
        hu            TEXT NOT NULL,
        literal       TEXT NOT NULL DEFAULT '',  -- morpheme by morpheme (flat-his-in)
        en            TEXT NOT NULL DEFAULT '',
        speaker       TEXT NOT NULL DEFAULT '',
        glosses       TEXT NOT NULL DEFAULT '[]',-- [{start, end, kind, note}]
        spans         TEXT NOT NULL DEFAULT '{}',-- {speed: [start_s, end_s]} in its audio
        UNIQUE (text_id, idx)
    );
    CREATE TABLE questions (
        id            INTEGER PRIMARY KEY,
        text_id       INTEGER NOT NULL REFERENCES texts(id) ON DELETE CASCADE,
        idx           INTEGER NOT NULL,
        hu            TEXT NOT NULL,
        en            TEXT NOT NULL DEFAULT '',
        answer_hu     TEXT NOT NULL,
        UNIQUE (text_id, idx)
    );
"""


OUR_DECK = "DAHungarianTutor"           # the deck of everything that ships: our cards, FSI
BUILT_IN_ORIGINS = ("DATeacher", "Hungarian FSI I Vocab and Basic Sentences")
SEPARATE_DECKS = 21                     # the first version that keeps each deck apart
FRESH_NOTE = "fresh_start_note"         # state: where the old profile was saved, to say once


def _shared_cards(conn: sqlite3.Connection) -> None:
    from . import shared
    shared.migrate(conn)


def _words_by_deck(conn: sqlite3.Connection) -> None:
    """Each word belongs to one deck, and is unique within it, not across decks: the same
    word in two decks is two cards. So are corrections. (A profile from before this is
    set aside whole and started afresh, connect(); this carries rows over for any other
    database: a word goes to its first source's deck, the built-in ones to ours.) What is
    in place already is left as it is."""
    def has(table: str, column: str) -> bool:
        return any(r[1] == column for r in conn.execute(f"PRAGMA table_info({table})"))

    if not has("vocab", "deck"):
        _vocab_by_deck(conn)
    if not has("vocab_overrides", "deck"):
        _overrides_by_deck(conn)
    # A recordings-only add-on's notes (the dictionary): no words of their own, they lend
    # their recordings to the same word in any deck, at every import.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS lent_notes (
            origin        TEXT NOT NULL,
            anki_note_id  INTEGER NOT NULL,
            deck          TEXT NOT NULL,
            notetype      TEXT NOT NULL,
            fields        TEXT NOT NULL,
            media         TEXT NOT NULL DEFAULT '{}',
            imported_at   TEXT NOT NULL,
            PRIMARY KEY (origin, anki_note_id)
        )""")


def _vocab_by_deck(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE vocab_new (
            id            INTEGER PRIMARY KEY,
            deck          TEXT NOT NULL DEFAULT 'DAHungarianTutor',  -- its deck (OUR_DECK: ours)
            key           TEXT NOT NULL,             -- normalised Hungarian, unique in its deck
            hu            TEXT NOT NULL,
            en            TEXT NOT NULL,
            meanings      TEXT NOT NULL DEFAULT '[]',
            hu_variants   TEXT NOT NULL DEFAULT '[]',
            pos           TEXT NOT NULL DEFAULT '',
            forms         TEXT NOT NULL DEFAULT '',
            examples      TEXT NOT NULL DEFAULT '[]',
            audio         TEXT NOT NULL DEFAULT '[]',
            images        TEXT NOT NULL DEFAULT '[]',
            kind          TEXT NOT NULL DEFAULT 'word' CHECK (kind IN ('word','phrase','letter')),
            known         INTEGER NOT NULL DEFAULT 0,
            intro_order   INTEGER NOT NULL DEFAULT 0,
            choice        TEXT NOT NULL DEFAULT '{}',
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL,
            note          TEXT NOT NULL DEFAULT '',
            UNIQUE (deck, key)
        )""")
    builtin = ",".join("?" * len(BUILT_IN_ORIGINS))
    conn.execute(f"""
        INSERT INTO vocab_new (id, deck, key, hu, en, meanings, hu_variants, pos, forms,
            examples, audio, images, kind, known, intro_order, choice, created_at, updated_at,
            note)
        SELECT v.id, coalesce((SELECT CASE WHEN s.origin IN ({builtin}) THEN ? ELSE s.origin END
                               FROM vocab_sources s WHERE s.vocab_id=v.id
                               ORDER BY s.anki_note_id < 0 DESC, s.id LIMIT 1), ?),
            v.key, v.hu, v.en, v.meanings, v.hu_variants, v.pos, v.forms, v.examples, v.audio,
            v.images, v.kind, v.known, v.intro_order, v.choice, v.created_at, v.updated_at,
            v.note
        FROM vocab v""", (*BUILT_IN_ORIGINS, OUR_DECK, OUR_DECK))
    conn.execute("DROP TABLE vocab")
    conn.execute("ALTER TABLE vocab_new RENAME TO vocab")
    conn.execute("CREATE INDEX vocab_key ON vocab(key)")


def _overrides_by_deck(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE vocab_overrides_new (
            deck          TEXT NOT NULL,             -- vocab.deck
            key           TEXT NOT NULL,             -- vocab.key
            fields        TEXT NOT NULL,             -- {"hu", "en", "meanings", "examples", "note"}
            source        TEXT NOT NULL,             -- user | ai-review
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL,
            PRIMARY KEY (deck, key)
        )""")
    conn.execute("""
        INSERT INTO vocab_overrides_new (deck, key, fields, source, created_at, updated_at)
        SELECT coalesce((SELECT v.deck FROM vocab v WHERE v.key=o.key ORDER BY v.id LIMIT 1),
                        ?), o.key, o.fields, o.source, o.created_at, o.updated_at
        FROM vocab_overrides o""", (OUR_DECK,))
    conn.execute("DROP TABLE vocab_overrides")
    conn.execute("ALTER TABLE vocab_overrides_new RENAME TO vocab_overrides")


def _courses(conn: sqlite3.Connection) -> None:
    _widen_check(conn, "items", "('vocab','grammar','form')",
                 "('vocab','grammar','form','sentence','question')")
    for statement in _split(_COURSES):
        conn.execute(statement)


def _widen_check(conn: sqlite3.Connection, table: str, old: str, new: str) -> None:
    """Allow more values in a CHECK (x IN ...). SQLite can't alter a constraint, and
    rebuilding a table that others reference would cascade-delete their rows; widening
    a CHECK changes nothing stored, so it may be edited in place (sqlite.org/lang_altertable,
    "Making Other Kinds Of Table Schema Changes")."""
    sql = conn.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",
                       (table,)).fetchone()[0]
    if old not in sql:
        raise sqlite3.DatabaseError(f"{table}: no {old} to widen")
    version = conn.execute("PRAGMA schema_version").fetchone()[0]
    conn.execute("PRAGMA writable_schema=ON")
    try:
        conn.execute("UPDATE sqlite_schema SET sql=? WHERE type='table' AND name=?",
                     (sql.replace(old, new), table))
        conn.execute(f"PRAGMA schema_version={version + 1}")
    finally:
        conn.execute("PRAGMA writable_schema=OFF")


def now() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime | None) -> str | None:
    return None if dt is None else dt.astimezone(UTC).isoformat(timespec="seconds")


def parse_iso(text: str | None) -> datetime | None:
    return None if not text else datetime.fromisoformat(text)


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def connect(path: Path | None = None, timeout: float = 1.0) -> sqlite3.Connection:
    """Open (and migrate) the database.

    `timeout` is how long a statement waits for another process's write lock.
    The GUI keeps it short; the importer, which holds that lock, uses longer.
    """
    path = path or paths.database_file()
    paths.ensure_dir(path.parent)
    if path.parent == paths.data_dir():
        paths.make_private(path.parent)
    _private(path)
    conn = sqlite3.connect(path, timeout=timeout, isolation_level=None)
    conn.row_factory = sqlite3.Row
    _wal(conn, timeout)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if 0 < version < SEPARATE_DECKS and path == paths.database_file():
            conn = _fresh_start(conn, path, timeout)
            version = 0
        if 0 < version < len(MIGRATIONS) and path == paths.database_file():
            # An upgrade can change or remove what's there (migration 19 unlinks media
            # it can't place): a copy from before it, beside the import ones.
            backup(conn, paths.backups_dir())
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _fresh_start(conn: sqlite3.Connection, path: Path, timeout: float) -> sqlite3.Connection:
    """A word list from before each deck was kept apart is saved whole, then set aside,
    and a new one starts: its words were merged across decks in a way this version
    can't take apart. The copy is kept in its own folder (no later backup rotates it
    away); the app says once where it is (FRESH_NOTE)."""
    saved = backup(conn, paths.backups_dir() / "before-separate-decks", keep=1000)
    conn.close()
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    _private(path)
    conn = sqlite3.connect(path, timeout=timeout, isolation_level=None)
    conn.row_factory = sqlite3.Row
    _wal(conn, timeout)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    migrate(conn)
    set_state(conn, FRESH_NOTE, str(saved))
    return conn


def merge_wal(path: Path | None = None, timeout: float = 1.0) -> tuple[int, int, int] | None:
    """Write the WAL (dateacher.db-wal, where every change goes first) back into the
    database file and empty it, so the file alone is complete: a copy of it then holds
    everything. (busy, frames, frames merged), as SQLite says; None if there's no
    database. Disk I/O: never on the GUI thread without a limit (merge_before_exit)."""
    path = path or paths.database_file()
    if not path.exists():
        return None
    conn = sqlite3.connect(path, timeout=timeout, isolation_level=None)
    try:
        return tuple(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
    finally:
        conn.close()


def merge_before_exit(path: Path | None = None, limit: float = 2.0) -> bool:
    """On quitting: merge the WAL, waiting at most `limit` seconds. On a thread of its
    own, so a home on a share that stopped answering can't hold the exit: the caller
    exits anyway, and nothing is lost (the next start reads the WAL). True if merged."""
    result: list = []

    def work() -> None:
        try:
            result.append(merge_wal(path, timeout=min(1.0, limit / 2)))
        except sqlite3.Error as exc:
            log.info("merging the WAL on exit: %s", exc)

    thread = threading.Thread(target=work, name="dateacher-merge", daemon=True)
    thread.start()
    thread.join(limit)
    done = bool(result) and result[0] is not None and result[0][0] == 0
    if not done:
        log.info("quitting without merging the WAL: the next start goes on from it")
    return done


def _private(path: Path) -> None:
    """The database and its -wal and -shm files are yours alone. SQLite gives the last
    two the database's own mode, so a new database is made 0600 before SQLite opens it,
    and files left more open by an older version are tightened."""
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    for name in (path.name, path.name + "-wal", path.name + "-shm"):
        paths.make_private(path.with_name(name), 0o600)


def _wal(conn: sqlite3.Connection, timeout: float) -> None:
    """Switch to WAL once. The switch doesn't wait on SQLite's busy timeout when another
    connection is opening the same new file at that moment, so it's retried here."""
    deadline = time.monotonic() + max(timeout, 0.5)
    while True:
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                return
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


class NewerDatabase(Exception):
    """The database was made by a newer DAHungarianTutor, whose changes this one doesn't know."""

    def __init__(self, version: int):
        super().__init__(
            "Your word list was saved by a newer version of DAHungarianTutor, so this version "
            "can't use it safely. Start the newer version again (or update this one). "
            f"(Its database is at version {version}; this one knows up to {len(MIGRATIONS)}.)")


def migrate(conn: sqlite3.Connection, target: int | None = None) -> None:
    target = len(MIGRATIONS) if target is None else target
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        raise NewerDatabase(version)
    if version == target:
        return
    # A table rebuild (migration 21) must not cascade-delete what references it; foreign
    # keys can't be switched in a transaction, so they're off for the run and checked
    # before it commits (sqlite.org/lang_altertable, "Making Other Kinds Of Table Schema
    # Changes").
    keys_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        _migrate(conn, target)
    finally:
        conn.execute(f"PRAGMA foreign_keys={'ON' if keys_on else 'OFF'}")


def _migrate(conn: sqlite3.Connection, target: int) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Read again under the write lock: another connection (the importer, a worker)
        # may have migrated while this one waited for it.
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise NewerDatabase(version)
        for number, script in enumerate(MIGRATIONS[version:target], start=version + 1):
            if callable(script):
                script(conn)
            else:
                for statement in _split(script):
                    conn.execute(statement)
            conn.execute(f"PRAGMA user_version={number}")
        broken = conn.execute("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise sqlite3.IntegrityError(f"the upgrade would break {len(broken)} references")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _split(script: str) -> Iterable[str]:
    # executescript() would commit our transaction; run statement by statement.
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                yield buf
            buf = ""
    if buf.strip():
        yield buf


def problem(conn: sqlite3.Connection) -> str:
    """'' if SQLite finds the database sound (its quick check), else what it found."""
    try:
        found = [row[0] for row in conn.execute("PRAGMA quick_check(3)")]
    except sqlite3.OperationalError:
        raise                       # busy, or the disk: not damage
    except sqlite3.DatabaseError as exc:
        return str(exc)             # so damaged the check itself can't finish
    return "" if found == ["ok"] else "; ".join(found)


def backup(conn: sqlite3.Connection, folder: Path, keep: int = 3) -> Path:
    """Copy the database into `folder` as it is now, readable only by you; the `keep`
    newest copies stay. SQLite's backup API makes a consistent copy even while
    another connection writes; it is written under a temporary name and then moved
    into place, so a killed import never leaves half a copy in the place of one."""
    paths.ensure_dir(folder)
    prefix = f".dateacher-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}-"
    fd, filename = tempfile.mkstemp(dir=folder, prefix=prefix, suffix=".part")
    os.close(fd)
    part = Path(filename)
    target = part.with_name(part.stem[1:] + ".db")
    try:
        copy = sqlite3.connect(part)
        try:
            conn.backup(copy)
            # One file, not a database waiting for its -wal and -shm.
            copy.execute("PRAGMA journal_mode=DELETE")
        finally:
            copy.close()
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    for old in sorted(folder.glob("dateacher-*.db"))[:-keep]:
        old.unlink(missing_ok=True)
    return target


class transaction:
    """`with transaction(conn): ...` — BEGIN IMMEDIATE / COMMIT / ROLLBACK."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        self.nested = self.conn.in_transaction
        self.conn.execute("SAVEPOINT nested" if self.nested else "BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.nested:
            if exc_type:
                self.conn.execute("ROLLBACK TO nested")
            self.conn.execute("RELEASE nested")
        else:
            self.conn.execute("ROLLBACK" if exc_type else "COMMIT")


def get_state(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO state(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
