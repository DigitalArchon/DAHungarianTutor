# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build DAHungarianTutor's own vocabulary deck from open sources, in stages:

    uv run python tools/build_deck.py pick   [--count N]   the words, most common first
    uv run python tools/build_deck.py gather [--count N]   their meanings, forms, examples
    uv run python tools/build_deck.py write  [--limit N] [--model M]    the cards, by AI
    uv run python tools/build_deck.py fix                         write again what failed
    uv run python tools/build_deck.py review [--reviewer M]       a second model's reading
    uv run python tools/build_deck.py distinguish   words that show the same English, told apart
    uv run python tools/build_deck.py notes         notes that explain (parts, literal meanings)
    uv run python tools/build_deck.py steps                   the first steps' examples
    uv run python tools/build_deck.py audio        native recordings from Wikimedia Commons
    uv run python tools/build_deck.py export [--limit N]          into the app's resources

Words added later, to a deck already shipped (in a cache of their own, so the deck's
own cache is left as it is):

    tools/build_deck.py gather --words LIST --cache C       the listed words
    tools/build_deck.py write | review --cache C            as above
    tools/build_deck.py distinguish --against-shipped --cache C   apart from the shipped cards
    tools/build_deck.py append [--replaces ID ...] --cache C   onto resources/deck.jsonl

pick     the words, in the order they come: by level (word_levels.tsv, A1 first),
         and within a level by a lesson-numbered course's order where one is in the
         --guide profile (MagyarOK: its order only, never its content) and by how common
         the word is (word_ranks.tsv). Only words Wiktionary (Kaikki's extract) has a
         Hungarian entry for; not names, and not words that are only a prefix or a
         suffix. The first steps (first_steps.tsv) come before them, as cards of their own.
gather   for each: Wiktionary's senses (without obsolete, archaic, rare or dialect
         ones), the key forms a noun or adjective table gives (plural, accusative,
         comparative), the pronunciation; and Tatoeba sentence pairs that use the word
         in some form and otherwise only words that come before it in the deck (so an
         example never needs a word not yet met), shortest first.

The data lives in the build cache (--cache; tools/buildtools.py), downloaded once and
checked by sha256 below:
  kaikki/kaikki-hungarian.jsonl.gz   https://kaikki.org/dictionary/Hungarian/ (CC BY-SA 4.0,
                                     Wiktionary's contributors)
  tatoeba/hun-eng.zip, hun.txt       https://www.manythings.org/anki/hun-eng.zip (CC BY
                                     2.0 FR, each sentence's authors in its last column)
write    the AI turns each word's material into a learner's card: the meaning to show
         and the others to accept, the key forms, a short note, two examples (a
         Tatoeba pair where one fits; its own, built only from words that come earlier,
         where none does). Then the dictionary checks every form is a form of the word,
         and every example of the AI's own uses only words that come before the word.
         Resumable: words already written are kept.
