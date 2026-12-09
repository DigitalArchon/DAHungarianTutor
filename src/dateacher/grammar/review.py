# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The review list (design doc §9): what a person decides about.

Items come here when the dictionary rejects a word or the learner presses F
("seems wrong"). Flagged exercises never reach the learner unless approved.

An exercise the checker (validator) finds wrong, or couldn't check, isn't left for a
learner to judge: it's thrown away before it's ever shown and the point gets a new one
(throw_away). The list says how many, and shows them on request (thrown_away), so
nothing is dropped unseen. One the learner had already been shown stays in the list.

Export writes a list to go through with a Hungarian speaker
(Markdown to read, CSV to mark); import reads their marks back:
  ok / ✅          approve
  awkward / 🟡     keep it in the list, with their note
  wrong / ❌       delete
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .. import corrections, db, explain, paths
from .generator import shape_problems

MARKS_OK = {"ok", "✅", "approve", "approved", "yes", "y"}
MARKS_AWKWARD = {"awkward", "🟡", "unsure", "?"}
MARKS_WRONG = {"wrong", "❌", "delete", "no", "n", "x"}


@dataclass
class Entry:
    flag_id: int
    reason: str                  # user | validator | morph
    note: str
    created_at: str
    exercise_id: int | None
    vocab_id: int | None
    what: str                    # grammar point title or the word
    prompt: str
    answers: list[str]
    english: str
    explanation: str
    generator: str
    validator: str
    sentence: str = ""           # an exercise's full sentence (what its audio says)
    exercise_type: str = ""


def open_entries(conn: sqlite3.Connection) -> list[Entry]:
    return _entries(conn, "f.resolution IS NULL", "f.id")


THROWN = "f.reason = 'validator' AND f.resolution = 'deleted' AND f.exercise_id IS NOT NULL"


def thrown_away(conn: sqlite3.Connection) -> list[Entry]:
    """Exercises the checker found wrong (or couldn't check), thrown away: newest first."""
    return _entries(conn, THROWN, "f.id DESC")


def count_thrown_away(conn: sqlite3.Connection) -> int:
    return conn.execute(f"SELECT count(*) FROM flags f WHERE {THROWN}").fetchone()[0]


def shown(conn: sqlite3.Connection, exercise_id: int) -> bool:
    """Whether the learner has been asked this exercise."""
    row = conn.execute(
        "SELECT used_at IS NOT NULL OR EXISTS(SELECT 1 FROM reviews WHERE exercise_id=?) "
        "FROM exercises WHERE id=?", (exercise_id, exercise_id)).fetchone()
    return bool(row and row[0])


def throw_away(conn: sqlite3.Connection, exercise_id: int, why: str) -> bool:
    """The checker found an exercise wrong (or couldn't check it): thrown away, with
    the reason kept for the list's "thrown away" view; True. One the learner has
    already been shown isn't thrown away quietly: False, and the caller lists it."""
    if shown(conn, exercise_id):
        return False
    conn.execute("UPDATE exercises SET status='rejected' WHERE id=?", (exercise_id,))
    conn.execute("INSERT INTO flags(exercise_id, reason, note, created_at, resolution) "
                 "VALUES(?, 'validator', ?, ?, 'deleted')",
                 (exercise_id, why[:1000], db.iso(db.now())))
    return True


def _entries(conn: sqlite3.Connection, where: str, order: str) -> list[Entry]:
    out = []
    for r in conn.execute(
        f"""SELECT f.id, f.reason, f.note, f.created_at, f.exercise_id, f.vocab_id,
                  e.payload, e.generator_model, e.validator_model, g.title,
                  v.hu, v.en, v.meanings
           FROM flags f
           LEFT JOIN exercises e ON e.id = f.exercise_id
           LEFT JOIN items i ON i.id = e.item_id
           LEFT JOIN grammar_points g ON g.id = i.ref_id
           LEFT JOIN vocab v ON v.id = f.vocab_id
           WHERE {where} ORDER BY {order}"""):
        if r["exercise_id"] is not None and r["payload"]:
            p = json.loads(r["payload"])
            out.append(Entry(r["id"], r["reason"], r["note"], r["created_at"], r["exercise_id"],
                             None, r["title"] or p.get("grammar_id", ""),
                             p.get("prompt_hu") or p.get("prompt_en", ""),
                             p.get("accepted_answers", []), p.get("prompt_en", ""),
                             p.get("explanation", ""), r["generator_model"] or "",
                             r["validator_model"] or "", p.get("full_sentence_hu", ""),
                             p.get("type", "")))
        elif r["vocab_id"] is not None and r["hu"] is not None:
            out.append(Entry(r["id"], r["reason"], r["note"], r["created_at"], None,
                             r["vocab_id"], r["hu"], r["hu"], json.loads(r["meanings"]),
                             r["en"], "", "", ""))
    return out


