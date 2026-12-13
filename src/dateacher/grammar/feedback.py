# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a learner's word against its dictionary entry before naming its form."""

from __future__ import annotations

import re
import threading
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


class Server:
    """One daemon thread owns the dictionary, so loading it never holds up a lesson. After
    `idle` seconds with no lesson asking, it lets the dictionary go and gives its memory
    (about 16 MB) back; the next grammar lesson loads it again, in a tenth of a second."""

    def __init__(self, idle: float = 300.0):
        self.idle = idle
        self.requests: Queue = Queue(maxsize=1)
        self.ready = threading.Event()        # loaded: questions are answered
        self._wanted = threading.Event()      # a lesson asked since the last look
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> tuple[Queue, threading.Event]:
        """A lesson that may need the dictionary: load it, or keep it a while longer."""
        self._wanted.set()
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._serve, name="dateacher-forms",
                                                daemon=True)
                self._thread.start()
        return self.requests, self.ready

    def _serve(self) -> None:
        while True:
            self._wanted.wait()
            self._wanted.clear()
            checker = morph.checker()
            self.ready.set()
            while True:
                try:
                    words, reply = self.requests.get(timeout=self.idle)
                except Empty:
                    self.ready.clear()        # no new questions from here on
                    if self._wanted.is_set() or not self.requests.empty():
                        self._wanted.clear()  # a lesson is open: it may still ask
                        self.ready.set()
                        continue
                    break
                reply.put([checker.analyze(w) if checker else [] for w in words])
            checker = None
            morph.release()

    def check(self, words: tuple[str, ...]) -> list[list[str]] | None:
        """Each word's analyses, or None if the dictionary isn't loaded or doesn't answer
        at once. A late reply goes only to the abandoned request's queue."""
        requests, ready = self.start()
        if not ready.is_set():
            return None
        reply: Queue = Queue()
        try:
            requests.put_nowait((words, reply))
            return reply.get(timeout=0.05)
        except (Empty, Full):
            return None


_server = Server()


def start() -> tuple[Queue, threading.Event]:
    """The app's dictionary daemon, started or kept for a lesson that may need it."""
    return _server.start()


def check(base: str, typed: str, target: str, verb: bool,
          server: Server | None = None) -> tuple[Form, Form] | None:
    """No diagnosis if either form is unclear or the dictionary is unavailable."""
    if not all(w.isalpha() and len(w) <= 64 for w in (base, typed, target)):
        return None
    answers = (server or _server).check((typed.casefold(), target.casefold()))
    if answers is None:
        return None
    given, expected = answers
    a = identify(given, base.casefold(), verb)
    b = identify(expected, base.casefold(), verb)
    return (a, b) if a and b else None