distinguish  cards that show the learner the same English (an English -> Hungarian card
         can't say which word it wants) get an English that tells each apart and a note
         on when each is used; checked that no two still match, then reviewed by a
         second model and written again where it finds a problem. The first steps are
         written by hand (first_steps.tsv) and stay as they are.
notes    notes written for the cards (literal/out-*.jsonl in the cache, by AI agents:
         a word's parts or literal meaning where they help, and the meaning of every
         Hungarian word a note names), read by a second model; what it flags is written
         again and read again, and a note still flagged keeps its old wording.
steps    two examples for each first step: Tatoeba pairs that use it word for word and
         otherwise only first steps and the commonest words, or the AI's own, built
         from the same; checked and reviewed as the cards are.
Output: deck/{picked,gathered,written,steps}.jsonl in the cache. Everything read from
the downloads is data: parsed as JSON or text, never run. At most --max-calls AI calls
in a run.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

from dateacher import frequency, textnorm  # noqa: E402
from dateacher.grammar import morph  # noqa: E402

CACHE = buildtools.default_cache()
KAIKKI = CACHE / "kaikki" / "kaikki-hungarian.jsonl.gz"
KAIKKI_SHA256 = "fd68f9a34aafe2e866880dc0fa10b553117f96da692dea6f5740f603c2ccebaa"
TATOEBA_ZIP = CACHE / "tatoeba" / "hun-eng.zip"
TATOEBA_SHA256 = "686f5655faaada849f07d9feabf55ea0d276b37806483cc5dd134ad9e063f3e5"
TATOEBA = CACHE / "tatoeba" / "hun.txt"
OUT = CACHE / "deck"

SKIP_POS = {"prefix", "suffix", "name", "abbrev", "symbol", "character", "infix",
            "interfix", "proverb", "phrase", "affix"}
SKIP_SENSE = {"obsolete", "archaic", "dated", "rare", "dialectal", "historical",
              "nonstandard", "misspelling", "uncommon", "regional", "poetic"}
FORM_TAGS = {"plural": "plural", "accusative,singular": "accusative",
             "comparative": "comparative", "superlative": "superlative"}
MAX_WORDS = 10           # in an example sentence
SLACK = 1.25             # an example's other words may be a little later than the word
CORE = 300               # ...and the first words' examples may use any of the first 300


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_downloads() -> None:
    for path, want, url in ((KAIKKI, KAIKKI_SHA256, "https://kaikki.org/dictionary/Hungarian/"),
                            (TATOEBA_ZIP, TATOEBA_SHA256,
                             "https://www.manythings.org/anki/hun-eng.zip")):
        if not path.exists() or sha256(path) != want:
            sys.exit(f"{path} is missing or not the file this build was made from "
                     f"(sha256 {want[:12]}...): download it from {url}")


def kaikki_entries() -> dict[str, list[dict]]:
    """word -> its Hungarian entries (each reading: pos, senses, forms, sounds)."""
    out: dict[str, list[dict]] = defaultdict(list)
    with gzip.open(KAIKKI, "rt", encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            if e.get("lang_code") == "hu" and isinstance(e.get("word"), str):
                out[e["word"]].append(e)
    return out


def senses_of(entry: dict) -> list[str]:
    out = []
    for s in entry.get("senses", []):
        tags = set(s.get("tags", [])) | set(s.get("raw_tags", []))
        if tags & SKIP_SENSE or "form-of" in tags or "alt-of" in tags:
            continue
        gloss = (s.get("glosses") or [""])[-1].strip()
        if gloss and gloss not in out:
            out.append(gloss)
    return out


def forms_of(entry: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for fm in entry.get("forms", []):
        tags = ",".join(sorted(fm.get("tags", [])))
        if "error-unrecognized-form" in tags:
            continue
        for want, name in FORM_TAGS.items():
            if tags == ",".join(sorted(want.split(","))) and name not in out:
                out[name] = fm.get("form", "")
    return out


def guide_lessons(db_path: Path | None) -> dict[str, tuple[int, int]]:
    """From a DAHungarianTutor profile with a lesson-numbered course (MagyarOK): each of its
    single words' dictionary word -> (its lesson's place, course level). Only the order
    is used, never content."""
    if db_path is None or not db_path.exists():
        return {}
    import sqlite3
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    h = morph.checker()
    hu_of = dict(conn.execute("SELECT id, hu FROM vocab"))
    out: dict[str, tuple[int, int]] = {}
    for vid, (lesson, level) in frequency._guide(conn).items():
        words = morph.words(hu_of[vid])
        if len(words) == 1:
            for w, _ in frequency.readings(h, words[0]):
                if w not in out or lesson < out[w][0]:
                    out[w] = (lesson, level)
    conn.close()
    return out


def pick(count: int, guide_db: Path | None) -> list[dict]:
    """The words of the deck, in the order they come (frequency.arrange: by level, A1
    first; within a level the guiding course's lessons and how common the word is). The
    first steps (resources/first_steps.tsv) come before all of them, as cards of their
    own, so they aren't picked here."""
    entries = kaikki_entries()
    levels = frequency.levels()
    guide = guide_lessons(guide_db)
    steps = {x["hu"].lower().strip("!?.") for x in frequency.first_steps()}
    candidates: dict[str, dict] = {}
    for word, rank in sorted(frequency.ranks().items(), key=lambda kv: kv[1]):
        if word in steps:
            continue                       # a first step already (igen, kettő...)
        readings = [e for e in entries.get(word, []) if e.get("pos") not in SKIP_POS]
        if not readings or not any(senses_of(e) for e in readings):
            continue
        candidates[word] = {"word": word, "rank": rank, "guide": word in guide,
                            "pos": sorted({e["pos"] for e in readings if senses_of(e)})}
        if len(candidates) >= count * 4:
            break
    arranged = frequency.arrange([
        frequency.Entry(w, rank=c["rank"], level=levels.get(w), lesson=guide.get(w),
                        old=c["rank"]) for w, c in candidates.items()])
    out = []
    for e in arranged[:count]:
        c = candidates[e.key]
        level = e.lesson[1] - 1 if e.lesson and e.lesson[1] else levels.get(
            e.key, frequency.level_of_rank(c["rank"]))
        out.append(dict(c, level=frequency.LEVELS[level]))
    return out


def pick_words(path: Path) -> list[dict]:
    """The words of a list (tab-separated, the word first; # starts a comment), for cards
    added to a deck already shipped: each with its rank (a phrase's: its rarest word's)
    and level, by the same tables as pick."""
    entries = kaikki_entries()
    levels = frequency.levels()
    out = []
    for line in path.read_text("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        word = line.split("\t")[0].strip()
        rank = frequency.entry_rank(None, word.replace("…", " "))[0] or frequency.RARE
        level = levels.get(word, frequency.level_of_rank(rank))
        out.append({"word": word, "rank": rank, "guide": False,
                    "pos": sorted({e["pos"] for e in entries.get(word, []) if senses_of(e)}),
                    "level": frequency.LEVELS[level]})
    return out


def tatoeba_pairs() -> list[dict]:
    pairs = []
    for line in TATOEBA.read_text("utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            # "CC-BY 2.0 (France) Attribution: tatoeba.org #2877272 (CM) & #4422324 (x)":
            # each sentence's id and its author, not the licence's "(France)".
            found = re.findall(r"#(\d+) \(([^)]*)\)", parts[2])
            ids, authors = [i for i, _ in found], [a for _, a in found]
            pairs.append({"en": parts[0], "hu": parts[1], "ids": ids, "authors": authors})
    return pairs


def gather(picked: list[dict]) -> list[dict]:
    h = morph.checker()
    entries = kaikki_entries()
    rank_of = {p["word"]: p["rank"] for p in picked}
    words_of: dict[str, set[str]] = {}

    def lemmas(token: str) -> set[str]:
        if token not in words_of:
            words_of[token] = {w for w, _ in frequency.readings(h, token)}
        return words_of[token]

    # Each sentence once: the dictionary words of each token, and the rarest one's rank.
    by_word: dict[str, list[tuple[float, dict]]] = defaultdict(list)
    for pair in tatoeba_pairs():
        tokens = morph.words(pair["hu"])
        if not tokens or len(tokens) > MAX_WORDS:
            continue
        per_token = [lemmas(t) for t in tokens]
        if any(not ws for ws in per_token):
            continue                        # a word the dictionary doesn't know
        token_ranks = [min((rank_of.get(w) or frequency.ranks().get(w) or 10**6)
                           for w in ws) for ws in per_token]
        for ws in per_token:
            for w in ws:
                if w in rank_of:
                    others = [x for x, t in zip(token_ranks, per_token, strict=True)
                              if w not in t]
                    worst = max(others, default=0)
                    if worst <= rank_of[w] * SLACK:
                        by_word[w].append((len(tokens), pair))
    out = []
    for p in picked:
        readings = [e for e in entries.get(p["word"], []) if e.get("pos") not in SKIP_POS]
        found = sorted(by_word.get(p["word"], []), key=lambda t: (t[0], len(t[1]["hu"])))
        seen, examples = set(), []
        for _, pair in found:
            if pair["hu"] not in seen:
                seen.add(pair["hu"])
                examples.append(pair)
            if len(examples) >= 5:
                break
        out.append(dict(p, readings=[{
            "pos": e["pos"], "senses": senses_of(e)[:4], "forms": forms_of(e),
            "ipa": next((s["ipa"] for s in e.get("sounds", []) if s.get("ipa")), "")}
            for e in readings if senses_of(e)], examples=examples))
    return out


# -- writing the cards -----------------------------------------------------------------

_PAIR = {"type": "object", "additionalProperties": False, "required": ["hu", "en", "source"],
         "properties": {"hu": {"type": "string"}, "en": {"type": "string"},
                        "source": {"type": "string"}}}
CARD = {
    "type": "object", "additionalProperties": False,
    "required": ["word", "en", "meanings", "pos", "forms", "note", "examples"],
    "properties": {
        "word": {"type": "string"}, "en": {"type": "string"},
        "meanings": {"type": "array", "items": {"type": "string"}},
        "pos": {"type": "string"}, "forms": {"type": "string"}, "note": {"type": "string"},
        "examples": {"type": "array", "items": _PAIR},
    },
}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cards"],
          "properties": {"cards": {"type": "array", "items": CARD}}}

SYSTEM = """You write the cards of a Hungarian vocabulary deck for English-speaking \
beginners. For each word you get its rank (1 = the most common word in Hungarian), what \
Wiktionary says about it (each reading: part of speech, senses, forms), and Tatoeba \
sentence pairs that use it (each with an id). Write one card per word:

- en: the meaning to show on the card, short (1-4 words), the sense a learner meets \
first. If the word is mostly a grammatical word, say what it does ("the (before a \
vowel)", "that (conjunction)").
- meanings: every English answer that should count as right (2-6, including en). \
Include other everyday senses; leave out rare, archaic or very technical ones.
- pos: noun, verb, adjective, adverb, pronoun, conjunction, postposition, numeral, \
article, interjection or particle.
- forms: the forms a learner needs to use the word, written with commas:
  noun: plural, accusative (házak, házat); adjective: plural, comparative (jók, jobb);
  verb: past 3rd person singular, infinitive (ment, menni), and if it is an -ik verb \
say so last ("lakott, lakni, -ik verb"); other words: "" unless they inflect \
irregularly. Only forms you are sure of.
- note: at most 35 words of English, only when it helps: when to use it, formal or \
informal, a word it is easily confused with, a fixed phrase it is mostly met in, and \
for a word built from parts a learner can see, what they are (bevásárlóközpont: \
bevásárló (shopping) + központ (centre); megért: meg- (done fully) + ért (to \
understand)), or the literal sense of an idiom. Every other Hungarian word the note \
names gets its meaning in brackets ("Opposite of már (already)."): a beginner may not \
know it. Only breakdowns you are sure of. Otherwise "".
- examples: exactly 2, short and natural, each with its English. Prefer the given \
Tatoeba pairs (source "tatoeba:<id>", the id as given), choosing ones that show the \
main sense and avoid odd content. Where fewer than 2 fit, write your own (source \
"own"), using ONLY the word itself (in any form) and words more common than it (lower \
rank); for a very common word, keep to the simplest words of all.
- Tatoeba's sentences often use the English names Tom and Mary (Tomi, Mari...). When \
you use one, change those names to common Hungarian names (Tamás, Péter, Anna, Kati, \
Zsófi...), with correct Hungarian endings (Tamást, not Tamásot; Annának), in both the \
Hungarian and the English, and mark its source "tatoeba:<id> (names changed)".

- Some words come with no Wiktionary reading (it lacks many verbs with a prefix: \
rábeszél, utánajár) and some are a phrase or a pattern ("részt vesz", "olyan…, mint"). \
Write their cards from what you know for certain, keeping the word exactly as given; \
for a pattern, en says what it does ("as … as"), and its examples show it whole.

Hungarian must be correct and natural. When unsure of a form or sense, leave it out."""


def _prompt(batch: list[dict]) -> str:
    items = []
    for g in batch:
        items.append({"word": g["word"], "rank": g["rank"],
                      "readings": g["readings"],
                      "tatoeba": [{"id": "+".join(e["ids"]), "hu": e["hu"], "en": e["en"]}
                                  for e in g["examples"]]})
    return "Write the cards for these words:\n" + json.dumps(items, ensure_ascii=False)


_FIRST_STEP_WORDS: set[str] = set()


def _form_ok(h, word: str, form: str) -> bool:
    """A form is real Hungarian (the spell checker knows it) and the word's: read as
    the word, or sharing its start. The dictionary reads some words in roundabout ways
    (hosszúak through hossz, azt as a word of its own), so a reading alone is too strict;
    what must be caught is a form that doesn't exist (bátyok for bátyák)."""
    if not (h.spell(form) or h.spell(form.lower())):
        return False
    if word in {w for w, _ in frequency.readings(h, form)}:
        return True
    shared = 0
    for a, b in zip(word, form.lower(), strict=False):     # the shorter one ends it
        if a != b:
            break
        shared += 1
    return shared >= max(2, len(word) - 2)


def _free(h, token: str) -> bool:
    """A word any example may use: a name, or a first step (numbers, greetings...)."""
    if not _FIRST_STEP_WORDS:
        for step in frequency.first_steps():
            for t in morph.words(step["hu"]):
                _FIRST_STEP_WORDS.update({t.lower()} | {w for w, _ in frequency.readings(h, t)})
    words = frequency.readings(h, token)
    return (token.lower() in _FIRST_STEP_WORDS
            or any(w in _FIRST_STEP_WORDS for w, _ in words)
            or any(pos == "noun_prs" for _, pos in words))


def check_card(h, card: dict, rank: int) -> list[str]:
    """What the dictionary couldn't confirm on a card: a form that isn't real Hungarian
    or isn't the word's, a misspelt example, an example of the AI's own with a word that
    comes later in the deck (names and first steps always pass)."""
    problems = []
    word = card["word"]
    for form in [f.strip() for f in card["forms"].split(",") if f.strip()]:
        if form.startswith("-") or " " in form:
            continue                              # "-ik verb"
        if not _form_ok(h, word, form):
            problems.append(f"the dictionary can't confirm the form {form!r} of {word}")
    for ex in card["examples"]:
        bad = morph.misspelled(h, ex["hu"])
        if bad:
            problems.append(f"example misspelt: {bad}")
        if ex["source"] == "own":
            for token in morph.words(ex["hu"]):
                if word in {w for w, _ in frequency.readings(h, token)} or _free(h, token):
                    continue
                r = frequency.word_rank(h, token)
                if r is None or r > max(rank * SLACK + 50, CORE):
                    problems.append(f"example word {token!r} comes later ({r})")
    return problems


def _write_batch(model: str, batch: list[dict], feedback: dict[str, str] | None = None):
    prompt = _prompt(batch)
    if feedback:
        prompt += ("\n\nThese cards were written before, and these problems were found; "
                   "write them again, fixing what really is wrong. A check or a reviewer "
                   "can be mistaken: keep anything you are sure is right.\n"
                   + json.dumps(feedback, ensure_ascii=False))
    return complete_json(model, SYSTEM, prompt, SCHEMA, timeout=300, max_tokens=16000)


def _cards(path: Path) -> dict[str, dict]:
    return {c["word"]: c for c in map(json.loads, path.open())} if path.exists() else {}


def _save(path: Path, cards: dict[str, dict], order: list[str]) -> None:
    rows = [cards[w] for w in order if w in cards]
    path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in rows), "utf-8")


def write(gathered: list[dict], model: str, sample: int, limit: int,
          batch_size: int = 20, workers: int = 1) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor
    h_local = threading.local()
    out_path = OUT / "written.jsonl"
    cards = _cards(out_path)
    order = [g["word"] for g in gathered]
    todo = [g for g in (gathered[:limit] if limit else gathered) if g["word"] not in cards]
    if sample:
        step = max(1, len(gathered) // sample)
        todo = [g for g in gathered[::step] if g["word"] not in cards][:sample]
    lock = threading.Lock()
    totals = {"in": 0, "out": 0, "done": 0}

    def one(batch: list[dict]) -> None:
        if not hasattr(h_local, "h"):
            h_local.h = morph.checker()           # Hunspell is per thread
        reply = _write_batch(model, batch)
        by_word = {c["word"]: c for c in reply.data["cards"]}
        with lock:
            for g in batch:
                card = by_word.get(g["word"])
                if card is not None:
                    card.update(rank=g["rank"], model=reply.model,
                                problems=check_card(h_local.h, card, g["rank"]))
                    cards[g["word"]] = card
            totals["in"] += reply.usage.get("input") or 0
            totals["out"] += reply.usage.get("output") or 0
            totals["done"] += len(batch)
            _save(out_path, cards, order)
            print(f"  {totals['done']}/{len(todo)} written; tokens so far {totals['in']} in, "
                  f"{totals['out']} out", flush=True)

    batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
    with ThreadPoolExecutor(workers) as pool:
        for future in [pool.submit(one, b) for b in batches]:
            try:
                future.result()
            except Exception as exc:              # one batch failing: the rest go on
                print(f"  a batch failed ({exc}); run write again to retry it", flush=True)


def fix(gathered: list[dict], model: str, feedback: dict[str, str], rounds: int = 2) -> None:
    """Write again the cards with problems: the dictionary's (always), and a reviewer's
    (`feedback`, word -> what's wrong). A card still wrong after `rounds` keeps only
    what passes: an example of its own that uses later words is dropped."""
    h = morph.checker()
    out_path = OUT / "written.jsonl"
    cards = _cards(out_path)
    by_word = {g["word"]: g for g in gathered}
    order = [g["word"] for g in gathered]
    for c in cards.values():                       # with today's checks
        c["problems"] = check_card(h, c, c["rank"])
    for n in range(rounds):
        # A card reviewed before keeps what later stages made of it (distinguish).
        wrong = {w: "; ".join(c["problems"]) for w, c in cards.items()
                 if c["problems"] and not c.get("reviewed")}
        if n == 0:
            for w, why in feedback.items():
                if w in cards:
                    wrong[w] = (wrong.get(w, "") + "; " if w in wrong else "") + why
        if not wrong:
            break
        words = [w for w in order if w in wrong]
        for i in range(0, len(words), 20):
            batch = [by_word[w] for w in words[i:i + 20]]
            notes = {w: {"was": {k: cards[w][k] for k in ("en", "meanings", "forms", "note",
                                                         "examples")},
                         "problems": wrong[w]} for w in words[i:i + 20]}
            reply = _write_batch(model, batch, notes)
            for c in reply.data["cards"]:
                if c["word"] in cards:
                    c.update(rank=cards[c["word"]]["rank"], model=reply.model,
                             problems=check_card(h, c, cards[c["word"]]["rank"]))
                    cards[c["word"]] = c
        _save(out_path, cards, order)
        print(f"  round {n + 1}: {len(words)} rewritten, "
              f"{sum(1 for c in cards.values() if c['problems'])} still with problems")
    for c in cards.values():                     # last resort: drop what doesn't pass
        if c["problems"] and not c.get("reviewed"):
            c["examples"] = [e for e in c["examples"] if e["source"] != "own"
                             or not check_card(h, dict(c, examples=[e], forms=""), c["rank"])]
            c["problems"] = check_card(h, c, c["rank"])
    _save(out_path, cards, order)


REVIEW = """You are a native Hungarian teacher checking cards of a vocabulary deck for \
English-speaking beginners. Each card: the Hungarian word, the meaning shown (en), the \
answers accepted (meanings), part of speech, key forms, a note and two examples. Flag \
only real problems: wrong or unnatural Hungarian, a wrong form, a wrong or misleading \
meaning or note, an example that doesn't match its English, a note naming another \
Hungarian word without its meaning. Don't flag style or choices that are fine. For each \
problem give the word and what is wrong and how to fix it."""
_ISSUES = {"type": "object", "additionalProperties": False, "required": ["issues"],
           "properties": {"issues": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["word", "problem"],
               "properties": {"word": {"type": "string"}, "problem": {"type": "string"}}}}}}


def review(model: str, workers: int = 4) -> dict[str, str]:
    """A second model, from another provider, reads every card: word -> its problems."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    cards = [c for c in _cards(OUT / "written.jsonl").values() if not c.get("reviewed")]
    found: dict[str, str] = {}
    lock = threading.Lock()
    log = (OUT / "review.jsonl").open("w", encoding="utf-8")
    done = [0]

    def one(batch: list[dict]) -> None:
        payload = [{k: c[k] for k in ("word", "en", "meanings", "pos", "forms", "note",
                                      "examples")} for c in batch]
        reply = complete_json(model, REVIEW, json.dumps(payload, ensure_ascii=False),
                              _ISSUES, timeout=300, max_tokens=8000)
        with lock:
            for issue in reply.data["issues"]:
                found[issue["word"]] = (found.get(issue["word"], "") + " "
                                        + issue["problem"]).strip()
                log.write(json.dumps(issue, ensure_ascii=False) + "\n")
            done[0] += len(batch)
            print(f"  reviewed {done[0]}/{len(cards)}: {len(found)} flagged", flush=True)

    batches = [cards[i:i + 25] for i in range(0, len(cards), 25)]
    with ThreadPoolExecutor(workers) as pool:
        for future in [pool.submit(one, b) for b in batches]:
            try:
                future.result()
            except Exception as exc:
                print(f"  a review batch failed ({exc})", flush=True)
    log.close()
    return found


def mark_reviewed() -> None:
    """Every card written so far has had its review: the next review reads only new ones."""
    path = OUT / "written.jsonl"
    cards = _cards(path)
    for c in cards.values():
        c["reviewed"] = True
    _save(path, cards, list(cards))


# -- words that show the same English ---------------------------------------------------

DISTINGUISH = """You improve the cards of a Hungarian vocabulary deck for \
English-speaking beginners. In each group below, the cards show the learner the same \
English. On an English-to-Hungarian card the learner sees only that English and types \
the Hungarian, so as things stand they can't tell which word is wanted, and nothing says \
when to use one rather than another.

For each word marked "change", write:
- en: the English shown on its card, now telling it apart from every other word in its \
group. Where a different plain English word fits naturally (beautiful / gorgeous, to \
walk / to stroll), use it and add nothing. Otherwise keep the plain meaning and add a \
short bracket, 1-5 words, with what sets this word apart: how formal it is or who it is \
said to (informal; polite; to several people), grammar that English blurs (to begin \
(something) / to begin (of itself)), a finished action (to explain / to explain (fully)), \
style (spoken, written, slang), or its form (bus / bus (the full word)). It is the \
prompt of a flashcard: keep it short, and never give away the Hungarian.
- note: at most 35 words of plain English on when this word is used rather than the \
others in its group, naming them in Hungarian ("Before a noun: két (két ház, two \
houses). On its own: kettő."). Keep whatever is true and useful in the old note.

A note is read by a beginner who may know none of the other words yet: every Hungarian \
word or phrase it names other than the card's own gets its meaning in brackets the \
first time ("Talán (maybe) is the everyday word"), and where a word is built from parts \
a learner can see, say what they add ("megért: ért (to understand) with meg-, done \
fully"). A note that says only "the fuller form is X" or "more formal: X" without what \
X means is no help.

Words marked "fixed" are done already: don't return them, but make yours differ from \
theirs. Every en in a group must differ from the others, its bracket counted. Say only \
what is true of Hungarian as it is spoken today: where two words really are \
interchangeable, say so in the note rather than invent a difference, and let the \
bracket say which form it is."""
_DISTINCT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cards"],
                    "properties": {"cards": {"type": "array", "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["id", "en", "note"],
                        "properties": {"id": {"type": "string"}, "en": {"type": "string"},
                                       "note": {"type": "string"}}}}}}