def count_open(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM flags WHERE resolution IS NULL").fetchone()[0]


def _resolve(conn: sqlite3.Connection, flag_id: int, resolution: str, note: str = "") -> None:
    if note:
        conn.execute("UPDATE flags SET resolution=?, note=trim(note || ' | ' || ?) WHERE id=?",
                     (resolution, note, flag_id))
    else:
        conn.execute("UPDATE flags SET resolution=? WHERE id=?", (resolution, flag_id))


def approve(conn: sqlite3.Connection, entry: Entry, note: str = "") -> None:
    with db.transaction(conn):
        _approve(conn, entry, note)


def _approve(conn: sqlite3.Connection, entry: Entry, note: str) -> None:
    if entry.exercise_id is not None:
        # A used exercise stays used; a held-back one is released.
        conn.execute("UPDATE exercises SET status = CASE WHEN used_at IS NULL "
                     "THEN 'ready' ELSE 'used' END WHERE id=?", (entry.exercise_id,))
    _resolve(conn, entry.flag_id, "approved", note)


def delete(conn: sqlite3.Connection, entry: Entry, note: str = "") -> None:
    with db.transaction(conn):
        _delete(conn, entry, note)


def _delete(conn: sqlite3.Connection, entry: Entry, note: str) -> None:
    if entry.exercise_id is not None:
        conn.execute("UPDATE exercises SET status='rejected' WHERE id=?",
                     (entry.exercise_id,))
    elif entry.vocab_id is not None:
        # A word whose data is wrong is taken out of lessons, not deleted: its
        # sources stay, and re-importing a fixed deck brings it back as it should be.
        conn.execute("UPDATE items SET suspended=1 WHERE kind='vocab' AND ref_id=?",
                     (entry.vocab_id,))
    _resolve(conn, entry.flag_id, "deleted", note)


def bring_back(conn: sqlite3.Connection, vocab_id: int) -> None:
    """Undo Delete on a word: it's asked again, where its schedule left off."""
    conn.execute("UPDATE items SET suspended=0 WHERE kind='vocab' AND ref_id=?", (vocab_id,))


def _edited(p: dict, fields: dict) -> dict:
    p = dict(p)
    for key in ("prompt_hu", "prompt_en", "full_sentence_hu", "accepted_answers",
                "explanation"):
        if key in fields:
            p[key] = fields[key]
    if p.get("type") in ("cloze_suffix", "cloze_verb"):
        # The dictionary form typed endings are added to is the one in brackets.
        base = re.search(r"\(([^()]*)\)\s*$", p.get("prompt_hu", ""))
        if base:
            p["base_form"] = base.group(1).strip()
    p["edited_by_person"] = True
    return p


def edit_problems(conn: sqlite3.Connection, entry: Entry, fields: dict) -> list[str]:
    """What would make the edited item unusable in a lesson (a gap-fill with no blank or
    no answers, a word with no English). A person's wording is otherwise theirs."""
    if entry.exercise_id is not None:
        row = conn.execute("SELECT payload FROM exercises WHERE id=?",
                           (entry.exercise_id,)).fetchone()
        return shape_problems(_edited(json.loads(row[0]), fields)) if row else []
    if "en" in fields and not fields["en"].strip():
        return ["the word needs its English"]
    return []


def edit(conn: sqlite3.Connection, entry: Entry, fields: dict) -> None:
    """Save a person's corrections. Exercises: prompt_hu, prompt_en, full_sentence_hu,
    accepted_answers, explanation. Words: en, meanings. Raises ValueError, saving
    nothing, if edit_problems finds any."""
    problems = edit_problems(conn, entry, fields)
    if problems:
        raise ValueError("; ".join(problems))
    with db.transaction(conn):
        if entry.exercise_id is not None:
            row = conn.execute("SELECT payload, used_at FROM exercises WHERE id=?",
                               (entry.exercise_id,)).fetchone()
            spoken = json.loads(row[0]).get("full_sentence_hu", "")
            p = _edited(json.loads(row[0]), fields)
            # A changed sentence is spoken again: the old audio would say the old one.
            audio = "" if p.get("full_sentence_hu", "") == spoken else None
            conn.execute("UPDATE exercises SET payload=?, status=?, audio_hash=CASE WHEN ? "
                         "IS NULL THEN NULL ELSE audio_hash END WHERE id=?",
                         (db.dumps(p), "used" if row[1] else "ready", audio,
                          entry.exercise_id))
            explain.forget(conn, f"exercise:{entry.exercise_id}")
        elif entry.vocab_id is not None:
            # A correction, kept over re-imports.
            corrections.set_fields(conn, entry.vocab_id, fields, "user")
        _resolve(conn, entry.flag_id, "edited")


# -- export and import ---------------------------------------------------------------------

COLUMNS = ["flag", "kind", "point_or_word", "prompt", "answers", "english", "issue",
           "mark", "note"]


def cell(text: str) -> str:
    """Text for a spreadsheet cell: one starting like a formula (=, +, -, @) is kept as
    text, so a model's words never run as a formula when the sheet is opened."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def uncell(text: str) -> str:
    """A cell's text as written by cell(), the spreadsheet's trimming aside."""
    text = text.strip()
    return text[1:] if text[:1] == "'" and text[1:2] in ("=", "+", "-", "@") else text


def export_csv(conn: sqlite3.Connection, path: Path) -> int:
    entries = open_entries(conn)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    for e in entries:
        w.writerow([e.flag_id, "exercise" if e.exercise_id else "word"]
                   + [cell(t) for t in (e.what, e.prompt, " | ".join(e.answers), e.english,
                                        e.note)] + ["", ""])
    paths.atomic_write(path, buf.getvalue().encode("utf-8"))
    return len(entries)


def export_markdown(conn: sqlite3.Connection, path: Path) -> int:
    entries = open_entries(conn)
    lines = ["# DAHungarianTutor: items to check", "",
             "For each item: is the Hungarian right and natural, and are the answers right?",
             "Mark it ok ✅, awkward 🟡 or wrong ❌, with a note if you like.", ""]
    for e in entries:
        kind = "Exercise" if e.exercise_id else "Word"
        lines += [f"## {e.flag_id}. {kind}: {e.what}", "",
                  f"- **Prompt:** {e.prompt}",
                  f"- **Answers:** {' | '.join(e.answers)}"]
        if e.english and e.english != e.prompt:
            lines.append(f"- **English:** {e.english}")
        if e.explanation:
            lines.append(f"- **Explanation:** {e.explanation}")
        lines += [f"- **Why it's here:** {e.reason}: {e.note}", "- **Mark:** ", ""]
    paths.atomic_write(path, "\n".join(lines).encode("utf-8"))
    return len(entries)


def decode_sheet(data: bytes) -> str:
    """A CSV as a spreadsheet saved it: UTF-8 (with or without a BOM), or a Hungarian
    Windows Excel's cp1250."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1250", errors="replace")


def sheet_rows(text: str) -> csv.DictReader:
    """Rows of a CSV whose separator may be ',' or, from a Hungarian Excel, ';'."""
    header = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=header.count)
    return csv.DictReader(io.StringIO(text), delimiter=delimiter)


