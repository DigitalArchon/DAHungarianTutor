# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a learner's word against its dictionary entry before naming its form."""

from __future__ import annotations

import re
import threading
import time
from queue import Empty, Queue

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
# The dictionary's name for each ending endings.py explains, by that ending's first form.
CASES = {"INE": "ban", "ILL": "ba", "ELA": "ból", "SUE": "on", "SBL": "ra", "DEL": "ról",
         "ADE": "nál", "ALL": "hoz", "ABL": "tól", "INSTR": "val", "DAT": "nak"}


def identify(analyses: list[str], base: str, verb: bool) -> Form | None:
    """Only direct inflections of this base. E.g. beszéltek can be present or past,
    and tanulni has no person at all. Neither should get a person guessed from spelling."""
    found = set()
    for analysis in analyses:
        tags = morph.own_tags(analysis).split()
        # In small letters: a name's dictionary form keeps its capital (st:Budapest).
        named = {t[3:].casefold() for t in tags if t.startswith("st:")}
        if base.casefold() not in named or _built(tags):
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


def _tags(analysis: str) -> list[str]:
    return morph.own_tags(analysis).split()


def _stem(tags: list[str]) -> str:
    """The word's dictionary form, in small letters (a name's is Budapest)."""
    return next((t[3:].casefold() for t in tags if t.startswith("st:")), "")


def _built(tags: list[str]) -> bool:
    """A word built from another (számolható, szépen), not a plain form of it."""
    return any(t.startswith(("ds:", "ip:")) for t in tags)


def stems(analyses: list[str], verb: bool) -> set[str]:
    """The verbs the word is a plain form of (számolnak: számol), or with verb=False the
    other words (kávém: kávé), as identify() takes them: not a word built from one
    (számolható). In small letters."""
    found = set()
    for analysis in analyses:
        tags = _tags(analysis)
        if ("po:vrb" in tags) == verb and not _built(tags) and _stem(tags):
            found.add(_stem(tags))
    return found


def cases(analyses: list[str]) -> set[tuple[str, str]]:
    """(the word it's a form of, its ending as CASES names it) for each way the word is
    a noun, a name or the like with just one of those endings: parkban is (park, ban),
    Évának (éva, nak), várnak (vár, nak) beside its verb. Kávémban, with two endings,
    isn't one."""
    found = set()
    for analysis in analyses:
        tags = _tags(analysis)
        forms = [t[3:] for t in tags if t.startswith("is:")]
        if "po:vrb" not in tags and not _built(tags) and len(forms) == 1 \
                and forms[0] in CASES and _stem(tags):
            found.add((_stem(tags), CASES[forms[0]]))
    return found


VERB, OWNER = "verb", "owner"


def case(ending: str | None) -> str:
    """What kinds() calls a word with this ending of CASES ("ban"), and no other."""
    return f"case:{ending}"


def kinds(analyses: list[str]) -> set[str]:
    """Every way the dictionary reads the word, as far as an explanation of its ending
    goes: VERB, OWNER (a my/your ending: kávém), case("ban") (one of CASES' endings and
    no other: parkban), "other" (very, nicely, a bare word).

    One kind, and the word can be explained as that: parkban is {case("ban")}, orvosnál
    {case("nál")} whichever way it's built. More than one, and nothing in the word says
    which is meant: várnak is 'they wait' and 'for the castle', nagyon 'very' and 'on
    the big one', szépen 'nicely' and 'on the nice one'. None: not a word it knows."""
    found = set()
    for analysis in analyses:
        tags = _tags(analysis)
        forms = [t[3:] for t in tags if t.startswith("is:")]
        if "po:vrb" in tags:
            found.add(VERB)
        elif any(f.startswith("POSS") for f in forms):
            found.add(OWNER)
        elif len(forms) == 1 and forms[0] in CASES:
            found.add(case(CASES[forms[0]]))
        else:
            found.add("other")
    return found


ANSWER_LIMIT = 0.05     # seconds a lesson waits for the dictionary's answer