DISTINGUISH_REVIEW = """You are a native Hungarian teacher checking flashcards for \
English-speaking beginners. Each group holds Hungarian words whose cards used to show \
the same English. Each now has an English prompt (en) meant to tell it apart from the \
others, so that a learner who sees only the en knows which word to type, and a note on \
when it is used. Words marked "fixed" were written by hand and are not under review. \
Flag only real problems in the others: a claim about Hungarian usage, register or \
grammar that is wrong or misleading; an en from which a learner still couldn't tell \
which word is wanted; an en that gives away the Hungarian; a note naming a Hungarian \
word or phrase without its meaning (a beginner may not know it); unnatural English. \
Don't flag \
style or choices that are fine. For each problem give the word's id, what is wrong and \
how to fix it."""
_ID_ISSUES = {"type": "object", "additionalProperties": False, "required": ["issues"],
              "properties": {"issues": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False,
                  "required": ["id", "problem"],
                  "properties": {"id": {"type": "string"}, "problem": {"type": "string"}}}}}}
DISTINCT_LOG = OUT / "distinguish.jsonl"
_BRACKET = re.compile(r"\s*\([^)]*\)")


def prompt_key(en: str) -> tuple[str, ...]:
    """What an English -> Hungarian card shows, compared loosely: case and the final
    punctuation don't make two prompts differ (a leading "to" does: "to help" is a verb,
    "Help!" isn't)."""
    parts = [p for p in re.split(r"\s*[/;]\s*", en) if p.strip()]
    return tuple(sorted({textnorm.normalize_answer(p).rstrip(".!?…") for p in parts}))


