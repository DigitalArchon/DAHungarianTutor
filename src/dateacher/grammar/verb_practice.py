# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Short, self-contained verb sessions. Course and vocabulary schedules stay independent."""
from __future__ import annotations

import json
import random
import sqlite3
from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from datetime import date

from .. import db
from . import course
from .verbs import (
    PEOPLE,
    Form,
    contexts,
    feedback,
    forms,
    pair,
    stage_forms,
    table,
)

STATE = "verb_endings_v1"
MODES = {"learn": "Continue learning", "quick": "Quick drill", "weak": "My weak endings",
         "stage": "Practise an ending", "verb": "Practise a verb", "test": "Test myself"}
STYLES = {"mix": "Varied", "type": "Type the ending", "choose": "Choose the ending",
          "change": "Change the person", "who": "Who is it?", "listen": "Listen for who",
          "sentence": "Complete a sentence"}
REASONS = {"person": "who", "set": "a or the", "vowel": "vowel choice",
           "form": "verb form", "help": "needed help"}
INTERVALS = (1, 2, 4, 7, 14, 30)


@dataclass
class Record:
    recent: str = ""             # last ten first attempts, independent answers only score
    recalled: list[str] = field(default_factory=list)
    due: int = 0                 # local calendar day
    trouble: dict[str, str] = field(default_factory=dict)  # verb -> most recent difficulty

    @property
    def accuracy(self) -> int:
        return round(100 * self.recent.count("1") / len(self.recent)) if self.recent else 0

    @property
    def weak(self) -> bool:
        return bool(self.trouble) or (bool(self.recent) and self.accuracy < 80)

    def label(self, required: int) -> str:
        if not self.recent:
            return "New"
        if self.weak:
            return "Needs work"
        if len(self.recent) >= 5 and len(self.recalled) >= required:
            return "Confident"
        return "Practising"


@dataclass
class Progress:
    done: list[int] = field(default_factory=list)
    records: dict[str, Record] = field(default_factory=dict)

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> Progress:
        data = json.loads(db.get_state(conn, STATE, "{}"))
        return cls(data.get("done", []),
                   {k: Record(**v) for k, v in data.get("records", {}).items()})

    def encoded(self) -> str:
        return db.dumps(asdict(self))

    @property
    def next_stage(self) -> int:
        return next((i for i in range(1, 17) if i not in self.done), 17)

    def met(self) -> list[Form]:
        return [f for f in forms() if f.stage in self.done or f.skill in self.records] or list(
            stage_forms(1))

    def weak(self) -> list[Form]:
        return [f for f in forms() if f.skill in self.records and self.records[f.skill].weak]

    def record(self, f: Form, reason: str, typed: bool, day: int) -> None:
        r = self.records.setdefault(f.skill, Record())
        r.recent = (r.recent + ("0" if reason else "1"))[-10:]
        if reason:
            r.trouble[f.base] = reason
            if f.base in r.recalled:
                r.recalled.remove(f.base)
        elif typed:
            r.trouble.pop(f.base, None)
            if f.base not in r.recalled:
                r.recalled.append(f.base)
        streak = len(r.recent) - len(r.recent.rstrip("1"))
        r.due = day + (1 if r.weak or not typed else INTERVALS[min(streak - 1, 5)])


@dataclass(frozen=True)
class Options:
    mode: str = "learn"
    stage: int = 1
    style: str = "mix"
    size: int = 10               # zero keeps going in batches
    person: int = -1
    verb: str = ""


@dataclass(frozen=True)
class Question:
    form: Form
    style: str
    choices: tuple[str, ...] = ()
    source: Form | None = None
    retry: bool = False
    reminder: bool = False

    @property
    def reverse(self) -> bool:
        return self.style in ("who", "listen")

    @property
    def typed(self) -> bool:
        return not self.choices

    def correct(self, answer: str) -> bool:
        if self.reverse:
            return answer == PEOPLE[self.form.person]
        return self.form.accepts(answer)

    @property
    def prompt(self) -> str:
        f = self.form
        if self.reverse:
            return "Listen. Who is it?" if self.style == "listen" else f"{f.word} — who is it?"
        if self.style == "sentence":
            return f.gap.replace("___", f.stem + "___")
        if self.source:
            return f"{self.source.who} → {self.source.word}     •     {f.who} → ?"
        return f.stem + "___" if f.stem else "Type the whole word"


