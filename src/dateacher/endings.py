# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What a mistaken ending means: házba for
házban is "into", not "in". Written by hand, so it works with no AI key: an answer that
differs from the right one only in its ending is told what each ending says."""

from __future__ import annotations

import re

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


def _same_stem(a: str, b: str) -> bool:
    """Stems that are one word's: the same, or a final a/e lengthened (iskola/iskolá)."""
    long = str.maketrans("áé", "ae")
    return textnorm.strip_accents(a) == textnorm.strip_accents(b) or \
        a.translate(long) == b.translate(long)


def mismatch(answer: str, expected: str) -> tuple[str, str] | None:
    """(the word typed, the word expected): the first word of the answer whose ending
    differs from the right answer's on the same word; None if there's none."""
    given = re.findall(r"[\wáéíóöőúüű]+", answer)
    right = re.findall(r"[\wáéíóöőúüű]+", expected)
    for g in given:
        mine = _split(g)
        if not mine:
            continue
        for r in right:
            theirs = _split(r)
            if (theirs and theirs[3] != mine[3] and _same_stem(mine[0], theirs[0])):
                return g, r
    return None


def feedback(answer: str, expected: str) -> str:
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
    return (f"{g[:1].upper() + g[1:]} means '{mine[3]}' (-{'/-'.join(mine[2])}); "
            f"for '{theirs[3]}', it's {r} (-{'/-'.join(theirs[2])}).")