def plain(en: str) -> list[str]:
    """The meanings in an en, without its brackets: "Hi! / Bye! (informal)" -> Hi!, Bye!"""
    return [m.strip() for m in _BRACKET.sub("", en).split("/") if m.strip()]


AGAINST_SHIPPED = False       # distinguish --against-shipped: every shipped card is fixed


def _entries(cards: dict[str, dict]) -> list[dict]:
    """The first steps (fixed: written by hand) and the written cards, as one list; with
    AGAINST_SHIPPED, every card of the shipped deck too, as fixed (cards added later are
    told apart from them, and they stay as they are)."""
    shipped = []
    if AGAINST_SHIPPED:
        shipped = [{"id": f"shipped:{r['id']}", "hu": r["hu"], "en": r["en"],
                    "note": r["note"], "pos": r["pos"], "meanings": r["meanings"],
                    "fixed": True}
                   for r in map(json.loads, DECK.read_text("utf-8").splitlines()[1:])
                   if r["hu"] not in cards and not r["id"].startswith("step-")]
    out = shipped + [{"id": f"step:{x['hu']}", "hu": x["hu"], "en": x["en"], "note": x["note"],
                      "pos": "", "meanings": plain(x["en"]), "fixed": True}
                     for x in frequency.first_steps()]
    out += [{"id": w, "hu": w, "en": c["en"], "note": c["note"], "pos": c["pos"],
             "meanings": c["meanings"], "example": next(
                 (f"{e['hu']} = {e['en']}" for e in c["examples"]), ""), "fixed": False}
            for w, c in cards.items()]
    return out


def same_english(entries: list[dict]) -> list[list[dict]]:
    """Groups of two or more cards whose prompts match, at least one not fixed."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for e in entries:
        groups[prompt_key(e["en"])].append(e)
    return [g for g in groups.values() if len(g) > 1 and not all(e["fixed"] for e in g)]


def _group_payload(group: list[dict]) -> list[dict]:
    return [{"id": e["id"], "status": "fixed" if e["fixed"] else "change", "hu": e["hu"],
             "pos": e["pos"], "en": e["en"], "accepted": e["meanings"], "note": e["note"],
             **({"example": e["example"]} if e.get("example") else {})} for e in group]


def distinguish(model: str, reviewer: str, rounds: int = 2, per_call: int = 8,
                workers: int = 4) -> None:
    """Give each card that shows the same English as another an English that tells it
    apart, and a note on when it is used (DISTINGUISH); then check, review, rewrite."""
    import shutil
    import threading
    from concurrent.futures import ThreadPoolExecutor

    out_path = OUT / "written.jsonl"
    backup = OUT / "written.before-distinguish.jsonl"
    if not backup.exists():
        shutil.copyfile(out_path, backup)
    cards = _cards(out_path)
    order = list(cards)
    groups = same_english(_entries(cards))
    print(f"{len(groups)} groups, {sum(len(g) for g in groups)} cards show the same English "
          "as another", flush=True)
    log = DISTINCT_LOG.open("a", encoding="utf-8")
    lock = threading.Lock()

    def write_groups(todo: list[list[dict]], feedback: dict[str, str]) -> None:
        def one(batch: list[list[dict]]) -> None:
            prompt = "Tell these words apart:\n" + json.dumps(
                [{"group": n + 1, "words": _group_payload(g)} for n, g in enumerate(batch)],
                ensure_ascii=False)
            notes = {e["id"]: feedback[e["id"]] for g in batch for e in g if e["id"] in feedback}
            if notes:
                prompt += ("\n\nThese were written before, and these problems were found; "
                           "write them again, fixing what really is wrong. A check or a "
                           "reviewer can be mistaken: keep anything you are sure is right.\n"
                           + json.dumps(notes, ensure_ascii=False))
            reply = complete_json(model, DISTINGUISH, prompt, _DISTINCT_SCHEMA, timeout=300,
                                  max_tokens=8000)
            wanted = {e["id"] for g in batch for e in g if not e["fixed"]}
            with lock:
                for item in reply.data["cards"]:
                    if item["id"] not in wanted:
                        continue
                    c = cards[item["id"]]
                    log.write(json.dumps({"id": item["id"], "was": {"en": c["en"],
                                          "note": c["note"]}, "en": item["en"],
                                          "note": item["note"], "model": reply.model},
                                         ensure_ascii=False) + "\n")
                    c["en"], c["note"] = item["en"].strip(), item["note"].strip()
                    for m in plain(c["en"]):      # its plain meaning is still an answer
                        if prompt_key(m) not in {prompt_key(x) for x in c["meanings"]}:
                            c["meanings"].insert(0, m)
                _save(out_path, cards, order)

        batches = [todo[i:i + per_call] for i in range(0, len(todo), per_call)]
        with ThreadPoolExecutor(workers) as pool:
            for future in [pool.submit(one, b) for b in batches]:
                try:
                    future.result()
                except buildtools.CallLimit:
                    raise
                except Exception as exc:
                    print(f"  a batch failed ({exc}); run distinguish again for it", flush=True)

    def problems(ids: set[str]) -> dict[str, str]:
        """By card: what the checks find (still the same English as another card, too
        long), and what the reviewer finds."""
        found: dict[str, str] = {}
        entries = _entries(cards)
        for g in same_english(entries):
            for e in g:
                if e["id"] in ids and not e["fixed"]:
                    others = ", ".join(x["hu"] for x in g if x is not e)
                    found[e["id"]] = f"its en still matches {others}'s"
        for w in ids:
            if len(cards[w]["en"]) > 70:
                found[w] = (found.get(w, "") + "; " if w in found else "") + "en too long"
        by_id = {e["id"]: e for e in entries}
        todo = [g for g in groups if any(e["id"] in ids for e in g)]
        payload = [[{**by_id[e["id"]], "fixed": e["fixed"]} for e in g] for g in todo]

        def one(batch: list[list[dict]]) -> None:
            reply = complete_json(reviewer, DISTINGUISH_REVIEW, json.dumps(
                [{"group": n + 1, "words": _group_payload(g)} for n, g in enumerate(batch)],
                ensure_ascii=False), _ID_ISSUES, timeout=300, max_tokens=8000)
            with lock:
                for issue in reply.data["issues"]:
                    if issue["id"] in ids:
                        found[issue["id"]] = (found.get(issue["id"], "") + " "
                                              + issue["problem"]).strip()

        batches = [payload[i:i + 15] for i in range(0, len(payload), 15)]
        with ThreadPoolExecutor(workers) as pool:
            for future in [pool.submit(one, b) for b in batches]:
                try:
                    future.result()
                except buildtools.CallLimit:
                    raise
                except Exception as exc:
                    print(f"  a review batch failed ({exc})", flush=True)
        return found

    todo, feedback = groups, {}
    try:
        for n in range(rounds + 1):
            write_groups(todo, feedback)
            changed = {e["id"] for g in todo for e in g if not e["fixed"]}
            feedback = problems(changed)
            print(f"  round {n + 1}: {len(changed)} cards written; {len(feedback)} with "
                  "problems", flush=True)
            if not feedback or n == rounds:
                break
            todo = [g for g in groups if any(e["id"] in feedback for e in g)]
            # The group as it is now: a rewrite sees its neighbours' new English.
            now = {e["id"]: e for e in _entries(cards)}
            todo = [[{**now[e["id"]], "fixed": e["fixed"]} for e in g] for g in todo]
    finally:
        log.close()
    for w, why in sorted(feedback.items()):
        print(f"  still: {w}: {why}")


# -- notes that explain: literal meanings, parts, every Hungarian word glossed ----------

NOTES_DIR = OUT / "literal"
NOTES_REVIEW = """You are a native Hungarian teacher checking notes on flashcards for \
English-speaking beginners. Each item has the word, its English, the old note and a new \
note that adds the word's parts or literal meaning (hétfő: hét (week) + fő (head)), the \
meaning of Hungarian words the note names, or both. Flag only real problems in the new \
note: a wrong or invented breakdown or etymology, a wrong meaning, a wrong claim about \
usage or grammar, something true in the old note that was lost, a Hungarian word still \
without its meaning. Don't flag style or choices that are fine. For each problem give \
the word, what is wrong and how to fix it."""
NOTES_FIX = """You fix notes on the flashcards of a Hungarian vocabulary deck for \
English-speaking beginners. Each item has the word, its English, the old note, a new \
note and a reviewer's problem with the new note. Write the note again (at most 45 words, \
plain English): keep what is right in the new note, fix what the reviewer found if it \
is really wrong (a reviewer can be mistaken), and drop any breakdown or etymology you \
are not sure of. Every Hungarian word the note names other than the card's own gets its \
meaning in brackets."""
_NOTES_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["notes"],
                 "properties": {"notes": {"type": "array", "items": {
                     "type": "object", "additionalProperties": False,
                     "required": ["word", "note"],
                     "properties": {"word": {"type": "string"},
                                    "note": {"type": "string"}}}}}}


def notes_stage(model: str, reviewer: str, workers: int = 4) -> None:
    """The notes written for the cards (literal/out-*.jsonl in the cache: by AI agents,
    a card each where its parts, its literal meaning or a gloss help), read by a second
    model; what it flags is written again and read again, and a note still flagged
    keeps its old wording. Applied to the written cards; a log of every decision in
    literal/applied.jsonl."""
    import threading

    path = OUT / "written.jsonl"
    cards = _cards(path)
    new: dict[str, str] = {}
    for f in sorted(NOTES_DIR.glob("out-*.jsonl")):
        for row in map(json.loads, f.read_text("utf-8").splitlines()):
            if row["word"] in cards and row["note"].strip() != cards[row["word"]]["note"]:
                new[row["word"]] = row["note"].strip()
    print(f"{len(new)} notes to check", flush=True)
    lock = threading.Lock()

    def flagged(notes: dict[str, str]) -> dict[str, str]:
        found: dict[str, str] = {}
        items = [{"word": w, "en": cards[w]["en"], "old_note": cards[w]["note"],
                  "new_note": n} for w, n in notes.items()]

        def one(batch: list[dict]) -> None:
            reply = complete_json(reviewer, NOTES_REVIEW, json.dumps(batch, ensure_ascii=False),
                                  _ISSUES, timeout=300, max_tokens=8000)
            with lock:
                for issue in reply.data["issues"]:
                    if issue["word"] in notes:
                        found[issue["word"]] = (found.get(issue["word"], "") + " "
                                                + issue["problem"]).strip()

        _pool(one, [items[i:i + 40] for i in range(0, len(items), 40)], workers)
        return found

    def rewrite(problems: dict[str, str], notes: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        items = [{"word": w, "en": cards[w]["en"], "old_note": cards[w]["note"],
                  "new_note": notes[w], "problem": why} for w, why in problems.items()]

        def one(batch: list[dict]) -> None:
            reply = complete_json(model, NOTES_FIX, json.dumps(batch, ensure_ascii=False),
                                  _NOTES_SCHEMA, timeout=300, max_tokens=8000)
            with lock:
                out.update({n["word"]: n["note"].strip() for n in reply.data["notes"]
                            if n["word"] in problems})

        _pool(one, [items[i:i + 20] for i in range(0, len(items), 20)], workers)
        return out

    problems = flagged(new)
    print(f"  {len(problems)} flagged; writing them again", flush=True)
    again = rewrite(problems, new)
    still = flagged(again)
    print(f"  {len(still)} still flagged: those keep their old note", flush=True)
    log = (NOTES_DIR / "applied.jsonl").open("w", encoding="utf-8")
    applied = 0
    for w, note in new.items():
        final = again.get(w, note) if w not in still else None
        log.write(json.dumps({"word": w, "old": cards[w]["note"], "proposed": note,
                              "problem": problems.get(w, ""), "rewritten": again.get(w),
                              "still": still.get(w, ""), "applied": final},
                             ensure_ascii=False) + "\n")
        if final:
            cards[w]["note"] = final
            applied += 1
    log.close()
    _save(path, cards, list(cards))
    print(f"{applied} notes applied")


def _pool(one, batches: list, workers: int) -> None:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(workers) as pool:
        for future in [pool.submit(one, b) for b in batches]:
            try:
                future.result()
            except buildtools.CallLimit:
                raise
            except Exception as exc:
                print(f"  a batch failed ({exc})", flush=True)


# -- the first steps' examples ---------------------------------------------------------

STEP_SYSTEM = """You write example sentences for the very first cards of a Hungarian \
deck for English-speaking beginners: greetings, polite words, yes and no, "I don't \
understand", introductions, question words, numbers and survival phrases, learnt before \
anything else. For each item you get its id, its Hungarian, its English, a note, and \
Tatoeba sentence pairs that use it (each with an id). Give each item exactly 2 examples, \
each with its English:

