# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The grammar syllabus (design doc §6): the user's file, mirrored into the database.

The built-in syllabus is resources/syllabus.yaml. A copy at
~/.config/dateacher/syllabus.yaml, if there is one, wins. Each point becomes
one grammar item with its own FSRS schedule. A point removed from the file is
kept in the database (its history stays) but marked out of the syllabus, so
it's never chosen again. A point whose rule changes loses its unused exercises.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml

from .. import db, paths, textnorm

log = logging.getLogger(__name__)

# What the AI writes (grammar/generator.py), and what only the syllabus's own examples
# make: "situation" (which would you say to whom).
WRITTEN_TYPES = ("cloze_suffix", "cloze_verb", "translation", "transformation",
                 "register_switch", "tense_switch")
SUPPORTED_TYPES = (*WRITTEN_TYPES, "situation", "respond")
FROM_EXAMPLES = "syllabus"            # exercises.generator_model of those made from examples


class SyllabusError(Exception):
    pass


@dataclass
class Point:
    key: str
    title: str
    order: int
    rule: str
    prereqs: list[str] = field(default_factory=list)
    examples: list[dict] = field(default_factory=list)
    pitfalls: str = ""
    exercise_types: list[str] = field(default_factory=list)
    verified_by: str = ""
    # The point opens once these first steps are met, whatever the words count (its
    # exercises are made of them): choosing polite or informal starts at the first card.
    opens_with: list[str] = field(default_factory=list)
    # Shown before the answer when a card comes back after a miss: lines of the point's
    # endings, each {"text", "endings"}; a line with endings is for the form whose
    # ending is one of them ("" for the bare word), one without them is always shown.
    reminder: list[dict] = field(default_factory=list)
    # What the reminder's forms are, for saying where a wrong ending belongs: "-tak is for
    # they (ők) in the past tense".
    reminder_name: str = ""
    # A helper verb whose own forms belong to another point's table, and make this
    # point's forms: fog, with the present-tense endings, makes reminder_name, "the
    # future". A wrong form of it is explained that way, not as the present tense.
    reminder_helper: str = ""

    @property
    def usable_types(self) -> list[str]:
        """The types the AI writes for this point."""
        return [t for t in self.exercise_types if t in WRITTEN_TYPES]


def user_file() -> Path:
    return paths.config_dir() / "syllabus.yaml"


def load(path: Path | None = None) -> list[Point]:
    if path is None:
        path = user_file() if user_file().exists() else None
    text = (path.read_text("utf-8") if path else
            resources.files("dateacher.resources").joinpath("syllabus.yaml").read_text("utf-8"))
    try:
        raw = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except yaml.YAMLError as exc:
        raise SyllabusError(f"the syllabus isn't valid YAML: {exc}") from exc
    if not isinstance(raw, list):
        raise SyllabusError("the syllabus must be a list of grammar points")
    points: list[Point] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict) or not entry.get("id") or not entry.get("rule"):
            raise SyllabusError(f"entry {i + 1} needs at least an id and a rule")
        points.append(Point(
            key=str(entry["id"]), title=str(entry.get("title") or entry["id"]),
            order=int(entry.get("order", i + 1)), rule=" ".join(str(entry["rule"]).split()),
            prereqs=[str(p) for p in entry.get("prereqs") or []],
            examples=[_example(e) for e in entry.get("examples") or [] if isinstance(e, dict)],
            pitfalls=" ".join(str(entry.get("pitfalls") or "").split()),
            exercise_types=[str(t) for t in entry.get("exercise_types") or []],
            verified_by=str(entry.get("verified_by") or ""),
            opens_with=[str(x) for x in entry.get("opens_with") or []],
            reminder=_reminder(str(entry["id"]), entry.get("reminder")),
            reminder_name=" ".join(str(entry.get("reminder_name") or "").split()),
            reminder_helper=str(entry.get("reminder_helper") or "").strip().casefold(),
        ))
    for p in points:
        if p.reminder_helper and not p.reminder_name:
            raise SyllabusError(f"{p.key}: reminder_helper needs a reminder_name, what the "
                                "helper makes")
    keys = [p.key for p in points]
    if len(set(keys)) != len(keys):
        raise SyllabusError("two grammar points have the same id")
    for p in points:
        missing = [r for r in p.prereqs if r not in keys]
        if missing:
            raise SyllabusError(f"{p.key}: unknown prerequisite {', '.join(missing)}")
    return sorted(points, key=lambda p: p.order)


def _reminder(key: str, raw) -> list[dict]:
    """A point's reminder lines: a line is text alone (always shown), or {text, endings}."""
    lines = []
    for line in raw or []:
        if isinstance(line, str):
            line = {"text": line}
        if not isinstance(line, dict) or not str(line.get("text") or "").strip():
            raise SyllabusError(f"{key}: each reminder line needs its text")
        out = {"text": " ".join(str(line["text"]).split())}
        if line.get("endings") is not None:
            out["endings"] = [str(e).strip().lstrip("-").casefold() for e in line["endings"]]
        lines.append(out)
    return lines


