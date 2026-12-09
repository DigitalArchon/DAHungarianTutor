# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Spaced repetition with FSRS: ratings from results, and seeding from Anki.

The user never rates themselves. The result decides:
  correct              -> Good (Hard if a hint was used or the answer was slow)
  accent-only mistake  -> Hard
  understood (the AI grader: a Hungarian would understand it, slips and all) -> Hard
  wrong                -> Again

"Slow" is timed from the first key pressed in the answer to Enter, and allows more for
a longer answer. During the first short steps (and again after a miss) Hard moves on as
Good does: FSRS would repeat the step, and an item always answered that way would come
back every few minutes and never leave them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fsrs import Card, Rating, Scheduler, State

from .anki.model import Review

SLOW_MS = 15_000         # a correct answer slower than this counts as Hard,
SLOW_MS_PER_CHAR = 1_000  # plus this for each letter of the answer expected


def make_scheduler(desired_retention: float = 0.9, fuzz: bool = True) -> Scheduler:
    return Scheduler(desired_retention=desired_retention, enable_fuzzing=fuzz)


def slow_ms(answer_chars: int) -> int:
    """How long a right answer may take before it counts as slow: a sentence takes
    longer to type than a word."""
    return SLOW_MS + SLOW_MS_PER_CHAR * answer_chars


def rating_for(result: str, hint_used: bool = False, latency_ms: int | None = None,
               answer_chars: int = 0) -> Rating:
    if result in ("correct", "variant"):
        if hint_used or (latency_ms is not None and latency_ms > slow_ms(answer_chars)):
            return Rating.Hard
        return Rating.Good
    if result in ("accent", "understood"):
        return Rating.Hard
    return Rating.Again


@dataclass
class Outcome:
    card: Card
    due: datetime


def review(scheduler: Scheduler, state_json: str | None, rating: Rating,
           when: datetime | None = None) -> Outcome:
    card = Card.from_json(state_json) if state_json else Card()
    if rating == Rating.Hard and card.state in (State.Learning, State.Relearning):
        rating = Rating.Good        # right, so on to the next step (see the module's notes)
    card, _ = scheduler.review_card(card, rating, review_datetime=when or datetime.now(UTC))
    return Outcome(card, card.due)


def introduce(when: datetime | None = None) -> Card:
    """A new word's first showing: due again shortly, in FSRS's learning steps."""
    when = when or datetime.now(UTC)
    return Card(due=when)


def seed_from_anki(scheduler: Scheduler, reviews: list[Review], ivl_days: int,
                   now: datetime | None = None, due: datetime | None = None) -> Card | None:
    """Replay Anki's review history through FSRS, so known words start known.

    Without a history (some shared decks carry intervals but no log) a review
    card is given a stability equal to its interval, due when Anki has it due
    (`due`, when known; otherwise now), last reviewed an interval before that.
    """
    now = now or datetime.now(UTC)
    graded = [r for r in reviews if 1 <= r.ease <= 4 and r.kind in (0, 1, 2, 3)]
    if graded:
        card = Card()
        for r in graded:
            when = datetime.fromtimestamp(r.at_ms / 1000, UTC)
            if card.last_review and when < card.last_review:
                continue
            card, _ = scheduler.review_card(card, Rating(r.ease), review_datetime=when)
        return card
    if ivl_days > 0:
        due = due or now
        last = min(due - timedelta(days=ivl_days), now)
        return Card(state=State.Review, stability=float(ivl_days), difficulty=5.0,
                    due=due, last_review=last, step=None)
    return None