- Show the item in use as a beginner meets it, with a little context: a greeting with a \
name (Szia, Anna!), a phrase in a two-line exchange written as one line (Hogy vagy? Jól \
vagyok, köszönöm.), a number with an everyday noun (Öt kávét kérek.). At most 7 words. \
Never just the item on its own.
- Prefer the given Tatoeba pairs (source "tatoeba:<id>", the id as given) where one is \
simple and natural; otherwise write your own (source "own").
- Use ONLY the item itself, the other first items (all listed below), names, and the \
very simplest everyday words (van, ez, az, itt, ott, ma, kávé, víz, tea, sör, ház, \
nagyon, is, de, és). No other words.
- Tatoeba's sentences often use the English names Tom and Mary: change them to common \
Hungarian names (Tamás, Péter, Anna, Kati...), with correct endings, in both languages, \
and mark the source "tatoeba:<id> (names changed)".

Hungarian must be correct and natural, and the English must match it."""
_STEP_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
                "properties": {"items": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["id", "examples"],
                    "properties": {"id": {"type": "string"},
                                   "examples": {"type": "array", "items": _PAIR}}}}}}
STEPS_GATHERED = OUT / "steps-gathered.jsonl"
STEPS_WRITTEN = OUT / "steps.jsonl"
STEP_CORE = 150          # the first steps' own examples: only the commonest words besides


def _step_ok(h, token: str, item: set[str]) -> bool:
    words = {w for w, _ in frequency.readings(h, token)}
    if token.lower() in item or words & item or _free(h, token):
        return True
    r = frequency.word_rank(h, token)
    return r is not None and r <= STEP_CORE


def gather_steps() -> list[dict]:
    """Each first step with Tatoeba pairs that use it word for word and otherwise only
    first steps, names and the commonest words, shortest first."""
    h = morph.checker()
    pairs = [(p, [t.lower() for t in morph.words(p["hu"])]) for p in tatoeba_pairs()]
    out = []
    for n, step in enumerate(frequency.first_steps()):
        want = [t.lower() for t in morph.words(step["hu"])]
        item = set(want)
        found = []
        for pair, tokens in pairs:
            if not want or len(tokens) > 7 or len(tokens) <= len(want):
                continue
            if not any(tokens[i:i + len(want)] == want for i in range(len(tokens))):
                continue
            if all(_step_ok(h, t, item) for t in morph.words(pair["hu"])):
                found.append(pair)
        found.sort(key=lambda p: (len(p["hu"]), p["hu"]))
        seen, examples = set(), []
        for pair in found:
            if pair["hu"] not in seen:
                seen.add(pair["hu"])
                examples.append(pair)
            if len(examples) >= 5:
                break
        out.append(dict(step, id=f"step-{n + 1:03d}", examples=examples))
    STEPS_GATHERED.write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in out),
                              "utf-8")
    print(f"gathered {len(out)} first steps: "
          f"{sum(1 for g in out if g['examples'])} with Tatoeba examples")
    return out


def check_step(h, step: dict, examples: list[dict]) -> list[str]:
    item = {t.lower() for t in morph.words(step["hu"])}
    item |= {w for t in item for w, _ in frequency.readings(h, t)}
    problems = []
    if len(examples) != 2:
        problems.append(f"{len(examples)} examples, not 2")
    for ex in examples:
        bad = morph.misspelled(h, ex["hu"])
        if bad:
            problems.append(f"example misspelt: {bad}")
        tokens = [t.lower() for t in morph.words(ex["hu"])]
        if tokens == [t.lower() for t in morph.words(step["hu"])]:
            problems.append(f"{ex['hu']!r} is only the item itself")
        if ex["source"] == "own":
            for token in morph.words(ex["hu"]):
                if not _step_ok(h, token, item):
                    problems.append(f"example word {token!r} is not a first step or one "
                                    f"of the simplest words")
    return problems


def _steps_prompt(batch: list[dict], everything: list[dict],
                  feedback: dict[str, dict] | None) -> str:
    items = [{"id": g["id"], "hu": g["hu"], "en": g["en"], "note": g["note"],
              "tatoeba": [{"id": "+".join(e["ids"]), "hu": e["hu"], "en": e["en"]}
                          for e in g["examples"]]} for g in batch]
    prompt = ("All the first items: " + "; ".join(g["hu"] for g in everything)
              + "\n\nWrite the examples for these items:\n"
              + json.dumps(items, ensure_ascii=False))
    if feedback:
        prompt += ("\n\nThese examples were written before, and these problems were found; "
                   "write them again, fixing what really is wrong. A check or a reviewer "
                   "can be mistaken: keep anything you are sure is right.\n"
                   + json.dumps(feedback, ensure_ascii=False))
    return prompt


STEP_REVIEW = """You are a native Hungarian teacher checking the example sentences on the \
very first cards of a deck for English-speaking beginners (greetings, polite words, \
numbers, question words, survival phrases). Each item: the Hungarian, its English and two \
examples. Flag only real problems: wrong or unnatural Hungarian, an English that doesn't \
match, an example that uses the item in a wrong or misleading way, or one far too hard \
for a first lesson. Don't flag style or choices that are fine. For each problem give the \
item's id as "word" and what is wrong and how to fix it."""