_EXAMPLE_TEXT = ("hu", "en", "blank", "base", "gloss", "task", "situation", "not", "why",
                 "heard", "heard_en", "name", "hint", "page")


def _example(e: dict) -> dict:
    """An example: its Hungarian and English, and for an exercise made of it: the word to
    blank, its base, gloss and task line; or a situation, the wrong choice and why;
    other answers that count (also)."""
    out = {k: str(e[k]) for k in _EXAMPLE_TEXT if e.get(k) is not None}
    out.setdefault("hu", "")
    out.setdefault("en", "")
    for name in ("also", "nots"):
        if e.get(name):
            out[name] = [str(a) for a in e[name]]
    return out


def example_exercise(p: Point, e: dict) -> tuple[str, dict] | None:
    """(type, payload) of the exercise an example makes, or None: a fill-in where the
    example says what to blank, a situation, else a translation where the point has
    them. Checked by hand with the syllabus, so no AI writes or checks it."""
    common = {"grammar_id": p.key, "hint": e.get("hint", ""),
              "explanation": e.get("why", ""),
              "content_words": [], "new_words": [], "register": "te", "base_gloss": "",
              "task_en": "", "base_form": ""}
    if e.get("page"):
        common["page"] = e["page"]
    also = e.get("also", [])
    key = textnorm.normalize_answer
    if e.get("heard") and e.get("nots") and "respond" in p.exercise_types:
        # Heard, then answered: which reply fits (the other drawn from nots each time).
        # Usable once what's heard and its reply are met, and one reply that doesn't fit
        # (selector.USABLE): the thanks card needn't wait for the name card's words.
        return "respond", {**common, "type": "respond", "prompt_hu": e["heard"],
                           "situation": e.get("situation", ""),
                           "needs": [key(e["heard"]), key(e["hu"])],
                           "needs_any": [key(n) for n in e["nots"]],
                           "prompt_en": e.get("heard_en", ""), "full_sentence_hu": e["heard"],
                           "accepted_answers": [e["hu"], *also], "distractors": e["nots"],
                           "reply_en": e.get("en", ""), "any_name": e.get("name", "")}
    if e.get("situation") and e.get("not") and "situation" in p.exercise_types:
        choices = " or ".join(sorted([e["hu"], e["not"]]))
        return "situation", {**common, "type": "situation", "prompt_hu": "",
                             "needs": [key(e["hu"]), key(e["not"])],
                             "prompt_en": e["situation"], "full_sentence_hu": e["hu"],
                             # The choices end in their own marks: no "Hogy van??".
                             "task_en": f"Which would you say: {choices}",
                             "accepted_answers": [e["hu"], *also]}
    cloze = [t for t in ("cloze_suffix", "cloze_verb") if t in p.exercise_types]
    blank = e.get("blank", "")
    if cloze and blank and e.get("base") and e.get("task"):
        words = e["hu"].split()
        hit = [i for i, w in enumerate(words) if w.strip(".,!?;:") == blank]
        if len(hit) == 1:
            i = hit[0]
            words[i] = words[i].replace(blank, "___")
            return cloze[0], {**common, "type": cloze[0],
                              "prompt_hu": f"{' '.join(words)} ({e['base']})",
                              "prompt_en": e["en"], "full_sentence_hu": e["hu"],
                              "base_form": e["base"], "base_gloss": e.get("gloss", ""),
                              "task_en": e["task"], "accepted_answers": [blank, *also]}
    if "translation" in p.exercise_types and e.get("hu") and e.get("en"):
        return "translation", {**common, "type": "translation", "prompt_hu": "",
                               "prompt_en": e["en"], "full_sentence_hu": e["hu"],
                               "task_en": e.get("task", ""),
                               "accepted_answers": [e["hu"], *also]}
    return None


