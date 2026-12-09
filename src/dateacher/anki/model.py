# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What both Anki readers produce: notes with their cards and review history."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

# A note's field is cut at this length when read: no card needs more (the longest in
# the decks DATeacher knows is under 1,000), and the clean-up's patterns take time in
# proportion to the square of a field's length, which a crafted deck could use.
MAX_FIELD_CHARS = 10_000
ROW_LIMITS = {"notes": 150_000, "cards": 450_000, "revlog": 1_000_000}
MAX_FIELDS_BYTES = 192 << 20


@dataclass(frozen=True)
class Review:
    at_ms: int      # when, in Unix milliseconds
    ease: int       # 1 Again, 2 Hard, 3 Good, 4 Easy; 0 = manual reschedule
    kind: int       # 0 learn, 1 review, 2 relearn, 3 filtered, 4 manual, 5 rescheduled
    ivl: int        # interval after it; days if > 0, -seconds if < 0


@dataclass
class Card:
    card_id: int
    ord: int
    deck: str
    ctype: int      # 0 new, 1 learning, 2 review, 3 relearning
    ivl: int        # days (review cards)
    reps: int
    lapses: int
    reviews: list[Review] = field(default_factory=list)
    due: datetime | None = None     # when Anki has a review card due (None: not known)


@dataclass
class Note:
    note_id: int
    notetype: str
    fields: dict[str, str]          # field name -> HTML, in the note type's order
    tags: list[str]
    cards: list[Card] = field(default_factory=list)

    media: dict[str, str] = field(default_factory=dict)  # original name -> local file for this note

    @property
    def deck(self) -> str:
        return self.cards[0].deck if self.cards else ""


class MediaSource(Protocol):
    def media_bytes(self, name: str) -> bytes | None: ...