def steps(model: str, reviewer: str, rounds: int = 2) -> None:
    """Two examples for each first step: written, checked by the dictionary, read by a
    second model, written again where either found a problem."""
    h = morph.checker()
    gathered = ([json.loads(line) for line in STEPS_GATHERED.open()]
                if STEPS_GATHERED.exists() else gather_steps())
    by_id = {g["id"]: g for g in gathered}
    written = ({c["id"]: c for c in map(json.loads, STEPS_WRITTEN.open())}
               if STEPS_WRITTEN.exists() else {})
    tokens = {"in": 0, "out": 0}

    def save() -> None:
        STEPS_WRITTEN.write_text("".join(json.dumps(written[g["id"]], ensure_ascii=False)
                                         + "\n" for g in gathered if g["id"] in written),
                                 "utf-8")

    def run(ids: list[str], feedback: dict[str, str] | None) -> None:
        for i in range(0, len(ids), 24):
            batch = [by_id[x] for x in ids[i:i + 24]]
            notes = ({x: {"was": written[x]["examples"], "problems": feedback[x]}
                      for x in ids[i:i + 24] if x in written} if feedback else None)
            reply = complete_json(model, STEP_SYSTEM, _steps_prompt(batch, gathered, notes),
                                  _STEP_SCHEMA, timeout=300, max_tokens=12000)
            tokens["in"] += reply.usage.get("input") or 0
            tokens["out"] += reply.usage.get("output") or 0
            for item in reply.data["items"]:
                if item["id"] in by_id:
                    written[item["id"]] = {
                        "id": item["id"], "hu": by_id[item["id"]]["hu"],
                        "examples": item["examples"], "model": reply.model,
                        "problems": check_step(h, by_id[item["id"]], item["examples"])}
            save()
            print(f"  {min(i + 24, len(ids))}/{len(ids)} written; tokens {tokens['in']} in, "
                  f"{tokens['out']} out", flush=True)

    run([g["id"] for g in gathered if g["id"] not in written], None)

    def mend(extra: dict[str, str]) -> None:
        for n in range(rounds):
            wrong = {x: "; ".join(c["problems"]) for x, c in written.items() if c["problems"]}
            if n == 0:
                for x, why in extra.items():
                    wrong[x] = (wrong[x] + "; " if x in wrong else "") + why
            if not wrong:
                return
            run([g["id"] for g in gathered if g["id"] in wrong], wrong)
            print(f"  round {n + 1}: {len(wrong)} rewritten, "
                  f"{sum(1 for c in written.values() if c['problems'])} still with problems")

    mend({})
    payload = [{"word": x, "hu": by_id[x]["hu"], "en": by_id[x]["en"],
                "examples": [{"hu": e["hu"], "en": e["en"]} for e in c["examples"]]}
               for x, c in written.items()]
    reply = complete_json(reviewer, STEP_REVIEW, json.dumps(payload, ensure_ascii=False),
                          _ISSUES, timeout=300, max_tokens=8000)
    issues = {}
    for issue in reply.data["issues"]:
        if issue["word"] in written:
            issues[issue["word"]] = (issues.get(issue["word"], "") + " "
                                     + issue["problem"]).strip()
    (OUT / "steps-review.json").write_text(json.dumps(issues, ensure_ascii=False, indent=1),
                                           "utf-8")
    print(f"  the reviewer flagged {len(issues)}")
    mend(issues)
    for c in written.values():                   # last resort: drop what doesn't pass
        if c["problems"]:
            c["examples"] = [e for e in c["examples"] if e["source"] != "own"
                             or not check_step(h, by_id[c["id"]], [e, e])]
            c["problems"] = check_step(h, by_id[c["id"]], c["examples"])
    save()
    print(f"first steps: {len(written)} written, "
          f"{sum(1 for c in written.values() if c['problems'])} with problems left")


# -- recordings from Wikimedia Commons -----------------------------------------------------

AUDIO_DIR = ROOT / "src" / "dateacher" / "resources" / "deck_audio"
AUDIO_CREDITS = ROOT / "src" / "dateacher" / "resources" / "deck_audio_credits.txt"
AUDIO_MAP = OUT / "audio.json"
AUDIO_CACHE = CACHE / "commons"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "DAHungarianTutor-deck-builder/1.0 (open-source language-learning app; build tool)"


def _user_agent() -> str:
    """Wikimedia asks tools for a contact: set DATEACHER_BUILD_CONTACT (an email or a
    URL) for the run; it is never written anywhere."""
    import os
    contact = os.environ.get("DATEACHER_BUILD_CONTACT", "").strip()
    return (f"DAHungarianTutor-deck-builder/1.0 ({contact}; open-source language-learning app)"
            if contact else USER_AGENT)
FREE_LICENCE = re.compile(r"^(cc0|cc[ -]by(-sa)?[ -][\d.]+|public domain)", re.I)
MAX_AUDIO = 1_000_000


def _fetch(url: str, timeout: float = 30, tries: int = 6) -> bytes:
    """GET over https, politely: on 429 or 503 wait (Retry-After, or longer each time)
    and try again."""
    import time
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
    for attempt in range(tries):
        try:
            with buildtools.https_open(req, timeout=timeout) as resp:
                data = resp.read(MAX_AUDIO + 1)
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503) or attempt == tries - 1:
                raise
            wait = exc.headers.get("Retry-After", "")
            time.sleep(min(900, int(wait) if wait.isdigit() else 10 * 2 ** attempt))
    if len(data) > MAX_AUDIO:
        raise ValueError(f"larger than {MAX_AUDIO} bytes: {url}")
    return data


def _spoken(card: dict) -> str:
    """What a card's recording says: the word, or the phrase without its punctuation."""
    return re.sub(r"[.!?…,]+", "", card["hu"]).strip().casefold()


