# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a learner's word against its dictionary entry before naming its form."""

from __future__ import annotations

import re
import threading
from functools import cache
from queue import Empty, Full, Queue

from . import morph

# The dictionary calls these forms SG_1 through PL_3. The second value is
# the corresponding row of the syllabus table, counting from zero.
Form = tuple[str, int]
_TABLES = {
    "PRES_INDIC_INDEF": "present_indefinite",
    "PRES_INDIC_DEF": "definite_indefinite",
    "PAST_INDIC": "past_tense",
    "PRES_COND": "conditional",
    "SUBJ/IMPER": "imperative",
    "POSS": "possessive_pl_owner",  # includes the three singular owners too
}
_PERSON = re.compile(r"(.*)_(SG|PL)_([123])$")


def identify(analyses: list[str], base: str, verb: bool) -> Form | None:
    """Only direct inflections of this base. E.g. beszéltek can be present or past,
    and tanulni has no person at all. Neither should get a person guessed from spelling."""
    found = set()
    for analysis in analyses:
        tags = morph.own_tags(analysis).split()
        if f"st:{base}" not in tags or any(t.startswith(("ds:", "ip:")) for t in tags):
            continue
        if ("po:vrb" in tags) != verb:
            continue
        forms = [t[3:] for t in tags if t.startswith(("is:", "ts:"))]
        if not verb and forms[-1:] == ["NOM"]:
            forms.pop()
        if len(forms) != 1 or not (match := _PERSON.fullmatch(forms[0])):
            continue
        kind, number, person = match.groups()
        if kind not in _TABLES:
            kind = kind.removesuffix("_INDEF").removesuffix("_DEF")
        if kind not in _TABLES:
            continue
        index = int(person) - 1 + (3 if number == "PL" else 0)
        if kind == "SUBJ/IMPER":
            index = (5, 0, 1, 2, 3, 4)[index]  # the command table starts with you
        found.add((_TABLES[kind], index))
    return next(iter(found)) if len(found) == 1 else None


@cache
def start() -> tuple[Queue, threading.Event]:
    """One daemon owns the dictionary. Loading it never holds up a lesson."""
    requests = Queue(maxsize=1)
    ready = threading.Event()

    def serve():
        checker = morph.checker()
        ready.set()
        while True:
            words, reply = requests.get()
            reply.put([checker.analyze(w) if checker else [] for w in words])

    threading.Thread(target=serve, name="dateacher-forms", daemon=True).start()
    return requests, ready


def check(base: str, typed: str, target: str, verb: bool) -> tuple[Form, Form] | None:
    """No diagnosis if either form is unclear or the dictionary is unavailable.
    A late reply goes only to the abandoned request's queue."""
    if not all(w.isalpha() and len(w) <= 64 for w in (base, typed, target)):
        return None
    requests, ready = start()
    if not ready.is_set():
        return None
    reply = Queue()
    try:
        requests.put_nowait(((typed.casefold(), target.casefold()), reply))
        given, expected = reply.get(timeout=0.05)
    except (Empty, Full):
        return None
    a = identify(given, base.casefold(), verb)
    b = identify(expected, base.casefold(), verb)
    return (a, b) if a and b else None
