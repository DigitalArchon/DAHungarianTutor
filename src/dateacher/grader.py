# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grade a typed answer against the accepted answers (design doc §7.2).

1. Normalise: trim, collapse whitespace, ignore case and final punctuation.
2. Exact match -> correct.
3. Match once accents are removed -> "accent": never fully correct, because
   in Hungarian accents change the word (kor / kór / kör).
4. Otherwise wrong. (M3 adds the AI grader for free-text answers.)

English answers are matched loosely: "to speak", "speak" and "Speak!" are the
same answer, and a bracketed note in the expected answer is optional.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textnorm import normalize_answer, strip_accents

_PAREN = re.compile(r"\s*\([^)]*\)\s*")
_EN_LEAD = re.compile(r"^(to|a|an|the)\s+")
_COURTESY_COMMA = re.compile(r",\s*(?=(?:please|thanks|thank you)$)")


@dataclass
class Grade:
    result: str                 # correct | accent | wrong
    expected: str               # the accepted answer to show
    # For an accent mistake, the positions in `expected` whose accents differ.
    accent_marks: list[int] = field(default_factory=list)


_CONTRACTIONS = {
    "i'm": "i am", "you're": "you are", "we're": "we are", "they're": "they are",
    "he's": "he is", "she's": "she is", "it's": "it is", "that's": "that is",
    "there's": "there is", "what's": "what is", "who's": "who is", "where's": "where is",
    "here's": "here is", "let's": "let us", "isn't": "is not", "aren't": "are not",
    "wasn't": "was not", "weren't": "were not", "don't": "do not", "doesn't": "does not",
    "didn't": "did not", "can't": "cannot", "can not": "cannot", "couldn't": "could not",
    "won't": "will not", "wouldn't": "would not", "shouldn't": "should not",
    "haven't": "have not", "hasn't": "has not", "hadn't": "had not", "i'll": "i will",
    "you'll": "you will", "he'll": "he will", "she'll": "she will", "we'll": "we will",
    "they'll": "they will", "it'll": "it will", "i've": "i have", "you've": "you have",
    "we've": "we have", "they've": "they have", "i'd": "i would", "you'd": "you would",
    "he'd": "he would", "she'd": "she would", "we'd": "we would", "they'd": "they would",
}
_CONTRACTION = re.compile(r"\b(" + "|".join(re.escape(k) for k in _CONTRACTIONS) + r")\b")


def _expanded(text: str) -> str:
    """"you're very welcome" -> "you are very welcome": either way of writing it counts."""
    return _CONTRACTION.sub(lambda m: _CONTRACTIONS[m.group(1)], text)


def english_forms(text: str) -> set[str]:
    """Every loose form of one English answer."""
    base = normalize_answer(text)
    forms = {base, normalize_answer(_PAREN.sub(" ", text))}
    forms |= {_expanded(f) for f in list(forms)}
    # "A coffee please" and "A coffee, please" are the same request.
    forms |= {_COURTESY_COMMA.sub(" ", f) for f in list(forms)}
    forms |= {_EN_LEAD.sub("", f) for f in list(forms)}
    forms |= {f.rstrip(".!?…") for f in list(forms)}
    return {f.strip() for f in forms if f.strip()}


def grade(answer: str, accepted: list[str], english: bool = False) -> Grade:
    if not accepted:
        return Grade("wrong", "")
    given = normalize_answer(answer)
    if english:
        given_forms = english_forms(answer)
        for option in accepted:
            if given_forms & english_forms(option):
                return Grade("correct", option)
    else:
        for option in accepted:
            if given == normalize_answer(option):
                return Grade("correct", option)
        bare = strip_accents(given)
        for option in accepted:
            normal = normalize_answer(option)
            if bare and bare == strip_accents(normal):
                return Grade("accent", option, accent_diff(given, option))
    return Grade("wrong", accepted[0])


def accent_diff(given: str, expected: str) -> list[int]:
    """Positions in `expected` where the given answer had the wrong accent."""
    marks = []
    g = normalize_answer(given)
    e_norm = expected.casefold()
    if len(g) != len(normalize_answer(expected)):
        return marks
    for i, (a, b) in enumerate(zip(g, e_norm, strict=False)):
        if a != b:
            marks.append(i)
    return marks