def audio() -> None:
    """A native speaker's recording for each card Wiktionary has one for: the file's
    author and licence from Commons (free licences only), its MP3 copy into
    resources/deck_audio, and a record in audio.json for export."""
    import time
    import urllib.parse
    cards = [json.loads(line) for line in DECK.read_text("utf-8").splitlines()[1:]]
    wanted = {_spoken(c) for c in cards}
    files: dict[str, tuple[str, str]] = {}          # spoken text -> (title, mp3 url)
    with gzip.open(KAIKKI, "rt", encoding="utf-8") as fh:
        for line in fh:
            e = json.loads(line)
            text = e.get("word", "").casefold()
            if text not in wanted or text in files:
                continue
            sounds = [s for s in e.get("sounds", []) if s.get("audio") and s.get("ogg_url")]
            sounds.sort(key=lambda s: not s["audio"].startswith("Hu-"))
            if sounds:
                files[text] = (sounds[0]["audio"], sounds[0]["ogg_url"])
    print(f"Wiktionary has recordings for {len(files)} of {len(wanted)} cards")
    titles = sorted({t for t, _ in files.values()})
    meta_file = OUT / "commons-meta.json"
    meta: dict[str, dict] = (json.loads(meta_file.read_text("utf-8"))
                             if meta_file.exists() else {})
    todo_titles = [t for t in titles if t not in meta]
    for i in range(0, len(todo_titles), 50):
        query = urllib.parse.urlencode({
            "action": "query", "format": "json", "prop": "imageinfo", "maxlag": "5",
            "iiprop": "extmetadata|sha1", "titles": "|".join(f"File:{t}" for t in
                                                             todo_titles[i:i + 50])})
        data = json.loads(_fetch(f"{COMMONS_API}?{query}"))
        normalized = {n["to"]: n["from"] for n in data["query"].get("normalized", [])}
        for page in data["query"]["pages"].values():
            info = (page.get("imageinfo") or [{}])[0]
            ext = info.get("extmetadata", {})
            title = normalized.get(page["title"], page["title"]).removeprefix("File:")
            meta[title] = {
                "artist": re.sub(r"<[^>]+>", "", ext.get("Artist", {}).get("value", "")).strip(),
                "licence": ext.get("LicenseShortName", {}).get("value", ""),
                "licence_url": ext.get("LicenseUrl", {}).get("value", ""),
                "page": f"https://commons.wikimedia.org/wiki/File:"
                        f"{urllib.parse.quote(title.replace(' ', '_'))}"}
        meta_file.write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
        print(f"  described {min(i + 50, len(todo_titles))}/{len(todo_titles)}", flush=True)
        time.sleep(1.5)
    free = {t for t, m in meta.items() if FREE_LICENCE.match(m["licence"])}
    print(f"Commons: {len(meta)} files described, {len(free)} under a free licence "
          f"({sorted({m['licence'] for t, m in meta.items() if t not in free})} left out)")
    AUDIO_CACHE.mkdir(parents=True, exist_ok=True)

    # The originals (Ogg): Wikimedia throttles fetching its MP3 copies. They are
    # turned into MP3 here, for speech, like every recording the app ships.
    def cached_file(title: str) -> Path:
        return AUDIO_CACHE / (hashlib.sha1(title.encode()).hexdigest() + ".ogg")

    def get(item: tuple[str, str]) -> tuple[str, str | None]:
        title, url = item
        cached = cached_file(title)
        if not cached.exists():
            try:
                data = _fetch(url)
            except (OSError, ValueError) as exc:
                return title, f"download failed: {exc}"
            if data[:4] != b"OggS":
                return title, "not an Ogg file"
            cached.write_bytes(data)
        return title, None

    todo = sorted({(t, u) for t, u in files.values() if t in free})
    failed = {}
    # One at a time, evenly spaced: Wikimedia's file servers turn away bursts.
    for done, item in enumerate(todo, 1):
        fresh = not cached_file(item[0]).exists()
        title, error = get(item)
        if error:
            failed[title] = error
        if fresh:
            time.sleep(2)
        if done % 100 == 0:
            print(f"  downloaded {done}/{len(todo)}", flush=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    out, used = {}, set()
    chosen = [(text, title) for text, (title, _url) in sorted(files.items())
              if title in free and title not in failed]

    def convert(title: str) -> None:
        import subprocess
        name = "wikt-" + hashlib.sha1(title.encode()).hexdigest()[:16] + ".mp3"
        target = AUDIO_DIR / name
        if target.exists():
            return
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i",
                        str(cached_file(title)), "-map_metadata", "-1", "-fflags",
                        "+bitexact", "-flags:a", "+bitexact", "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "40k", str(target)],
                       check=True, timeout=60)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(convert, sorted({t for _, t in chosen})))
    for text, title in chosen:
        name = "wikt-" + hashlib.sha1(title.encode()).hexdigest()[:16] + ".mp3"
        used.add(name)
        out[text] = {"file": name, "title": title, **meta[title]}
    for stale in AUDIO_DIR.glob("*.mp3"):
        if stale.name not in used:
            stale.unlink()
    AUDIO_MAP.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True),
                         "utf-8")
    size = sum(f.stat().st_size for f in AUDIO_DIR.glob("*.mp3"))
    print(f"{len(out)} cards get a recording ({len(used)} files, {size / 1e6:.1f} MB); "
          f"{len(failed)} failed: {dict(list(failed.items())[:5])}")


DECK = ROOT / "src" / "dateacher" / "resources" / "deck.jsonl"
CREDITS = ROOT / "src" / "dateacher" / "resources" / "deck_credits.txt"
DECK_CREDITS = ("Meanings from Wiktionary's contributors (via kaikki.org, CC BY-SA 4.0); example "
                "sentences from Tatoeba's contributors (tatoeba.org, CC BY 2.0 FR; see "
                "deck_credits.txt); recordings from Wikimedia Commons, each under its own "
                "licence and re-encoded for DAHungarianTutor (see deck_audio_credits.txt); "
                "pictures from Google's Noto Emoji (Apache License 2.0; see "
                "deck_pictures/credits.txt); cards written for DAHungarianTutor.")
CREDITS_HEADER = ("Tatoeba examples in the vocabulary deck. Sentence pairs from "
                  "https://tatoeba.org via https://www.manythings.org/anki/. "
                  "CC BY 2.0 FR (https://creativecommons.org/licenses/by/2.0/fr/). "
                  "Each entry lists the English and Hungarian sentence IDs, their authors "
                  "in that order, and the original Hungarian. A change to the source pair "
                  "is marked (names changed) or (changed).")
AUDIO_CREDITS_HEADER = ("Recordings in deck_audio/, from Wikimedia Commons (Wiktionary's "
                        "pronunciation files), each under its own licence: the file, the "
                        "original it was made from, its author, licence and page. Each was "
                        "re-encoded for DAHungarianTutor from that original (mono MP3, 24 kHz, "
                        "40 kbit/s, without the original's metadata).")
_TATOEBA_SOURCE = re.compile(r"tatoeba:(\d+\+\d+)(?: \((names changed|changed)\))?")


def _only_name_edits(original: str, edited: str) -> bool:
    """Reserve the specific credit label for simple substitutions of proper names."""
    before = re.findall(r"\w+|[^\w\s]", original)
    after = re.findall(r"\w+|[^\w\s]", edited)
    return len(before) == len(after) and all(
        a == b or (a.startswith(("Tom", "Mary", "John", "Tamás")) and b.istitle())
        for a, b in zip(before, after, strict=True))


def tatoeba_credit(example: dict, originals: dict[str, dict]) -> tuple[str, str]:
    """(its line in deck_credits.txt, "") for an example from Tatoeba, or ("", what is
    wrong) when it can't be credited: its ids are no pair in Tatoeba's file, or its
    Hungarian isn't the pair's and nothing says it was changed (which is what a wrong
    id looks like too). An English reworded is marked changed here, in the credit and
    in the example's source alike."""
    m = _TATOEBA_SOURCE.fullmatch(example["source"])
    if not m:
        return "", f"its source {example['source']!r} isn't tatoeba:<id>+<id> (mark)"
    ids, mark = m.groups()
    pair = originals.get(ids)
    if pair is None:
        return "", f"tatoeba:{ids} is no pair in Tatoeba's file, so no one to credit"
    if example["hu"] != pair["hu"] and not mark:
        return "", (f"{example['hu']!r} isn't Tatoeba's {pair['hu']!r} (#{ids}) and isn't "
                    "marked changed: mark it, or give the right pair")
    if ((mark == "names changed" and
         any(not _only_name_edits(pair[k], example[k]) for k in ("hu", "en")))
            or (not mark and example["en"] != pair["en"])):
        mark = "changed"
        example["source"] = f"tatoeba:{ids} (changed)"
    return (f"tatoeba.org #{ids.replace('+', ' & #')} ({' & '.join(pair['authors'])})"
            + (f" ({mark})" if mark else "") + f": {pair['hu']}"), ""


def audio_credit(rec: dict) -> str:
    """A recording's line in deck_audio_credits.txt (Commons' artist field can hold line
    breaks: one line each, all the same)."""
    artist = " ".join((rec["artist"] or "unknown").split())
    return (f"{rec['file']}: {rec['title']}, by {artist}, {rec['licence']} "
            f"({rec['licence_url'] or 'see the page'}), {rec['page']}")


def step_id(hu: str) -> str:
    """A first step's card id, from its words: it stays when the steps are reordered (an
    id is the card's note in every profile)."""
    return "step-" + textnorm.normalize_answer(hu)


