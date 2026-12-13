# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lessons from a course: a story's or conversation's sentence (met once by copying it,
then translated into English or written from dictation) and comprehension questions."""

from __future__ import annotations

import json
import sqlite3

from ..lessons import Lesson
from . import progress

TEXT_LIMIT = 4000       # characters of a text the grader is given for a question


def _stability(item: sqlite3.Row) -> float | None:
    return json.loads(item["fsrs_state"]).get("stability") if item["fsrs_state"] else None


def glossary(hu: str, glosses: list[dict], limit: int = 6) -> list[str]:
    """The book's notes on the sentence's suffixes, prefixes and words: "lakásában: -ban,
    in ..." (the marked part shown in its word)."""
    out = []
    for g in glosses[:limit]:
        start = hu.rfind(" ", 0, g["start"]) + 1
        end = len(hu) if (stop := hu.find(" ", g["end"])) < 0 else stop
        word = hu[start:end].strip(".,!?;:–\"'„”")
        # The book's lines (affix, meaning, name, vowel class) kept apart: run together,
        # "meaning: in; flat becomes in his flat inessive suffix" reads as one phrase.
        lines = [" ".join(line.split()) for line in g["note"].splitlines() if line.strip()]
        out.append(f"{word}: {' · '.join(lines)}")
    return out


def build_sentence(conn: sqlite3.Connection, item_id: int, new: bool = False) -> Lesson:
    item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    s = conn.execute("SELECT s.*, t.title, t.kind AS text_kind FROM sentences s JOIN texts t "
                     "ON t.id=s.text_id WHERE s.id=?", (item["ref_id"],)).fetchone()
    glosses = json.loads(s["glosses"])
    # "Conversation 3" names itself; a story chapter or a verb's page doesn't.
    kind = {"story": "story · ", "examples": "verbs · "}.get(s["text_kind"], "")
    where = f"{kind}{s['title']}"
    literal = f"Word by word: {s['literal']}" if s["literal"] else ""
    more = ([literal] if literal else []) + glossary(s["hu"], glosses)
    said = f"{s['speaker']}: " if s["speaker"] else ""
    common = dict(item_id=item_id, vocab_id=None, hu=s["hu"], en=s["en"], more=more,
                  audio=progress.sentence_audio(conn, s["id"], _stability(item)))
    explanation = s["hu"] + (f" = {s['en']}" if s["en"] else "")
    if literal:
        explanation += f"\n{literal}"
    if new:
        # Met by reading and hearing it, not by copying it out: a story's sentences are
        # long for a quick lesson. Enter (or closing it) counts as met.
        instruction = "Read the new sentence" + (" and listen" if common["audio"] else "")
        return Lesson(mode="read", prompt=said + s["hu"], instruction=instruction,
                      tag=f"new · {where}", accepted=[s["hu"]],
                      english_answer=False, explanation=literal, **common)
    if item["direction"] == "listen":
        return Lesson(mode="listen", prompt="Listen",
                      instruction="Type the sentence you hear (Ctrl+Space plays it again)",
                      tag=f"listening · {where}", accepted=[s["hu"]], english_answer=False,
                      explanation=explanation, **common)
    return Lesson(mode="hu_en", prompt=said + s["hu"], instruction="Say it in English",
                  tag=f"{where}", accepted=[s["en"]] if s["en"] else [], english_answer=True,
                  explanation=explanation, translation=True,
                  ai_task=f"Translate into English (a sentence from a story): {s['hu']}",
                  **common)


def build_question(conn: sqlite3.Connection, item_id: int) -> Lesson:
    item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    q = conn.execute("SELECT q.*, t.title, t.summary_hu FROM questions q JOIN texts t ON "
                     "t.id=q.text_id WHERE q.id=?", (item["ref_id"],)).fetchone()
    text = ""
    if q["answer_hu"]:
        key = (f"The book's answer: {q['answer_hu']}. Any answer that says the same in "
               "correct Hungarian is right; a short answer is fine.")
    else:
        # The book has no answer key: the grader reads the text itself.
        text = " ".join(r[0] for r in conn.execute(
            "SELECT hu FROM sentences WHERE text_id=? ORDER BY idx", (q["text_id"],)))
        key = (f"The text: {text[:TEXT_LIMIT]} An answer that the text bears out, in correct "
               "Hungarian, is right; a short answer is fine.")
    return Lesson(
        item_id=item_id, vocab_id=None, mode="question", prompt=q["hu"],
        instruction=f"Answer in Hungarian. {q['en']}".strip(), tag=f"question · {q['title']}",
        accepted=[q["answer_hu"]] if q["answer_hu"] else [], english_answer=False,
        hu=q["answer_hu"], en=q["en"],
        explanation=f"For example: {q['answer_hu']}" if q["answer_hu"] else "",
        more=[f"Summary: {q['summary_hu']}"] if q["summary_hu"] else [],
        translation=True, check_text=text,
        ai_task=(f"Answer this question about \"{q['title']}\" in Hungarian. "
                 f"Question: {q['hu']} ({key})"))
