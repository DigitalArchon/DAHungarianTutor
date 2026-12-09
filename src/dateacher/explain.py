# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A fuller explanation of a card, written by the AI when the learner says "I don't
know" (or asks to have it explained): what it means and when it's used, how the
Hungarian is built, a few examples, and what it is easily confused with.

An explanation belongs to the card, not to one answer, so it is kept and the same
card is never explained twice, until the card is corrected (forget). Examples the
Hungarian dictionary rejects are left out. `ask` runs on a worker thread; the rest
is quick.
"""

from __future__ import annotations

import html
import json
import sqlite3

from . import db
from .ai.client import complete_json
from .ai.plain import PLAIN
from .grammar import morph
from .lessons import Lesson

TIMEOUT = 45.0

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["meaning", "structure", "examples", "watch_out"],
    "properties": {
        "meaning": {"type": "string"},
        "structure": {"type": "string"},
        "examples": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["hu", "en"],
            "properties": {"hu": {"type": "string"}, "en": {"type": "string"}}}},
        "watch_out": {"type": "string"},
    },
}

SYSTEM = """You are a patient Hungarian teacher. An English-speaking learner has just \
met a card they couldn't answer. Explain it so they understand it, rather than only \
memorise it. Answer in English, with Hungarian where needed.

- meaning: what it means and when it is used (formal or informal, typical situations). \
One to three sentences.
- structure: how the Hungarian is built. Name the stem and each ending or prefix with \
what it adds, written like ház + ban (in), and say why this form is used: who does it, \
whether the verb has a definite object (the book, him), why the ending has this vowel \
(the word's own vowels). For a phrase or sentence, go through the words that matter. \
Two to five short sentences.
- examples: two or three short, natural Hungarian sentences that use it, simple enough \
for a beginner, each with its English.
- watch_out: a word or form it is easily confused with and the difference (for example \
hogy vagy / hogy van: informal and formal "you"), or the usual mistake with it. An \
empty string if there is nothing useful to say.

Plain text, no Markdown. Be accurate: leave out anything you are not sure of. """ + PLAIN


def key_for(conn: sqlite3.Connection, lesson: Lesson) -> str:
    """What the explanation belongs to: the word (whichever way it was asked), the
    exercise, or the sentence or drill."""
    if lesson.vocab_id is not None:
        return f"vocab:{lesson.vocab_id}"
    if lesson.exercise_id is not None:
        return f"exercise:{lesson.exercise_id}"
    row = conn.execute("SELECT kind, ref_id FROM items WHERE id=?",
                       (lesson.item_id,)).fetchone()
    return f"{row[0]}:{row[1]}" if row else f"item:{lesson.item_id}"


def prompt_for(lesson: Lesson) -> str:
    lines = [f"Card: {lesson.tag}", f"It asked: {lesson.instruction}: {lesson.prompt}",
             f"The answer: {lesson.answer_first}"]
    others = [a for a in lesson.accepted[1:4] if a != lesson.answer_first]
    if others:
        lines.append(f"Also accepted: {'; '.join(others)}")
    if lesson.hu and lesson.hu not in (lesson.prompt, lesson.answer_first):
        lines.append(f"Hungarian: {lesson.hu}")
    if lesson.en and lesson.en not in (lesson.prompt, lesson.answer_first):
        lines.append(f"English: {lesson.en}")
    if lesson.base_form:
        lines.append(f"Dictionary form: {lesson.base_form}")
    notes = [n for n in [lesson.explanation, *lesson.more] if n]
    if notes:
        lines.append("Already shown to the learner: " + " | ".join(notes)[:800])
    return "\n".join(lines)


def cached(conn: sqlite3.Connection, key: str) -> dict | None:
    row = conn.execute("SELECT body FROM explanations WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def forget(conn: sqlite3.Connection, key: str) -> None:
    """The card was corrected: its explanation may explain what was wrong, so it goes,
    and the next Explain asks again."""
    conn.execute("DELETE FROM explanations WHERE key=?", (key,))


def save(conn: sqlite3.Connection, key: str, data: dict, model: str) -> None:
    conn.execute("INSERT OR REPLACE INTO explanations(key, body, model, created_at) "
                 "VALUES(?, ?, ?, ?)", (key, db.dumps(data), model, db.iso(db.now())))


def ask(model: str, prompt: str, timeout: float = TIMEOUT) -> tuple[dict, str]:
    """(the explanation, the model that wrote it). Raises AIError. Worker thread only."""
    # Low effort: a teacher's quick note, and the learner is waiting for it.
    reply = complete_json(model, SYSTEM, prompt, SCHEMA, effort="low", timeout=timeout,
                          unlock=True)
    data = reply.data
    h = morph.checker()
    if h is not None:
        data["examples"] = [e for e in data["examples"] if not morph.misspelled(h, e["hu"])]
    return data, reply.model


def render(data: dict) -> str:
    """The explanation as the lesson window's rich text."""
    def part(title: str, body: str) -> str:
        return f"<p style='margin:6px 0 0 0'><b>{title}</b><br>{html.escape(body)}</p>"

    out = [part("Meaning", data["meaning"]), part("How it's built", data["structure"])]
    if data["examples"]:
        lines = "<br>".join(f"{html.escape(e['hu'])} <i>— {html.escape(e['en'])}</i>"
                            for e in data["examples"])
        out.append(f"<p style='margin:6px 0 0 0'><b>Examples</b><br>{lines}</p>")
    if data["watch_out"].strip():
        out.append(part("Watch out", data["watch_out"]))
    return "".join(out)