def _draw(pool: list[Form], n: int, rng: random.Random) -> list[Form]:
    if not pool:
        return []
    out = []
    while len(out) < n:
        out.extend(rng.sample(pool, min(n - len(out), len(pool))))
    return out


def _apart(targets: list[Form]) -> None:
    """Move a form asked twice running, where a different one can come between."""
    for i in range(1, len(targets)):
        if targets[i] == targets[i - 1]:
            later = next((k for k in range(i + 1, len(targets)) if targets[k] != targets[i]),
                         None)
            if later is not None:
                targets[i], targets[later] = targets[later], targets[i]


def _quick(progress: Progress, n: int, day: int, rng: random.Random) -> list[Form]:
    met = progress.met()
    weak = progress.weak()
    missed = [f for f in weak if f.base in progress.records[f.skill].trouble]
    due = [f for f in met if f.skill in progress.records and progress.records[f.skill].due <= day]
    latest = max(f.stage for f in met)
    new = [f for f in met if f.stage == latest]
    transfer = [f for f in met if f.skill in progress.records
                and f.base not in progress.records[f.skill].recalled]
    picks = (_draw(missed or weak or met, n // 5, rng)
             + _draw(weak or met, n // 5, rng)
             + _draw(due or met, 3 * n // 10, rng)
             + _draw(new, n // 5, rng)
             + _draw(transfer or met, n // 10, rng))
    rng.shuffle(picks)
    return picks


def _contrasts(n: int, person: int, rng: random.Random) -> list[Form]:
    plain_pairs = [f for f in stage_forms(9) if person in (-1, f.person)]
    later = [f for f in contexts() if person in (-1, f.person)]
    pairs = _draw(plain_pairs, n // 4, rng) + _draw(later, n // 2 - n // 4, rng)
    return [row for f in pairs for row in rng.sample([f, pair(f)], 2)]


def _learn(stage: int, n: int, rng: random.Random) -> list[Form]:
    pool = list(stage_forms(stage))
    if stage == 1:
        return pool[:3] + _draw(pool[3:], n - 3, rng)
    # Cover each new person before interleaving earlier material.
    first = [rng.choice([f for f in pool if f.person == p])
             for p in sorted({f.person for f in pool})]
    old = [f for f in forms() if f.stage < stage] if stage not in (4, 17) else []
    mix = _draw(old, n // 5, rng)
    rest = _draw(pool, n - len(first) - len(mix), rng) + mix
    rng.shuffle(rest)
    return first + rest


def _question(f: Form, style: str, rng: random.Random, pool: list[Form]) -> Question:
    if style == "change":
        sources = [x for x in table(f) if x != f and x in pool]
        if sources:
            return Question(f, style, source=rng.choice(sources))
        style = "type"
    if style in ("who", "listen"):
        if len(table(f)) > 1:
            return Question(f, style, PEOPLE)
        style = "sentence"
    if style == "choose":
        # Contrast vowels where possible. Never offer an accepted variant as a foil.
        others = [x for x in pool if x.person == f.person and x.family == f.family]
        others += list(table(f))
        choices = [f.ending]
        for x in others:
            if x.ending not in choices and not f.accepts(x.ending):
                choices.append(x.ending)
                if len(choices) == 3:
                    break
        if len(choices) > 1:
            rng.shuffle(choices)
            return Question(f, style, tuple(choices))
        style = "type"
    return Question(f, style)


class Session:
    def __init__(self, progress: Progress, options: Options, rng: random.Random | None = None):
        self.progress = progress
        self.options = options
        self.rng = rng or random.Random()
        self.pending: deque[Question] = deque()
        self.asked = self.right = self.unaided = self.repeated = self.helped = 0
        self.misses: Counter[Form] = Counter()
        self.reasons: Counter[str] = Counter()
        self._batch()

    def _batch(self) -> None:
        o, rng = self.options, self.rng
        n = o.size or 20
        pool = self.progress.met()
        if o.mode in ("learn", "stage") and o.stage == 10:
            pool = list(stage_forms(10))
            targets = _contrasts(n, o.person, rng)
        elif o.mode == "learn":
            targets = _learn(o.stage, n, rng)
            pool = [f for f in forms() if f.stage <= o.stage]
        elif o.mode == "quick":
            targets = _quick(self.progress, n, date.today().toordinal(), rng)
        else:
            if o.mode == "stage":
                pool = list(stage_forms(o.stage))
            elif o.mode == "verb":
                pool = [f for f in forms() if f.base == o.verb]
            elif o.mode == "weak":
                pool = self.progress.weak()
            targets = _draw([f for f in pool if o.person in (-1, f.person)], n, rng)
            if o.mode == "weak":
                trouble = [f for f in pool if f.base in self.progress.records[f.skill].trouble]
                if trouble:
                    targets[::2] = _draw(trouble, n // 2, rng)
        if not targets:
            raise ValueError("No matching forms. Choose a different person or verb.")
        if not (o.mode in ("learn", "stage") and o.stage == 10):    # its pairs stay together
            _apart(targets)
        self.pool = pool
        for i, f in enumerate(targets):
            style = o.style
            if o.mode == "test":
                style = "sentence" if i % 2 else "type"
            elif o.mode in ("learn", "stage") and o.stage == 10:
                style = "sentence"
            elif style == "mix":
                style = ("choose" if o.mode == "learn" and i < 3 else
                         ("type", "sentence", "change", "type", "who")[i % 5])
            self.pending.append(_question(f, style, rng, pool))

    @property
    def current(self) -> Question | None:
        if not self.pending and not self.options.size:
            if self.options.mode == "weak" and not self.progress.weak():
                return None
            self._batch()
        return self.pending[0] if self.pending else None

    def answer(self, text: str, helped: bool = False) -> tuple[bool, str]:
        q = self.pending.popleft()
        f = q.form
        correct = q.correct(text)
        reason, note = ("", "") if correct else feedback(f, text, q.reverse)
        if q.retry:
            self.repeated += 1
            return correct, note
        self.asked += 1
        self.right += int(correct)
        self.helped += int(helped)
        self.unaided += int(correct and not helped)
        if helped and correct:
            reason = "help"
        self.progress.record(f, reason, q.typed, date.today().toordinal())
        if reason:
            self.reasons[reason] += 1
            self.misses[f] += 1
            if self.options.mode != "test":
                if not correct:
                    self.pending.insert(min(2, len(self.pending)),
                                        Question(f, "type", retry=True, reminder=True))
                    others = [x for x in self.pool if x.skill == f.skill and x.base != f.base]
                    if others:
                        self.pending.insert(min(5, len(self.pending)), Question(
                            self.rng.choice(others), "type", retry=True))
                self.pending.append(Question(f, "type", retry=True))
        o = self.options
        if (o.mode == "learn" and o.stage not in self.progress.done
                and self.asked >= (o.size or 10) and self.unaided >= 0.8 * self.asked):
            self.progress.done.append(o.stage)
        return correct, note


def review_prompts(f: Form) -> tuple[str, str]:
    return f"{f.gap} ({f.base})", f"{f.english} — {f.who}, {f.time}"


def add_reviews(conn: sqlite3.Connection, missed: Counter[Form]) -> int:
    """Explicit opt-in. Only schedule forms the ordinary lessons may already review."""
    from .forms import schedule
    opened = course.open_points(conn)
    added = 0
    with db.transaction(conn):
        for f, _ in missed.most_common():
            if f.point not in opened or course.is_known(conn, f.point):
                continue
            prompt, english = review_prompts(f)
            if schedule(conn, f.point, f.base, prompt, english, list(f.words)) is not None:
                added += 1
    return added
