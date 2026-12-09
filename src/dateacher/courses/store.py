# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeping a course in the database: its texts, sentences, questions and recordings, and
the learning items made from them.

Saving again (a re-import) updates in place by key and position, so the items, and
with them the history, stay with their sentences.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from .. import db
from ..anki.importer import store_media


def save(conn: sqlite3.Connection, course, media_dir: Path,
         cancelled=lambda: False) -> dict[str, int]:
    """Store `course` (courses.catchbudapest.Course). Call inside a transaction."""
    counts = {"texts": 0, "sentences": 0, "questions": 0, "recordings": 0}
    stamp = db.iso(db.now())
    for t in course.texts:
        if cancelled():
            raise InterruptedError
        audio = {}
        for speed, path in sorted(t.audio.items()):
            audio[speed] = store_media(media_dir, Path(path).read_bytes(),
                                       Path(path).suffix.lower())
            counts["recordings"] += 1
        row = conn.execute("SELECT id FROM texts WHERE key=?", (t.key,)).fetchone()
        values = (t.course, t.kind, t.title, t.order, db.dumps(audio), t.summary_hu, stamp)
        if row:
            text_id = row[0]
            conn.execute("UPDATE texts SET course=?, kind=?, title=?, ord=?, audio=?, "
                         "summary_hu=?, imported_at=? WHERE id=?", (*values, text_id))
        else:
            text_id = conn.execute(
                "INSERT INTO texts(course, kind, title, ord, audio, summary_hu, imported_at, "
                "key) VALUES(?, ?, ?, ?, ?, ?, ?, ?)", (*values, t.key)).lastrowid
        counts["texts"] += 1
        for idx, s in enumerate(t.sentences):
            glosses = db.dumps([asdict(g) for g in s.glosses])
            old = conn.execute("SELECT id, hu FROM sentences WHERE text_id=? AND idx=?",
                               (text_id, idx)).fetchone()
            if old:
                # A changed sentence needs aligning again.
                spans = "spans" if old[1] == s.hu else "'{}'"
                conn.execute(f"UPDATE sentences SET hu=?, literal=?, en=?, speaker=?, "
                             f"glosses=?, spans={spans} WHERE id=?",
                             (s.hu, s.literal, s.en, s.speaker, glosses, old[0]))
                sentence_id = old[0]
            else:
                sentence_id = conn.execute(
                    "INSERT INTO sentences(text_id, idx, hu, literal, en, speaker, glosses) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (text_id, idx, s.hu, s.literal, s.en, s.speaker, glosses)).lastrowid
            for direction in ("hu_en", "listen") if audio else ("hu_en",):
                conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction) "
                             "VALUES('sentence', ?, ?)", (sentence_id, direction))
            counts["sentences"] += 1
        for idx, q in enumerate(t.questions):
            conn.execute(
                "INSERT INTO questions(text_id, idx, hu, en, answer_hu) VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(text_id, idx) DO UPDATE SET hu=excluded.hu, en=excluded.en, "
                "answer_hu=excluded.answer_hu", (text_id, idx, q.hu, q.en, q.answer_hu))
            qid = conn.execute("SELECT id FROM questions WHERE text_id=? AND idx=?",
                               (text_id, idx)).fetchone()[0]
            conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction) "
                         "VALUES('question', ?, '')", (qid,))
            counts["questions"] += 1
    return counts


def texts_to_align(conn: sqlite3.Connection) -> list[tuple[int, str, str, list[tuple[int, str]]]]:
    """(text id, speed, media name, [(sentence id, hu)]) for every recording whose
    sentences have no place in it yet."""
    out = []
    for text_id, audio, kind in conn.execute("SELECT id, audio, kind FROM texts ORDER BY ord, id"):
        sentences = conn.execute("SELECT id, hu, spans, speaker FROM sentences WHERE text_id=? "
                                 "ORDER BY idx", (text_id,)).fetchall()
        if kind == "conversation":
            # The introduction is read over music before the dialogue; the aligner skips
            # that stretch itself, so only the speakers' lines are placed.
            while sentences and not sentences[0][3]:
                sentences.pop(0)
        for speed, name in json.loads(audio).items():
            if any(speed not in json.loads(s[2]) for s in sentences):
                out.append((text_id, speed, name, [(s[0], s[1]) for s in sentences]))
    return out


def set_spans(conn: sqlite3.Connection, speed: str,
              spans: list[tuple[int, float, float]]) -> None:
    """Where each sentence is in the `speed` recording: (sentence id, start s, end s)."""
    for sentence_id, start, end in spans:
        row = conn.execute("SELECT spans FROM sentences WHERE id=?", (sentence_id,)).fetchone()
        have = json.loads(row[0])
        have[speed] = [round(start, 2), round(end, 2)]
        conn.execute("UPDATE sentences SET spans=? WHERE id=?", (db.dumps(have), sentence_id))