def _sync_examples(conn: sqlite3.Connection, p: Point, item_id: int, stamp: str) -> None:
    """The point's exercises made from its examples: added when new, dropped (unless
    used) when the example is gone. They come before the AI's (selector). Answers the
    AI grader accepted (lessons.accept_variant) are kept."""
    have = {}
    for eid, payload, status in conn.execute(
            "SELECT id, payload, status FROM exercises WHERE item_id=? AND "
            "generator_model=?", (item_id, FROM_EXAMPLES)):
        old = json.loads(payload)
        have[old.get("full_sentence_hu", "")] = (eid, status, old.get("ai_added", []))
    made = {}
    for e in p.examples:
        got = example_exercise(p, e)
        if got:
            made[got[1]["full_sentence_hu"]] = got
    for position, (sentence, (kind, payload)) in enumerate(made.items()):
        # Older installs have lower exercise IDs for the old examples.
        payload["position"] = position
        if sentence in have:
            eid, _, added = have[sentence]
            if added:
                payload["accepted_answers"] += [a for a in added
                                                if a not in payload["accepted_answers"]]
                payload["ai_added"] = added
            conn.execute("UPDATE exercises SET payload=? WHERE id=?",
                         (db.dumps(payload), eid))
        else:
            conn.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                         "validator_model, created_at) VALUES(?, ?, ?, 'ready', ?, ?, ?)",
                         (item_id, kind, db.dumps(payload), FROM_EXAMPLES, FROM_EXAMPLES,
                          stamp))
    for sentence, (eid, status, _) in have.items():
        if sentence not in made and status == "ready":
            conn.execute("UPDATE exercises SET status='rejected' WHERE id=?", (eid,))


def sync(conn: sqlite3.Connection, points: list[Point]) -> None:
    """Mirror the syllabus into grammar_points, with one item per point."""
    stamp = db.iso(db.now())
    with db.transaction(conn):
        before = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT key, rule, pitfalls FROM grammar_points")}
        conn.execute("UPDATE grammar_points SET in_syllabus=0")
        for p in points:
            conn.execute(
                "INSERT INTO grammar_points(key, title, ord, prereqs, rule, examples, pitfalls, "
                "exercise_types, verified_by, opens_with, reminder, in_syllabus, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?) ON CONFLICT(key) DO UPDATE SET "
                "title=excluded.title, ord=excluded.ord, prereqs=excluded.prereqs, "
                "rule=excluded.rule, examples=excluded.examples, pitfalls=excluded.pitfalls, "
                "exercise_types=excluded.exercise_types, verified_by=excluded.verified_by, "
                "opens_with=excluded.opens_with, reminder=excluded.reminder, in_syllabus=1, "
                "updated_at=excluded.updated_at",
                (p.key, p.title, p.order, db.dumps(p.prereqs), p.rule, db.dumps(p.examples),
                 p.pitfalls, db.dumps(p.exercise_types), p.verified_by,
                 db.dumps(p.opens_with),
                 db.dumps({"name": p.reminder_name, "lines": p.reminder,
                           "helper": p.reminder_helper}), stamp))
            gid = conn.execute("SELECT id FROM grammar_points WHERE key=?", (p.key,)).fetchone()[0]
            conn.execute("INSERT OR IGNORE INTO items(kind, ref_id, direction) "
                         "VALUES('grammar', ?, '')", (gid,))
        # Points no longer in the syllabus are never chosen again.
        conn.execute("UPDATE items SET suspended = CASE WHEN ref_id IN "
                     "(SELECT id FROM grammar_points WHERE in_syllabus=0) THEN 1 ELSE 0 END "
                     "WHERE kind='grammar'")
        for p in points:
            if p.key in before and before[p.key] != (p.rule, p.pitfalls):
                # Written for the old rule, they may teach what it no longer says: the
                # unused ones go, and the factory writes new ones. (A course's gap-fills
                # come from its text, not from the rule.)
                gone = conn.execute(
                    "UPDATE exercises SET status='rejected' WHERE status IN "
                    "('ready','checking') AND generator_model NOT LIKE 'course:%' AND "
                    f"generator_model != '{FROM_EXAMPLES}' AND "
                    "item_id IN (SELECT i.id FROM items i JOIN grammar_points g ON "
                    "g.id=i.ref_id WHERE i.kind='grammar' AND g.key=?)", (p.key,)).rowcount
                log.info("syllabus: the rule for %s changed; %d unused exercises dropped",
                         p.key, gone)


def sync_examples(conn: sqlite3.Connection, points: list[Point]) -> None:
    """Each point's exercises made from its own examples (after sync): ready without
    AI, and first in line (selector.EXERCISE_ORDER)."""
    stamp = db.iso(db.now())
    with db.transaction(conn):
        for p in points:
            row = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON "
                               "g.id=i.ref_id WHERE i.kind='grammar' AND g.key=?",
                               (p.key,)).fetchone()
            if row:
                _sync_examples(conn, p, row[0], stamp)


def point_for_item(conn: sqlite3.Connection, item_id: int) -> Point:
    row = conn.execute(
        "SELECT g.* FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE i.id=?",
        (item_id,)).fetchone()
    return Point(key=row["key"], title=row["title"], order=row["ord"], rule=row["rule"],
                 prereqs=json.loads(row["prereqs"]), examples=json.loads(row["examples"]),
                 pitfalls=row["pitfalls"], exercise_types=json.loads(row["exercise_types"]),
                 verified_by=row["verified_by"])