def _same(entry: Entry, row: dict) -> bool:
    """Whether a sheet's row is about this entry: the same flag number in another profile
    (or after the list changed) is about something else."""
    def flat(text: str) -> str:
        return " ".join(uncell(text or "").split())
    kind = "exercise" if entry.exercise_id else "word"
    return ((row.get("kind") or "").strip() == kind
            and flat(row.get("point_or_word")) == flat(entry.what)
            and flat(row.get("prompt")) == flat(entry.prompt))


def import_marks(conn: sqlite3.Connection, text: str) -> dict[str, int]:
    """Apply a marked CSV (from export_csv), all of it or (the database busy: raises
    sqlite3.OperationalError) none. Returns how many of each were done."""
    done = {"approved": 0, "deleted": 0, "kept": 0, "skipped": 0, "unmatched": 0}
    entries = {e.flag_id: e for e in open_entries(conn)}
    with db.transaction(conn):
        for row in sheet_rows(text):
            try:
                entry = entries.get(int(row.get("flag") or 0))
            except ValueError:
                entry = None
            mark = (row.get("mark") or "").strip().lower()
            note = (row.get("note") or "").strip()
            if not mark:
                done["skipped"] += 1
            elif entry is None or not _same(entry, row):
                done["unmatched"] += 1
            elif mark in MARKS_OK:
                _approve(conn, entry, note)
                done["approved"] += 1
            elif mark in MARKS_WRONG:
                _delete(conn, entry, note)
                done["deleted"] += 1
            elif mark in MARKS_AWKWARD:
                if note:
                    conn.execute("UPDATE flags SET note=trim(note || ' | ' || ?) WHERE id=?",
                                 (note, entry.flag_id))
                done["kept"] += 1
            else:
                done["skipped"] += 1
    return done


def model_stats(conn: sqlite3.Connection) -> list[tuple[str, int, int]]:
    """(generator model, exercises written, of which flagged), most used first."""
    return [tuple(r) for r in conn.execute(
        """SELECT generator_model, count(*),
                  sum(EXISTS(SELECT 1 FROM flags f WHERE f.exercise_id = e.id))
           FROM exercises e WHERE generator_model != '' GROUP BY generator_model
           ORDER BY count(*) DESC""")]