def export(gathered: list[dict], limit: int) -> None:
    """resources/deck.jsonl: the first steps, then the written cards in order (the first
    `limit`), and deck_credits.txt naming each Tatoeba sentence's authors. Nothing is
    written while a Tatoeba example can't be credited (tatoeba_credit)."""
    cards = _cards(OUT / "written.jsonl")
    # By their Hungarian: a step's place can change (first_steps.tsv), its words don't.
    step_examples = ({c["hu"]: c["examples"] for c in map(json.loads, STEPS_WRITTEN.open())}
                     if STEPS_WRITTEN.exists() else {})
    # Every pair in Tatoeba's file, not only those gathered for a word: an example the
    # writer took from another word's list is credited all the same.
    originals = {"+".join(p["ids"]): p for p in tatoeba_pairs()}
    credit_lines, uncredited = [], []

    def credit(card_id: str, examples: list[dict]) -> None:
        for e in examples:
            if e["source"].startswith("tatoeba:"):
                line, problem = tatoeba_credit(e, originals)
                if problem:
                    uncredited.append(f"{card_id}: {problem}")
                else:
                    credit_lines.append(line)

    rows = []
    for step in frequency.first_steps():
        single = " " not in step["hu"] and step["hu"][-1:] not in "!?."
        examples = step_examples.get(step["hu"], [])
        card_id = step_id(step["hu"])
        credit(card_id, examples)
        rows.append({"id": card_id, "kind": "word" if single else "phrase",
                     "hu": step["hu"], "en": step["en"],
                     "meanings": list(dict.fromkeys(plain(step["en"]) + step["also"])),
                     "pos": "", "forms": "", "note": step["note"], "examples": examples,
                     "level": "A1", "group": step["group"],
                     **({"frame": step["frame"]} if step["frame"] else {})})
    words = [g for g in (gathered[:limit] if limit else gathered) if g["word"] in cards]
    for g in words:
        c = cards[g["word"]]
        credit(f"word-{g['word']}", c["examples"])
        rows.append({"id": f"word-{g['word']}", "kind": "word", "hu": c["word"], "en": c["en"],
                     "meanings": c["meanings"], "pos": c["pos"], "forms": c["forms"],
                     "note": c["note"], "examples": c["examples"],
                     "level": g.get("level", ""), "rank": g["rank"]})
    if uncredited:
        sys.exit(f"Not exported: {len(uncredited)} Tatoeba examples can't be credited. Fix "
                 f"them in {OUT / 'written.jsonl'} (or the steps' file):\n  "
                 + "\n  ".join(uncredited))
    recordings = json.loads(AUDIO_MAP.read_text("utf-8")) if AUDIO_MAP.exists() else {}
    audio_lines = set()
    for row in rows:
        rec = recordings.get(_spoken(row))
        if rec:
            row["audio"] = [rec["file"]]
            audio_lines.add(audio_credit(rec))
    # The drawings tools/build_pictures.py chose, checked and put in the resources.
    import build_pictures
    build_pictures.relocate(OUT.parent)
    shown = 0
    for row in rows:
        emoji = build_pictures.picked().get(row["id"])
        if emoji and (build_pictures.PICTURES / build_pictures.noto_file(emoji)).is_file():
            row["images"] = [build_pictures.noto_file(emoji)]
            shown += 1
    # The corrections of the card review (tools/review_cards.py), and the credits again:
    # an example it rewrote from a Tatoeba sentence is still that sentence's.
    import review_cards
    fixed, stale = review_cards.apply_deck(rows, review_cards.corrections("deck"))
    if stale:
        print(f"{len(stale)} cards changed since the card review: review them again "
              f"({', '.join(stale[:5])})")
    review_cards.prune_pictures(rows)
    playing = {a for row in rows for a in row.get("audio", [])}
    audio_lines = {x for x in audio_lines if x.split(":", 1)[0] in playing}
    for stale in AUDIO_DIR.glob("*.mp3"):
        if stale.name not in playing:
            stale.unlink()
    credit_lines.clear()
    for row in rows:
        credit(row["id"], row["examples"])
    if uncredited:
        raise SystemExit("Tatoeba examples that can't be credited:\n" + "\n".join(uncredited))
    import plain_words
    plain_words.reword_deck(rows)          # no grammar-book words in what a learner reads
    head = {"deck": "DAHungarianTutor", "version": hashlib.sha256(
                json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16],
            "licence": "CC BY-SA 4.0", "credits": DECK_CREDITS}
    DECK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [head, *rows]),
                    "utf-8")
    CREDITS.write_text(CREDITS_HEADER + "\n" + "\n".join(sorted(set(credit_lines))) + "\n",
                       "utf-8")
    if audio_lines:
        AUDIO_CREDITS.write_text(AUDIO_CREDITS_HEADER + "\n" + "\n".join(sorted(audio_lines))
                                 + "\n", "utf-8")
    print(f"{len(audio_lines)} cards with a recording, {shown} with a picture")
    print(f"exported {len(rows)} cards ({len(rows) - len(words)} first steps, "
          f"{sum(1 for x in step_examples.values() if x)} with examples) to "
          f"{DECK.relative_to(ROOT)}; {len(set(credit_lines))} Tatoeba credits")


def append(gathered: list[dict], replaces: list[str]) -> None:
    """The written cards of this cache (words added later: --words), onto the shipped
    deck after its own, with their Tatoeba credits; its first line names the retired
    add-ons the deck now replaces ("replaces": the app then takes their decks out,
    decks.retire_add_ons) and gets a new version. A card with problems still, or
    already in the deck, isn't added."""
    cards = _cards(OUT / "written.jsonl")
    lines = DECK.read_text("utf-8").splitlines()
    head, rows = json.loads(lines[0]), [json.loads(x) for x in lines[1:]]
    have = {r["id"] for r in rows}
    originals = {"+".join(p["ids"]): p for p in tatoeba_pairs()}
    credit_lines, problems, added = [], [], 0
    for g in gathered:
        c = cards.get(g["word"])
        card_id = f"word-{g['word']}"
        if c is None or card_id in have:
            continue
        if c.get("problems"):
            problems.append(f"{g['word']}: {'; '.join(c['problems'])}")
            continue
        for e in c["examples"]:
            if e["source"].startswith("tatoeba:"):
                line, problem = tatoeba_credit(e, originals)
                if problem:
                    problems.append(f"{card_id}: {problem}")
                else:
                    credit_lines.append(line)
        word = c["word"]
        rows.append({"id": card_id, "kind": "phrase" if " " in word or "…" in word else "word",
                     "hu": word, "en": c["en"], "meanings": c["meanings"], "pos": c["pos"],
                     "forms": c["forms"], "note": c["note"], "examples": c["examples"],
                     "level": g.get("level", ""), "rank": g["rank"]})
        added += 1
    if problems:
        print("Not added (fix them and append again):\n  " + "\n  ".join(problems))
    head["replaces"] = sorted(set(head.get("replaces", [])) | set(replaces))
    import plain_words
    plain_words.reword_deck(rows)
    head["version"] = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                                     .encode()).hexdigest()[:16]
    DECK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [head, *rows]),
                    "utf-8")
    old = CREDITS.read_text("utf-8").splitlines()[1:] if CREDITS.exists() else []
    CREDITS.write_text(CREDITS_HEADER + "\n" + "\n".join(sorted(
        {x for x in old if x.strip()} | set(credit_lines))) + "\n", "utf-8")
    print(f"added {added} cards to {DECK.relative_to(ROOT)} ({len(rows)} now), "
          f"version {head['version']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["pick", "gather", "write", "fix", "review",
                                      "distinguish", "notes", "steps", "audio", "export",
                                      "append"])
    ap.add_argument("--words", type=Path,
                    help="pick/gather: these words (a list, one a line) instead of the "
                         "commonest: cards added to a deck already shipped")
    ap.add_argument("--against-shipped", action="store_true",
                    help="distinguish: tell the cards apart from the shipped deck's too")
    ap.add_argument("--replaces", nargs="*", default=[],
                    help="append: the retired add-ons the deck now replaces")
    ap.add_argument("--count", type=int, default=3000)
    ap.add_argument("--limit", type=int, default=0, help="write/export: the first N words")
    ap.add_argument("--sample", type=int, default=0, help="write: only N words, spread out")
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--workers", type=int, default=1, help="write: batches at once")
    ap.add_argument("--guide", type=Path,
                    help="pick: a DAHungarianTutor profile's dateacher.db (read only) with a "
                         "lesson-numbered course (MagyarOK) whose order guides the deck's")
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=400, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE, args.cache)
    buildtools.budget.limit = args.max_calls
    check_downloads()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.stage == "steps":
        steps(args.model, args.reviewer)
        return 0
    if args.stage == "audio":
        audio()
        return 0
    if args.stage == "distinguish":
        buildtools.need(OUT / "written.jsonl", "write the cards first")
        global AGAINST_SHIPPED
        AGAINST_SHIPPED = args.against_shipped
        distinguish(args.model, args.reviewer)
        return 0
    if args.stage == "notes":
        buildtools.need(OUT / "written.jsonl", "write the cards first")
        notes_stage(args.model, args.reviewer)
        return 0
    if args.stage in ("write", "fix", "review", "export", "append"):
        found = buildtools.need(OUT / "gathered.jsonl", "run the pick and gather stages "
                                "first, or give --cache the cache the deck was built in")
        gathered = [json.loads(line) for line in found.open()]
        if args.stage == "write":
            write(gathered, args.model, args.sample, args.limit, workers=args.workers)
        elif args.stage == "fix":
            fix(gathered, args.model, {})
        elif args.stage == "review":
            fix(gathered, args.model, review(args.reviewer))
            mark_reviewed()
        elif args.stage == "append":
            append(gathered, args.replaces)
        else:
            export(gathered, args.limit)
        return 0
    if args.words is not None:
        picked = pick_words(args.words)
    elif args.guide is None:
        print("No --guide: the words go by level and frequency only. (The shipped deck was "
              "also guided by MagyarOK's lesson order, from its author's profile.)")
    elif not args.guide.exists():
        sys.exit(f"--guide {args.guide}: there's no such file")
    if args.words is None:
        picked = pick(args.count, args.guide)
    (OUT / "picked.jsonl").write_text(
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in picked), "utf-8")
    print(f"picked {len(picked)} words (ranks {picked[0]['rank']}..{picked[-1]['rank']})")
    if args.stage == "gather":
        gathered = gather(picked)
        (OUT / "gathered.jsonl").write_text(
            "".join(json.dumps(g, ensure_ascii=False) + "\n" for g in gathered), "utf-8")
        with_examples = sum(1 for g in gathered if g["examples"])
        print(f"gathered {len(gathered)}: {with_examples} with Tatoeba examples")
    return 0


if __name__ == "__main__":
    sys.exit(main())
