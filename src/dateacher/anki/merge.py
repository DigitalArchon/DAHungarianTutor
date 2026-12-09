# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Merge candidates from every deck into one word each, choosing the best parts.

The same Hungarian word often comes from several decks. It is kept once, and
each part is taken from the source that does it best:

- definition: the best-scoring English (see definition_score). Every other
  deck's meanings are still accepted as answers.
- spelling: lowercase beats a deck that capitalises everything ("Angol").
- audio: every recording is kept, human ones before text-to-speech, so
  replaying cycles through different voices.
- pictures: every one is kept, files already on disk before web links.
- examples, word forms, part of speech: pooled from all sources.

Every choice is recorded with its reason, for the word list to show.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .. import textnorm
from .mapping import Candidate, is_remote, is_tts
from .model import Review


@dataclass
class Merged:
    key: str
    kind: str
    hu: str
    en: str
    meanings: list[str]
    hu_variants: list[str]
    pos: str
    forms: str
    examples: list[dict[str, str]]
    audio: list[str]
    images: list[str]
    choice: dict[str, str]
    sources: list[Candidate]
    # Anki's review history to seed each direction from, oldest first.
    seeds: dict[str, list[Review]] = field(default_factory=dict)
    seed_ivl: dict[str, int] = field(default_factory=dict)
    seed_due: dict[str, datetime | None] = field(default_factory=dict)   # with seed_ivl
    intro_order: int = 0


def _natural(text: str) -> list:
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", text)]


def meaning_key(text: str) -> str:
    """'To speak.' and 'speak' agree; so do 'Thank you!' and 'thank you'."""
    text = textnorm.normalize_answer(re.sub(r"\([^)]*\)", "", text))
    return re.sub(r"^(to|a|an|the)\s+", "", text).strip(" .!?")


def definition_score(c: Candidate, sloppy_caps: bool, agreeing: int = 0) -> float:
    if not c.en.strip():
        return float("-inf")
    score = 0.75 * agreeing            # other decks give the same meaning
    score += 0.25 * c.richness         # curated decks fill more fields
    if c.pos:
        score += 0.5
    if len(c.meanings) > 1:
        score += 0.25                  # lists more than one sense
    if len(c.en) > 60 and c.kind == "word":
        score -= 1                     # a sentence where a gloss should be
    if sloppy_caps:
        score -= 1                     # this deck capitalises everything
    if re.search(r"(\w)\1\1", c.en):
        score -= 0.5                   # "Sorrry"
    return score


_FRAMED = re.compile(r"(?<!\w)(vala|vki|vmi)\w*", re.I)


_NOT_CONTENT = {"sth", "something", "somebody", "someone", "the", "and", "have", "for",
                "with", "from", "into", "onto", "about", "somewhere", "to", "be", "of", "on",
                "in", "an", "at", "by", "it", "he", "she", "you", "or", "as", "is", "sb"}


def _gloss_words(cands: list[Candidate]) -> set[str]:
    return {w for c in cands for m in c.meanings + [c.en]
            for w in re.findall(r"[a-z]{2,}", m.casefold())} - _NOT_CONTENT


def _is_verb(c: Candidate) -> bool:
    return "verb" in c.pos.split("/") or c.en.casefold().startswith("to ")


def _split_homographs(key: str, group: list[Candidate]) -> list[tuple[str, list[Candidate]]]:
    """Dropping a verb frame can make two words share a key: hat valamire 'to affect'
    and hat 'six'. When an entry that had a frame meets entries that aren't verbs, the
    framed ones are kept apart. (Parts of speech alone are too unreliable across decks
    to split on: one deck calls vizsgázik a noun.)"""
    framed = [c for c in group if _FRAMED.search(c.hu)]
    plain = [c for c in group if c not in framed]
    if (not framed or not plain or all(_is_verb(c) for c in plain)
            or not any(_is_verb(c) for c in framed)):
        return [(key, group)]          # "elégedetlen valamivel" is still elégedetlen
    # A plain entry that means what the framed one does ("hat = affect" in a dictionary
    # deck), or is a verb, is the same word without its frame. The rest are another word
    # ("six") only when that's clear: decks agreeing on it, or a part of speech saying
    # so. One odd gloss ("aggódik = be anxious") is the same verb, put another way.
    verb_words = _gloss_words(framed)
    same = [c for c in plain if _is_verb(c) or _gloss_words([c]) & verb_words]
    other = [c for c in plain if c not in same]
    agreed = Counter(w for c in other for w in _gloss_words([c]))
    clear = ((len(other) >= 2 and any(n >= 2 for n in agreed.values()))
             or (len(other) == 1 and bool(other[0].pos)))
    if not clear or _gloss_words(other) & _gloss_words(framed + same):
        return [(key, group)]              # the same word with and without its frame
    for c in framed + same:
        c.key = f"{key}#verb"
    return [(key, other), (f"{key}#verb", framed + same)]


def recordings_description(names: list[str]) -> str:
    human = sum(not is_tts(name) for name in names)
    return (f"{human} recording(s) by people, {len(names) - human} "
            "text-to-speech; people first")


