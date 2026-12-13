# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional AI context for a fixed answer. Runs on a worker, never writes the profile."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .. import config
from ..ai import roles
from ..ai.client import complete_json
from . import course, generator, morph, syllabus, validator
from .factory import MIN_KNOWN_WORDS
from .verbs import HU, Form, normalize

REJECTED = "The new sentence didn't pass the checks. Keep practising with the original."


@dataclass(frozen=True)
class Sentence:
    gap: str
    english: str
    full: str
    checked: bool


def _compatible(f: Form, answers: list[str]) -> bool:
    """Only explicitly recognised spellings can fall outside the grading table."""
    allowed = set(f.words)
    if f.word == "mész":
        allowed.add("mégy")
    return all(normalize(a) in allowed for a in answers)


def _passed(f: Form, result: dict) -> bool:
    # Judge the same alternatives from either model. Hidden explanations don't count.
    missing = result.get("missing_answers", [])
    if not result.get("answers_complete", True) and not missing:
        return False
    return (_compatible(f, missing) and all(result.get(k) for k in
                                           ("grammatical", "natural", "matches_grammar_point")))


def write(path: Path, cfg: config.Config, f: Form, difficulties: list[str],
          stop: threading.Event) -> Sentence | str:
    """The same vocabulary, dictionary and second-model checks as other exercises."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        item = course.item_for(conn, f.point)
        if not item or not generator.point_met(conn, f.point):
            return "Meet this topic in Grammar lessons first to get extra sentences."
        point = syllabus.point_for_item(conn, item)
        days = cfg.learning.known_vocab_stability_days
        known = generator.known_nouns_and_verbs(conn, days)
        if known < MIN_KNOWN_WORDS:
            # As for the other exercises: with too few words every sentence would fail the
            # check, and be paid for.
            return (f"New sentences are written from the nouns and verbs you know: {known} "
                    f"so far, they start at {MIN_KNOWN_WORDS}.")
        vocab = generator.familiar_vocabulary(conn, known_days=days, top_up=False, learning=False)
        # The trainer's own verb is on the screen with its meaning: it counts as known.
        allowed = generator.known_words(conn, days) | {f.base}
        prefixes_ok = generator.prefixes_allowed(conn, f.point)
        prompt = generator.build_prompt(point, "cloze_verb", vocab, "te", difficulties,
                                        avoid=[f.sentence], person=HU[f.person],
                                        learned=generator.learned_grammar(conn, point))
    prompt += (f"\nUse this exact verb: {f.base} ({f.gloss}). The missing word must be "
               f"{f.word} ({f.who}, {f.family}). Put it first in accepted_answers. Give a "
               "different everyday context that makes the choice of ending unambiguous. "
               "Keep the same meaning of the verb. Put its English sentence in prompt_en. "
               "Write something a learner could really say in everyday life. Leave out the "
               "subject pronoun (én, te, ő, mi, ti, ők) unless the sentence needs it for "
               "contrast: the learner is shown who it is, and is taught that the ending "
               "says it.")
    ai = cfg.ai
    if roles.available(ai, "generator", roles.key_state) is False:
        return "Choose an exercise writer with a key in Settings › AI."
    writer = roles.model(ai, "generator", roles.key_state)
    checker, _ = roles.checker(ai, roles.key_state)
    if stop.is_set():
        return ""
    reply = complete_json(writer, generator.SYSTEM, prompt, generator.EXERCISE_SCHEMA,
                          effort="medium", timeout=40, unlock=True)
    p = dict(reply.data, grammar_id=f.point, type="cloze_verb")
    answers = p["accepted_answers"]
    if (stop.is_set() or not answers or normalize(answers[0]) != f.word
            or not _compatible(f, answers)
            or normalize(p["base_form"]) != f.base or not p["prompt_en"].strip()
            or normalize(p["full_sentence_hu"]) == normalize(f.sentence)):
        return REJECTED
    p["accepted_answers"] = list(f.words)          # what the trainer will accept
    h = morph.checker()
    known = generator.known_lemmas(h, allowed) if h else None
    # Only the sentence and its English are shown, not the writer's hint, explanation or
    # task: they can't lose it (an explanation a few words too long did).
    shown = dict(p, hint="", explanation="", task_en="Put the verb in the blank.")
    if (generator.check(shown, allowed, h, known, prefixes_ok)
            or (h and morph.check_exercise(h, shown)) or stop.is_set()):
        return REJECTED
    if checker:
        cue = f"{f.time} · {f.base} ({f.gloss}) · {f.who}"
        result = validator.validate(checker, shown, point, timeout=40, verb_cue=cue)
        if not _passed(f, result.data):
            return REJECTED
    return Sentence(generator.fill_blank(p["prompt_hu"], "___"), p["prompt_en"],
                    p["full_sentence_hu"], bool(checker))
