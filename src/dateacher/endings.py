# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What a mistaken ending means: házba for
házban is "into", not "in". Written by hand, so it works with no AI key: an answer that
differs from the right one only in its ending is told what each ending says."""

from __future__ import annotations

import re
from collections import Counter

from . import textnorm

# Each ending's forms (the vowel matches the word's) and what it says, in plain words.
ENDINGS: list[tuple[tuple[str, ...], str]] = [
    (("ban", "ben"), "in"),
    (("ba", "be"), "into"),
    (("ból", "ből"), "out of"),
    (("on", "en", "ön", "n"), "on"),
    (("ra", "re"), "onto"),
    (("ról", "ről"), "off, about"),
    (("nál", "nél"), "at (someone's)"),
    (("hoz", "hez", "höz"), "to (someone, something)"),
    (("tól", "től"), "from (someone)"),
    (("val", "vel"), "with"),
    (("nak", "nek"), "to, for (someone)"),
]
_ALL = sorted(((form, forms, meaning) for forms, meaning in ENDINGS for form in forms),
              key=lambda x: -len(x[0]))
_LONG = str.maketrans("áé", "ae")
# Towns that take the 'on' endings, and Hungary itself: there on, onto and off say in, to
# and from (Budapesten is in Budapest). Others take -ban/-ben like any place: Debrecenben.
_ON_PLACES = {name.casefold().translate(_LONG): name for name in (
    "Budapest", "Szeged", "Pécs", "Miskolc", "Kecskemét", "Szolnok", "Székesfehérvár",
    "Nyíregyháza", "Szombathely", "Békéscsaba", "Kaposvár", "Zalaegerszeg", "Tatabánya",
    "Szekszárd", "Siófok")} | {"Magyarország".casefold().translate(_LONG): "Hungary"}
_AT_A_PLACE = {"on": "in", "onto": "to", "off, about": "from or about"}
_TALK = {"beszélek", "beszélsz", "beszél", "beszélünk", "beszéltek", "beszélnek",
         "beszélgetek", "beszélgetsz", "beszélget", "beszélgetünk", "beszélgettek",
         "beszélgetnek"}
_TRAVEL = {"jövök", "jössz", "jön", "jövünk", "jöttök", "jönnek",
           "jöttem", "jöttél", "jött", "jöttünk", "jöttetek", "jöttek",
           "indulok", "indulsz", "indul", "indulunk", "indultok", "indulnak"}


def _split(word: str) -> tuple[str, str, tuple[str, ...], str] | None:
    """(stem, ending, its forms, what it says) for a word ending in one of ENDINGS (the
    longest), or None. A stem of at least two letters."""
    low = word.casefold()
    for form, forms, meaning in _ALL:
        if low.endswith(form) and len(low) - len(form) >= 2:
            return low[:-len(form)], form, forms, meaning
    return None


def ending(word: str) -> str | None:
    """The ending the word is read as having, by its first form: "ban" for házban and
    for kertben; None for a word with none of ENDINGS."""
    parts = _split(word)
    return parts[2][0] if parts else None


def _says(parts: tuple[str, str, tuple[str, ...], str], sentence: str) -> str:
    """What the word's ending says: "onto", or for one of _ON_PLACES "to Budapest"."""
    stem, _, _, meaning = parts
    place = _ON_PLACES.get(stem.translate(_LONG))
    if not place or meaning not in _AT_A_PLACE:
        return meaning
    gloss = _AT_A_PLACE[meaning]
    if meaning == "off, about":
        # A place and one familiar verb, in either order. In a longer sentence
        # we can't reliably tell which verb goes with the place, so give both.
        words = re.findall(r"\w+", sentence.casefold())
        if len(words) == 2:
            if _TALK.intersection(words):
                gloss = "about"
            elif _TRAVEL.intersection(words):
                gloss = "from"
    return f"{gloss} {place}"


def _same_stem(a: str, b: str) -> bool:
    """Stems that are one word's: the same, or a final a/e lengthened (iskola/iskolá)."""
    return textnorm.strip_accents(a) == textnorm.strip_accents(b) or \
        a.translate(_LONG) == b.translate(_LONG)


def _unmatched(words: list[str], others: list[str]) -> list[str]:
    """The words that aren't in the other sentence as they stand, each counted once."""
    there = Counter(w.casefold() for w in others)
    left = []
    for word in words:
        if there[word.casefold()] > 0:
            there[word.casefold()] -= 1
        else:
            left.append(word)
    return left


def mismatch(answer: str, expected: str) -> tuple[str, str] | None:
    """(the word typed, the word expected): the first word of the answer whose ending
    differs from the right answer's on the same word; None if there's none. A word typed
    as the right answer has it is right, and isn't looked at: Házról házra járunk ma
    has one word too many, not a wrong ending on házról."""
    given = re.findall(r"[\wáéíóöőúüű]+", answer)
    right = re.findall(r"[\wáéíóöőúüű]+", expected)
    given, right = _unmatched(given, right), _unmatched(right, given)
    for g in given:
        mine = _split(g)
        if not mine:
            continue
        for r in right:
            theirs = _split(r)
            if (theirs and theirs[3] != mine[3] and _same_stem(mine[0], theirs[0])):
                return g, r
    return None


def feedback(answer: str, expected: str, *, sentence: str = "") -> str:
    """One line on the ending: "Házba means 'into' (-ba/-be); for 'in', it's házban
    (-ban/-ben).", for the first word of the answer whose ending differs from the right
    answer's on the same word; "" if there's none. It reads every ending as a noun's:
    the caller makes sure the word is one (lessons.ending_note), not a verb (várnak) or
    another word that only ends the same way (nagyon, very)."""
    pair = mismatch(answer, expected)
    if pair is None:
        return ""
    g, r = pair
    mine, theirs = _split(g), _split(r)
    given, wanted = _says(mine, sentence or answer), _says(theirs, sentence or expected)
    return (f"{g[:1].upper() + g[1:]} means '{given}' (-{'/-'.join(mine[2])}); "
            f"for '{wanted}', it's {r} (-{'/-'.join(theirs[2])}).")