def merge(cands: list[Candidate]) -> list[Merged]:
    groups: dict[str, list[Candidate]] = {}
    for c in cands:
        groups.setdefault(c.key, []).append(c)
    words = []
    for key, group in groups.items():
        lead = [c for c in group if not c.audio_only]
        lent = [c for c in group if c.audio_only]
        if not lead:
            continue                     # only a recordings-only add-on has it
        for k, g in _split_homographs(key, lead):
            w = _merge_group(k, g)
            if lent:
                _lend_recordings(w, lent)
            words.append(w)
    # No deck gives it any English: it could never be answered.
    words = [w for w in words if w.en.strip() or w.kind == "letter"]
    _assign_order(words)
    return words


def _lend_recordings(w: Merged, lent: list[Candidate]) -> None:
    """A recordings-only add-on's notes give the word their recordings, after its own
    people's recordings and before text-to-speech, and are kept with it (so the next
    import finds them again); nothing else of theirs counts."""
    audio = list(dict.fromkeys(w.audio + [a for c in lent for a in c.audio]))
    w.audio = sorted(audio, key=lambda a: is_tts(a))
    if w.audio:
        w.choice["audio"] = recordings_description(w.audio)
    w.sources = w.sources + lent


def _merge_group(key: str, group: list[Candidate]) -> Merged:
    group = sorted(group, key=lambda c: c.note.note_id)
    has_lower = any(c.hu[:1].islower() for c in group)

    def sloppy(c: Candidate) -> bool:
        return has_lower and c.hu[:1].isupper()

    keys = [{meaning_key(m) for m in c.meanings} - {""} for c in group]

    def agreeing(i: int) -> int:
        return sum(1 for j, other in enumerate(keys) if j != i and keys[i] & other)

    scored = [(definition_score(c, sloppy(c), agreeing(i)), -c.note.note_id, i)
              for i, c in enumerate(group)]
    best = group[max(scored)[2]]
    choice = {"definition": f"{best.note.deck} ({best.note.notetype})"}
    if len(group) > 1:
        others = [c.note.deck for c in group if c is not best]
        choice["definition"] += f", preferred over {', '.join(others)}"

    spelled = sorted(group, key=lambda c: (sloppy(c), -c.richness, c.note.note_id))[0]
    if spelled is not best:
        choice["spelling"] = f"{spelled.note.deck}"

    meanings: list[str] = []
    for c in [best] + [c for c in group if c is not best]:
        meanings += c.meanings
    meanings = list({m.casefold(): m for m in reversed(meanings)}.values())[::-1]

    # Grading ignores case, so only forms that differ by more than case count.
    variants = list(dict.fromkeys(
        v for c in group for v in [c.hu] + c.hu_variants
        if v.casefold() != spelled.hu.casefold()
    ))

    pos = best.pos or next((c.pos for c in group if c.pos), "")
    forms = next((c.forms for c in sorted(group, key=lambda c: -c.richness) if c.forms), "")
    examples: list[dict[str, str]] = []
    seen = set()
    for c in sorted(group, key=lambda c: -c.richness):
        for ex in c.examples:
            if ex["hu"].casefold() not in seen:
                seen.add(ex["hu"].casefold())
                examples.append(ex)

    audio = [a for c in group for a in c.audio]
    audio = sorted(dict.fromkeys(audio), key=lambda a: is_tts(a))  # stable: human first
    if audio:
        choice["audio"] = recordings_description(audio)
    images = [i for c in group for i in c.images]
    images = sorted(dict.fromkeys(images), key=lambda i: is_remote(i))

    m = Merged(
        key=key, kind=best.kind, hu=spelled.hu, en=best.en, meanings=meanings,
        hu_variants=variants, pos=pos, forms=forms, examples=examples,
        audio=audio, images=images, choice=choice, sources=group,
    )
    # Seed each direction from the Anki card with the most reviews.
    for c in group:
        for card in c.note.cards:
            if card.ctype == 0:
                # New in Anki, whatever its log says: reset ("Forget"), or a shared deck
                # whose author's practice is still in the log.
                continue
            direction = c.card_direction(card)
            have = m.seeds.get(direction)
            if card.reviews and (have is None or len(card.reviews) > len(have)):
                m.seeds[direction] = card.reviews
                m.seed_ivl[direction] = card.ivl
            elif (not card.reviews and card.ivl > 0 and direction not in m.seeds
                  and card.ivl > m.seed_ivl.get(direction, 0)):
                # A review card with no log (some shared decks): its interval and,
                # where the reader knows it, its due date are all there is to go on.
                m.seed_ivl[direction] = card.ivl
                m.seed_due[direction] = card.due
    return m


def _assign_order(words: list[Merged]) -> None:
    """The order new words are introduced in.

    Words before phrases and letters; then words found in more decks (the
    core vocabulary); then by deck (natural order, so "Lecke 2" comes before
    "Lecke 10") and position within the deck.
    """
    def sort_key(m: Merged):
        own = [c for c in m.sources if not c.audio_only] or m.sources
        first = min(own, key=lambda c: (_natural(c.note.deck), c.note.note_id))
        return (
            {"word": 0, "phrase": 1, "letter": 2}[m.kind],
            -len({c.note.deck for c in own}),
            _natural(first.note.deck),
            first.note.note_id,
        )

    for n, m in enumerate(sorted(words, key=sort_key)):
        m.intro_order = n
