# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The cross-check (design doc §7.1 step 3, §8.2): a second model, from a different
provider than the generator, reads each exercise against the grammar point's rule.

Any doubt sends the exercise to the review list instead of to the learner.
Answers it says are missing are added when it finds nothing else wrong.
"""

from __future__ import annotations

from ..ai.client import ModelRef, Reply, complete_json
from .syllabus import Point

VALIDATOR_SCHEMA = {
    "type": "object",
    "properties": {
        "grammatical": {"type": "boolean"},
        "natural": {"type": "boolean"},
        "matches_grammar_point": {"type": "boolean"},
        "answers_complete": {"type": "boolean"},
        "missing_answers": {"type": "array", "items": {"type": "string"}},
        "explanation_right": {"type": "boolean"},
        "issues": {"type": "string"},
    },
    "required": ["grammatical", "natural", "matches_grammar_point", "answers_complete",
                 "missing_answers", "explanation_right", "issues"],
    "additionalProperties": False,
}

SYSTEM = """You are a strict reviewer of Hungarian exercises for English-speaking learners, \
with native-level Hungarian. Another model wrote this exercise; check it before a learner \
sees it.
- grammatical: is the full Hungarian sentence correct, accents included?
- natural: would a Hungarian say it, in everyday life? (Odd or contrived: false.)
- matches_grammar_point: does the exercise practise the grammar point given, and is every \
accepted answer an example of it?
- answers_complete: would a careful teacher accept any other answer for the blank or \
translation? If so, list them in missing_answers (only clearly correct ones, each a \
complete answer: for a blank, only what goes in the blank).
- explanation_right: are the explanation and the hint correct, and does the hint leave \
the answer to the learner?
- issues: one short line naming the problem, or "" if there is none.
Every accepted answer must itself be correct: a wrong one makes grammatical false."""


def validate(model: ModelRef | str, payload: dict, point: Point,
             timeout: float = 90.0, *, verb_cue: str = "") -> Reply:
    """Raises AIError if the validator can't be reached."""
    shown = {k: payload.get(k) for k in ("type", "prompt_hu", "prompt_en", "full_sentence_hu",
                                         "base_form", "accepted_answers", "hint",
                                         "explanation", "new_words")}
    user = (f"Grammar point: {point.title}\nRule: {point.rule}\n"
            + (f"Pitfalls: {point.pitfalls}\n" if point.pitfalls else "")
            + f"\nExercise:\n{shown}")
    if verb_cue:
        user += (f"\nThe learner also sees this cue: {verb_cue}. "
                 "Check that the Hungarian and English agree with each other and this cue. "
                 "If they disagree, set matches_grammar_point to false. Only count answers "
                 "that fit the stated person, time, verb and meaning. In particular, use "
                 "the cue to resolve English 'you'. No hint or explanation is shown.")
    return complete_json(model, SYSTEM, user, VALIDATOR_SCHEMA, effort="medium",
                         timeout=timeout)


def passed(result: dict) -> bool:
    return all(result.get(k) for k in ("grammatical", "natural", "matches_grammar_point",
                                       "explanation_right"))