class Server:
    """One daemon thread owns the dictionary, so loading it never holds up a lesson. It
    stays loaded while a question that may ask is open (hold, drop), and for `idle` seconds
    after its last use; then it lets the dictionary go and gives its memory (about 16 MB)
    back. The next lesson loads it again, in a tenth of a second.

    `limit` is how long a lesson waits for an answer (it's on the GUI thread), `clock` the
    monotonic clock the idle time is measured on: each server has its own."""

    def __init__(self, idle: float = 300.0, limit: float = ANSWER_LIMIT,
                 clock=time.monotonic):
        self.idle = idle
        self.limit = limit
        self.clock = clock
        self.ready = threading.Event()        # loaded: questions are answered
        self.released = threading.Event()     # let go (as before the first load)
        self.released.set()
        # Everything below is read and changed with _cv held.
        self._cv = threading.Condition()
        self._holders: set[int] = set()       # the open questions that may still ask
        self._last = 0.0                      # the last use, on the monotonic clock
        self._wanted = False                  # asked for while it wasn't loaded
        self._jobs: list[tuple[tuple[str, ...], Queue]] = []
        self._thread: threading.Thread | None = None

    def start(self) -> threading.Event:
        """A lesson that may need the dictionary: load it, and count this as a use.
        Returns the event that says it's loaded."""
        with self._cv:
            self._use()
        return self.ready

    def hold(self, owner: object) -> None:
        """`owner` shows a question whose answer may be checked: the dictionary is loaded
        and stays, however long the question is left open, until drop(owner)."""
        with self._cv:
            self._holders.add(id(owner))
            self._use()

    def drop(self, owner: object) -> None:
        """`owner`'s question is answered or gone: the idle time counts from now."""
        with self._cv:
            if id(owner) in self._holders:
                self._holders.discard(id(owner))
                self._last = self.clock()
                self._cv.notify_all()

    def _use(self) -> None:
        """With _cv held: a use now; loaded if it isn't; the thread started and woken."""
        self._last = self.clock()
        if not self.ready.is_set():
            self._wanted = True
        if self._thread is None:
            self._thread = threading.Thread(target=self._serve, name="dateacher-forms",
                                            daemon=True)
            self._thread.start()
        self._cv.notify_all()

    def _serve(self) -> None:
        checker = None
        while True:
            with self._cv:
                while True:
                    if self.ready.is_set():
                        if self._jobs:
                            job = self._jobs.pop(0)
                            break
                        left = self._last + self.idle - self.clock()
                        if not self._holders and left <= 0:
                            # Cleared with the lock held: no question gets in after this.
                            self.ready.clear()
                            job = "release"
                            break
                        # An open question waits for its answer or its drop; otherwise
                        # until the idle time is up (a use meanwhile moves it on).
                        self._cv.wait(None if self._holders else left)
                    elif self._wanted:
                        job = "load"
                        break
                    else:
                        self._cv.wait()
            if job == "load":
                checker = morph.checker()
                with self._cv:
                    self._wanted = False
                    self._last = self.clock()
                    self.released.clear()
                    self.ready.set()
            elif job == "release":
                checker = None
                morph.release()
                self.released.set()
            else:
                words, reply = job
                reply.put([checker.analyze(w) if checker else [] for w in words])

    def check(self, words: tuple[str, ...]) -> list[list[str]] | None:
        """Each word's analyses, or None if the dictionary isn't loaded (it is asked for)
        or doesn't answer at once. A question given up on is never answered late."""
        job = (words, Queue(maxsize=1))
        with self._cv:
            self._use()
            if not self.ready.is_set() or self._jobs:
                return None
            self._jobs.append(job)
        try:
            return job[1].get(timeout=self.limit)
        except Empty:
            with self._cv:
                if job in self._jobs:
                    self._jobs.remove(job)
            return None


_server = Server()


def start() -> threading.Event:
    """The app's dictionary, loaded for a lesson that may need it."""
    return _server.start()


def hold(owner: object) -> None:
    """The app's dictionary kept while `owner` shows a question that may ask (Server.hold)."""
    _server.hold(owner)


def drop(owner: object) -> None:
    _server.drop(owner)


def _askable(*words: str) -> bool:
    return all(w.isalpha() and len(w) <= 64 for w in words)


def lookup(typed: str, expected: str,
           server: Server | None = None) -> tuple[list[str], list[str]] | None:
    """The analyses of the word typed and of the word expected, or None when the
    dictionary can't say now (not loaded, no answer at once, not single words).

    The expected word is asked as it's written: the dictionary knows a name only with
    its capital (Budapesten, Évának), and a capital that just starts a sentence does no
    harm. The word typed gets the same capital, so budapestre is still the name."""
    if not _askable(typed, expected):
        return None
    if expected[:1].isupper():
        typed = typed[:1].upper() + typed[1:]
    answers = (server or _server).check((typed, expected))
    return (answers[0], answers[1]) if answers is not None else None


def check(base: str, typed: str, target: str, verb: bool,
          server: Server | None = None) -> tuple[Form, Form] | None:
    """No diagnosis if either form is unclear or the dictionary is unavailable."""
    if not _askable(base):
        return None
    answers = lookup(typed, target, server)
    if answers is None:
        return None
    a = identify(answers[0], base, verb)
    b = identify(answers[1], base, verb)
    return (a, b) if a and b else None
