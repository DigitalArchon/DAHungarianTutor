# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The order new words come in: first steps, then by level, common words first,
guided by a course's lessons when there is one.

1. First steps (resources/first_steps.tsv): greetings, please and thank you, yes and
   no, "I don't understand", numbers... in teaching order, before anything else. No
   word count puts them early enough: they are rarely written down.
2. Then by level, A1 to C1 (resources/word_levels.tsv: how soon a learner needs each
   common word, by AI, tools/build_word_levels.py). A word's level is its dictionary
   word's; a phrase's its hardest word's; a word not in the table gets one from how
   common it is.
3. Within a level, by how common: resources/word_ranks.tsv (tools/build_word_ranks.py,
   CC BY-SA 4.0) ranks dictionary words by written text (wordfreq) blended with
   everyday sentences (Tatoeba), every form counted for its dictionary word;
   word_forms.tsv puts each form on the same scale. A word card takes its dictionary
   word's rank, a card for one form (vagyok, tudom) that form's own; a phrase comes a
   little after its rarest word, so its words are met first.
4. A course whose decks are numbered lessons ("MagyarOK A1+: 5. Lecke", "Lesson 3",
   "Unit 2") guides: its levels set its words' (A1+ lessons are A1), and its lessons are
   spread across their level in the course's order, each lesson's words commonest
   first (MagyarOK lists them alphabetically). The level's other words are spread
   across the same span by how common they are, so the commonest still lead. A course
   orders by topic, not by frequency (every MagyarOK A1 lesson's words are about as
   common as the next's), so only its order is used, never a frequency match. A short
   lesson (under MIN_LESSON words: an introduction or alphabet lesson) doesn't guide,
   unless a phrasebook has it (MagyarOK 1's useful expressions: its first chapter's
   classroom phrases are few, and needed first). A lesson's phrases keep their
   lesson's place, however rare their words: a phrase is learnt whole.
Words with no rank and no level come last, in their decks' order.

`reorder` runs on a worker (the factory): it reads the dictionary for every word, a
second or so for thousands.
"""

from __future__ import annotations

import bisect
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from . import db, textnorm
from .grammar import morph
from .tts.cache import word_text

VERSION = "frequency-9"          # part of db state "word_order": bump to reorder again
LEVELS = ("A1", "A2", "B1", "B2", "C1")
# A word with no level in the table: its level from its rank (blended).
LEVEL_BY_RANK = (800, 2000, 5000, 10000)
MIN_LESSON = 30                  # words: a shorter lesson doesn't guide the order
TOLERANCE = 2.0                  # lessons: a course word this much rarer than its place moves
RARE = 30_000                    # the rank of a phrase word that has none
_LEVELS = ("", "A1", "A2", "B1", "B2", "C1", "C2")
_LESSON = re.compile(
    r"(?:\b([ABC][12])\+?\W*)?\b(\d+)\.?\s*(?:lecke|lesson|unit|chapter|fejezet)\b"
    r"|\b(?:lecke|lesson|unit|chapter)\s*(\d+)\b", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"^vala(mi|ki|hol|hova|honnan|mikor|milyen)", re.IGNORECASE)


def _table(name: str) -> dict[str, int]:
    text = resources.files("dateacher.resources").joinpath(name).read_text("utf-8")
    out: dict[str, int] = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            first, second, *_ = line.split("\t")
            rank, word = (first, second) if first.isdigit() else (second, first)
            out.setdefault(word, int(rank))
    return out


@lru_cache(maxsize=1)
def ranks() -> dict[str, int]:
    """Dictionary word -> rank (1 = the commonest)."""
    return _table("word_ranks.tsv")


@lru_cache(maxsize=1)
def levels() -> dict[str, int]:
    """Dictionary word -> its level, 0 (A1) .. 4 (C1)."""
    try:
        text = resources.files("dateacher.resources").joinpath("word_levels.tsv").read_text(
            "utf-8")
    except FileNotFoundError:
        return {}
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            word, level = line.split("\t")[:2]
            if level in LEVELS:
                out[word] = LEVELS.index(level)
    return out


@lru_cache(maxsize=1)
def first_steps() -> list[dict]:
    """The first steps, in teaching order: {group, hu, en, note, also, frame} (also: other
    English answers that count; frame: a phrase to say from English, with ___ for what
    to fill in first)."""
    text = resources.files("dateacher.resources").joinpath("first_steps.tsv").read_text(
        "utf-8")
    out = []
    for line in text.splitlines():
        if line and not line.startswith("#"):
            group, hu, en, *rest = line.split("\t")
            out.append({"group": group, "hu": hu, "en": en, "note": rest[0] if rest else "",
                        "also": [a.strip() for a in rest[1].split("|") if a.strip()]
                        if len(rest) > 1 else [],
                        "frame": rest[2].strip() if len(rest) > 2 else ""})
    return out


@lru_cache(maxsize=1)
def form_ranks() -> dict[str, int]:
    """Word form -> the rank a dictionary word as common as it would have."""
    return _table("word_forms.tsv")


def readings(h: morph.Hunspell, word: str) -> list[tuple[str, str]]:
    """(dictionary word, part of speech) for each reading of `word`, lowercase, without
    derivations (lakás is a word, not lakik). A compound is the whole word (tizenegy,
    not egy: the dictionary marks its parts pa:), a prefixed verb with its prefix (sp:,
    or pr: for some, kivan). A capitalised retry finds names (Budapesten). A word the
    dictionary only knows as derived from another (viszontlátásra) is a word of its
    own."""
    out, derived = [], False
    for analyses in (h.analyze(word), h.analyze(word.capitalize())):
        for a in analyses:
            stem = morph._field(a, "st")
            if not stem:
                continue
            if "ds:" in a:
                derived = True
                continue
            prefix = morph._field(a, "sp") or morph._field(a, "pr")
            parts = "".join(re.findall(r"\bpa:(\S+)", a))
            out.append(((prefix + parts + stem).lower(), morph._field(a, "po") or "?"))
        if out:
            break                         # the lowercase reading wins over a name's
    if not out and derived:
        out.append((word.lower(), "derived"))
    return sorted(set(out))


def word_rank(h: morph.Hunspell | None, word: str, as_card: bool = False) -> int | None:
    """How common `word` is, as a rank. In a phrase (as_card False): its dictionary
    word's, since knowing a word is knowing its forms. As a card of its own: a
    dictionary word's own rank, but a form's own (vagyok is not as early as van)."""
    table, low = ranks(), word.lower()
    words = {w for w, _ in readings(h, word)} if h is not None else set()
    if (low in words or h is None) and low in table:
        return table[low]
    if as_card and low in form_ranks():
        return form_ranks()[low]
    found = [table[w] for w in words if w in table]
    if found:
        return min(found)
    return form_ranks().get(low)


def entry_rank(h: morph.Hunspell | None, hu: str) -> tuple[int | None, bool]:
    """(rank, is a phrase): a word card's rank, or a phrase's rarest word's. A phrase
    word with no rank at all is rarer than any (RARE), unless it's a name in mid-sentence;
    placeholders like valamit in "hoz valamit" don't count."""
    words = [w for w in morph.words(word_text(hu)) if not _PLACEHOLDER.match(w)]
    if not words:
        return None, False
    if len(words) == 1:
        return word_rank(h, words[0], as_card=True), False
    found = []
    for i, w in enumerate(words):
        rank = word_rank(h, w)
        if rank is not None:
            found.append(rank)
        elif not (i > 0 and w[:1].isupper()):
            found.append(RARE)
    return (max(found) if found else None), True


def level_of_rank(rank: int) -> int:
    return bisect.bisect_right(LEVEL_BY_RANK, rank)


def entry_level(h: morph.Hunspell | None, hu: str) -> int | None:
    """A word card's level (its dictionary word's), or a phrase's hardest word's (a word
    with no rank: the last level, as for its rank)."""
    table = levels()
    found = []
    words = morph.words(word_text(hu))
    for i, w in enumerate(words):
        if _PLACEHOLDER.match(w) or (i > 0 and w[:1].isupper() and len(words) > 1):
            continue
        candidates = {w.lower()}
        if h is not None:
            candidates |= {x for x, _ in readings(h, w)}
        known = [table[c] for c in candidates if c in table]
        if known:
            found.append(min(known))
        else:
            rank = word_rank(h, w)
            if rank is not None:
                found.append(level_of_rank(rank))
            elif len(words) > 1:
                found.append(level_of_rank(RARE))
    return max(found) if found else None


def lesson_of(deck: str) -> tuple[str, int, int] | None:
    """(course, level, lesson) for a deck that is a numbered lesson: "MagyarOK+::MagyarOK
    A2+::MagyarOK A2+: 7. Lecke" is ("MagyarOK+", A2 = 2, 7)."""
    last = deck.split("::")[-1]
    m = _LESSON.search(last)
    if not m:
        return None
    level = (m.group(1) or "").upper()
    lesson = int(m.group(2) or m.group(3))
    return deck.split("::")[0].strip(), _LEVELS.index(level) if level in _LEVELS else 0, lesson


def _guide(conn: sqlite3.Connection) -> dict[int, tuple[int, int]]:
    """vocab id -> (its lesson's place in the guiding course, 0 = the first guiding
    lesson; the course's level for it: 1 = A1, 2 = A2, 0 if not given), for the course
    with the most lesson-numbered words. Short lessons (under MIN_LESSON words) are
    left out."""
    from . import addons
    same = addons.lesson_courses()       # MagyarOK 1's useful expressions: MagyarOK's lessons
    phrasebooks = {d for a in addons.catalogue() if a.phrasebook for d in a.decks}
    rows = conn.execute(
        "SELECT coalesce(l.card, s.vocab_id), s.deck FROM vocab_sources s "
        "LEFT JOIN card_links l ON l.member=s.vocab_id").fetchall()
    courses: dict[str, list[tuple[int, int, int]]] = {}
    kept: set[tuple[int, int]] = set()          # (level, lesson)s a phrasebook has
    for vid, deck in rows:
        found = lesson_of(deck)
        if found:
            course, level, lesson = found
            courses.setdefault(same.get(course, course), []).append((level, lesson, vid))
            if course in phrasebooks:
                kept.add((level, lesson))
    if not courses:
        return {}
    course = max(courses.values(), key=lambda notes: len({n[2] for n in notes}))
    size: dict[tuple[int, int], int] = {}
    for level, lesson, _ in course:
        size[(level, lesson)] = size.get((level, lesson), 0) + 1
    lessons = sorted(k for k, n in size.items() if n >= MIN_LESSON or k in kept)
    place = {key: i for i, key in enumerate(lessons)}
    out: dict[int, tuple[int, int]] = {}
    for level, lesson, vid in course:
        key = (level, lesson)
        if key in place and (vid not in out or place[key] < out[vid][0]):
            out[vid] = (place[key], level)
    return out


@dataclass
class Entry:
    """What placing one card needs."""
    key: object                          # a vocab id, or a word (the deck builder)
    rank: int | None = None              # how common (entry_rank)
    level: int | None = None             # 0 = A1 .. 4 = C1
    phrase: bool = False
    step: int | None = None              # its place in the first steps
    lesson: tuple[int, int] | None = None   # (lesson's place, course level) in the guide
    letter: bool = False
    old: int = 0                         # the decks' order: the last tie-break
    # A phrase made only of word cards: their keys. It comes right after the last of
    # them (Mi ez? right after ez), so a word gets used as soon as it's met.
    after: tuple = ()
    # One of those words is in another form in it than on its card (három hete: hét's).
    bent: bool = False


def arrange(entries: list[Entry]) -> list[Entry]:
    """The entries in the order they should come (see the module's notes)."""
    def level_of(e: Entry) -> int | None:
        if e.lesson and e.lesson[1]:
            return e.lesson[1] - 1                   # the course's level wins
        if e.level is not None:
            return e.level
        return level_of_rank(e.rank) if e.rank is not None else None

    def sort_rank(e: Entry) -> float:
        # A phrase a little after its rarest word, so its words come first.
        return e.rank * 1.15 + 25 if e.phrase else float(e.rank)

    bands: dict[int, list[Entry]] = {}
    keys: dict[int, tuple] = {}
    for i, e in enumerate(entries):
        if e.letter:
            keys[i] = (8, 0.0, e.old)
        elif e.step is not None:
            keys[i] = (0, float(e.step), e.old)
        elif e.rank is None and level_of(e) is None:
            keys[i] = (7, 0.0, e.old)
        else:
            bands.setdefault(level_of(e), []).append(e)
    index = {id(e): i for i, e in enumerate(entries)}
    for level, members in bands.items():
        lessons = sorted({e.lesson[0] for e in members if e.lesson})
        span = len(lessons) or 1
        slot = {lesson: n for n, lesson in enumerate(lessons)}
        # Another word goes where its commonness puts it among all of its level's words
        # (the course's too): the commonest at the start, whatever the guide holds.
        ranked = sorted(sort_rank(e) for e in members if e.rank is not None)
        for e in members:
            if e.lesson:
                continue
            if e.rank is None:
                keys[index[id(e)]] = (1 + level, float(span), e.old)
                continue
            share = (bisect.bisect_left(ranked, sort_rank(e)) + 0.5) / len(ranked)
            keys[index[id(e)]] = (1 + level, span * share, e.old)
        for lesson in lessons:
            mine = sorted((e for e in members if e.lesson and e.lesson[0] == lesson),
                          key=lambda e: (e.rank is None, sort_rank(e) if e.rank is not None
                                         else 0, e.old))
            for n, e in enumerate(mine):
                stage = slot[lesson] + (n + 0.5) / len(mine)
                if e.rank is not None and not e.phrase:
                    # Much rarer than its place (zeneszerző among the first lesson's
                    # family words): partway to where its commonness would put it.
                    by_rank = span * (bisect.bisect_left(ranked, sort_rank(e)) + 0.5) / len(ranked)
                    if by_rank > stage + TOLERANCE:
                        stage += (by_rank - stage - TOLERANCE) / 2
                keys[index[id(e)]] = (1 + level, stage, e.old)
    ordered = [entries[i] for i in sorted(range(len(entries)), key=lambda i: keys[i])]
    return _after_their_words(ordered)


def _after_their_words(ordered: list[Entry]) -> list[Entry]:
    """Each phrase made only of word cards right after the last of them (not a first
    step, which keeps its place, nor a course lesson's, which keeps its lesson). Nor
    does one go in among the first steps with a word in a form its card doesn't have:
    három hete (three weeks ago) came between seven and eight, for hét."""
    fixed = {e.key for e in ordered if not (e.after and e.step is None and not e.lesson)}
    place = {e.key: n for n, e in enumerate(ordered)}

    def among_first_steps(e: Entry) -> bool:
        last = ordered[max(place[k] for k in e.after)]
        return e.bent and last.step is not None

    movable = {id(e) for e in ordered if e.after and e.step is None and not e.lesson
               and all(k in fixed for k in e.after) and not among_first_steps(e)}
    stay = [e for e in ordered if id(e) not in movable]
    index = {e.key: n for n, e in enumerate(stay)}
    slots: dict[int, list[Entry]] = {}
    for e in ordered:
        if id(e) in movable:
            slots.setdefault(max(index[k] for k in e.after), []).append(e)
    out: list[Entry] = []
    for n, e in enumerate(stay):
        out.append(e)
        out.extend(slots.get(n, []))
    return out


def _words_of(h: morph.Hunspell | None, hu: str,
              cards: dict[str, object]) -> tuple[tuple, bool]:
    """(the word cards a phrase is made of, by their keys; whether one of them is in
    another form in it than on its card). No cards, (), if any word of it has none: a
    name or a placeholder (valamit) doesn't count."""
    words = morph.words(word_text(hu))
    found, bent = [], False
    for i, w in enumerate(words):
        if _PLACEHOLDER.match(w) or (i > 0 and w[:1].isupper()):
            continue
        candidates = [w.lower()] + ([x for x, _ in readings(h, w)] if h is not None else [])
        hit = next((c for c in candidates if c in cards), None)
        if hit is None:
            return (), False
        bent = bent or hit != w.lower()
        found.append(cards[hit])
    return (tuple(dict.fromkeys(found)), bent) if len(found) > 1 else ((), False)


def order(conn: sqlite3.Connection, h: morph.Hunspell | None) -> list[int]:
    """Every vocab id, in the order new words should come (see the module's notes)."""
    steps = {textnorm.normalize_answer(x["hu"]): i for i, x in enumerate(first_steps())}
    guide = _guide(conn)
    rows = conn.execute("SELECT id, key, hu, kind, intro_order FROM study_vocab").fetchall()
    cards: dict[str, object] = {}                # a word card's key -> its id
    for vid, key, _hu, kind, _old in rows:
        if kind == "word":
            cards.setdefault(key.split("#")[0], vid)
    entries = []
    for vid, _key, hu, kind, old in rows:
        if kind == "letter":
            entries.append(Entry(vid, letter=True, old=old))
            continue
        rank, phrase = entry_rank(h, hu)
        phrase = phrase or kind == "phrase"
        after, bent = _words_of(h, hu, cards) if phrase else ((), False)
        entries.append(Entry(vid, rank=rank, level=entry_level(h, hu), phrase=phrase,
                             step=steps.get(textnorm.normalize_answer(hu)),
                             lesson=guide.get(vid), old=old, after=after, bent=bent))
    return [e.key for e in arrange(entries)]


def _signature(conn: sqlite3.Connection) -> str:
    """Changes when words come, go or are corrected, or the ordering itself changes."""
    count, top, changed = conn.execute(
        "SELECT count(*), coalesce(max(id), 0), coalesce(max(updated_at), '') FROM vocab"
    ).fetchone()
    return f"{VERSION}:{count}:{top}:{changed}"


def reorder(conn: sqlite3.Connection) -> int:
    """Put every word in order (see the module's notes). Returns how many words."""
    h = morph.checker()
    ids = order(conn, h)
    with db.transaction(conn):
        conn.executemany("UPDATE vocab SET intro_order=? WHERE id=?",
                         [(n, vid) for n, vid in enumerate(ids, 1)])
        db.set_state(conn, "word_order", _signature(conn))
    # Some 13 MB, needed again only for the next ordering (after an import, say): not
    # kept all day in an app that sits in the tray.
    for table in (ranks, levels, form_ranks):
        table.cache_clear()
    return len(ids)


def needs_reorder(conn: sqlite3.Connection) -> bool:
    """New, removed or corrected words since the last ordering (or a new ordering)."""
    return db.get_state(conn, "word_order") != _signature(conn)
