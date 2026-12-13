# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Review every card DAHungarianTutor ships, and keep the corrections.

    uv run python tools/review_cards.py review --paid DIR [--pdf FILE] [--only KIND ...]
    uv run python tools/review_cards.py settle --paid DIR [--pdf FILE] [--decks DIR ...]
    uv run python tools/review_cards.py apply

The cards: the deck (resources/deck.jsonl), the FSI course (fsi.jsonl), the fixes for
add-on cards (addon_fixes.jsonl) and, with --pdf (your own copy of the MagyarOK 1
useful expressions), the phrasebook's cards as the app makes them from it.

review   A model (--model) reads each card as the learner sees it and leaves a good one
         alone. A card that is wrong or silly (a wrong meaning, unnatural Hungarian or
         English, an example that misses the word's sense, a note in jargon or wrong, a
         picture that doesn't fit) is corrected, changing only what is wrong. Anything
         that matches a paid deck word for word (--paid: the folders of the paid decks)
         and is someone's writing, not plain language, is written anew. New Hungarian
         is spell-checked by the dictionary; a model from another maker (--reviewer)
         reads every decision, the "ok"s too, and what it objects to is decided again.
         A card the two still disagree on, or that only a person can put right (a
         headword spelt wrong), is listed for a person, not changed. Decisions are kept
         in the build cache (card-review.json), so a run can stop and go on, and a
         second run asks no model about a card it has decided.
settle   For the cards left for a person: the model makes the final decision, with both
         teachers' notes before it (a note that agrees is no objection): leave it, correct
         it, or, for a deck card, remove it (a word that doesn't exist on its own, or far
         too rare or technical for the deck). The second model reads those decisions;
         what it still objects to is listed for a person and left as it is.
apply    Writes the corrections (tools/cards_reviewed.jsonl, committed) into the shipped
         files: new deck and FSI versions (so installs take them), the deck's Tatoeba
         credits made again. Each correction names the card's content as it was
         reviewed; one whose card has changed since is skipped and reported, for review
         again. tools/build_deck.py, build_fsi.py and build_addon_fixes.py apply them
         too, so a rebuild keeps them.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))
import buildtools  # noqa: E402

RESOURCES = ROOT / "src" / "dateacher" / "resources"
DECK = RESOURCES / "deck.jsonl"
FSI = RESOURCES / "fsi.jsonl"
FIXES = RESOURCES / "addon_fixes.jsonl"
PHRASEBOOK = RESOURCES / "phrasebook_fixes.jsonl"
PICTURES = RESOURCES / "deck_pictures"
REVIEWED = Path(__file__).with_name("cards_reviewed.jsonl")
CACHE_DIR = buildtools.default_cache()
CACHE = CACHE_DIR / "card-review.json"
KINDS = ("deck", "fsi", "fixes", "phrasebook")
BATCH = {"deck": 15, "fsi": 40, "fixes": 25, "phrasebook": 30}
WORKERS = 10

RULES = """Real problems only:
1. Wrong: a meaning or translation that is wrong, misleading or misses the word's main \
sense; English that doesn't say what the Hungarian says; wrong forms or part of speech; a \
note that states something false.
2. Unnatural or ungrammatical Hungarian or English, or Hungarian spelt wrong.
3. An example that doesn't use the word in the card's sense, or is nonsensical, bizarre, \
offensive, culturally off, dated, or far too hard for a beginner's card.
4. A note a beginner can't follow (grammar jargon instead of plain words), or one that \
names a Hungarian word without saying what it means.
5. Meanings that aren't meanings (notes, examples, duplicates, the Hungarian itself).
6. A picture that doesn't show the card's meaning.
7. Copying: a field marked "matches_paid_course" that is an example sentence, a note or \
distinctive wording someone wrote. Plain translations, greetings, stock phrases and \
everyday collocations are the language and are fine.
Not problems: style or taste, British or American spelling, a good card you'd word \
differently, a missing nice-to-have."""

JUDGE = f"""You are a native Hungarian teacher and a careful editor, checking the \
flashcards of a Hungarian app for English-speaking beginners (A1 to B1). Each item is one \
card as the learner sees it. For each, decide:
- "ok": the card is right and sensible. Leave a good card alone.
- "fix": something on it is wrong or silly. Give the corrected fields in "set": only the \
fields that change, each with its whole new value as JSON (a string, or a list for \
meanings and examples, each example {{"hu": ..., "en": ...}}). Change only what is wrong \
and keep the rest exactly. Replace a bad example with a better one rather than deleting \
it. New Hungarian must be natural and correctly spelt; an example must use the card's \
word in the card's sense, and its English must translate it faithfully. Only the fields \
listed in "editable" may change; "remove_picture" takes true.
- "human": something is wrong that the editable fields can't put right (the Hungarian \
headword itself is wrong, or the card shouldn't exist). Say what.
Say the problem in "problem" (empty for "ok").
{RULES}
An item with "second_opinion" was questioned by another teacher: decide again, taking \
it into account. You may disagree; then say why in "problem". Answer every item by its id."""

SECOND = f"""You are a native Hungarian teacher giving a second opinion on flashcards for \
English-speaking beginners (A1 to B1). Each item: the card, and another teacher's \
decision ("ok", a "fix" with the fields it changes, or "human"). Object only to real \
mistakes: a fix that is wrong, unnatural, makes the card worse, or changes something \
that was fine; an "ok" card that has a real problem; a "human" that a fix could have \
handled. For each objection give the item's id and what is wrong.
{RULES}"""

_DECISIONS = {"type": "object", "additionalProperties": False, "required": ["items"],
              "properties": {"items": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False,
                  "required": ["id", "verdict", "problem", "set"],
                  "properties": {
                      "id": {"type": "string"},
                      "verdict": {"type": "string", "enum": ["ok", "fix", "human"]},
                      "problem": {"type": "string"},
                      "set": {"type": "array", "items": {
                          "type": "object", "additionalProperties": False,
                          "required": ["field", "value"],
                          "properties": {"field": {"type": "string"},
                                         "value": {"type": "string"}}}}}}}}}
ARBITER = f"""You are a native Hungarian teacher making the final decision on flashcards \
of a Hungarian app for English-speaking beginners (A1 to B1) that two other teachers \
couldn't settle. Each item is one card; "teachers_notes" says what they wrote. Some notes \
only agree that a card or a correction is fine: that is no objection. Decide now:
- "ok": the card is right as it is.
- "fix": give the corrected fields in "set", as a first reviewer would: only the fields \
that change, each with its whole new value as JSON. Change only what is wrong.
- "remove": only for a card of the deck (kind deck in its id) that teaches something that \
doesn't exist on its own (a verb stem that only lives with a prefix), is wrong beyond \
repair, or is far too rare or technical for an A1 to B1 deck.
- "human": only if none of these can work; say why.
{RULES}
Answer every item by its id."""
_ARBITRATED = json.loads(json.dumps(_DECISIONS))
_ARBITRATED["properties"]["items"]["items"]["properties"]["verdict"]["enum"] = [
    "ok", "fix", "remove", "human"]
_ISSUES = {"type": "object", "additionalProperties": False, "required": ["issues"],
           "properties": {"issues": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["id", "problem"],
               "properties": {"id": {"type": "string"}, "problem": {"type": "string"}}}}}}

_lock = threading.Lock()


def _hash(shown: dict) -> str:
    return hashlib.sha256(json.dumps(shown, ensure_ascii=False, sort_keys=True)
                          .encode()).hexdigest()[:16]


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _picture(name: str) -> str:
    """'emoji_u2615.png' -> '☕ (HOT BEVERAGE)'."""
    codes = re.findall(r"[0-9a-f]{4,6}", name.removeprefix("emoji_u").removesuffix(".png"))
    chars = "".join(chr(int(c, 16)) for c in codes)
    names = [unicodedata.name(ch, "") for ch in chars if unicodedata.name(ch, "")]
    return f"{chars} ({', '.join(names)})"


# -- the cards, as the learner sees them --------------------------------------------------

class Card:
    """One card: what the model reads (shown), what it may change, how it's found."""

    def __init__(self, kind: str, cid: str, shown: dict, editable: list[str], word: str,
                 context: dict | None = None, own: tuple[str, ...] | None = None):
        self.kind, self.id, self.shown, self.editable, self.word = (kind, cid, shown,
                                                                     editable, word)
        # What the reader needs to know but isn't this card's to change (not hashed), and
        # which fields are ours to check for copying (None: all of them).
        self.context, self.own = context or {}, own
        self.hash = _hash(shown)
        self.key = f"{kind}:{cid}:{self.hash}"


def deck_cards(rows: list[dict] | None = None) -> list[Card]:
    """The deck's cards (its rows without the header: the shipped file's by default)."""
    out = []
    for row in _lines(DECK)[1:] if rows is None else rows:
        shown = {k: row[k] for k in ("hu", "en", "meanings", "pos", "forms", "note")
                 if row.get(k)}
        shown["kind"] = row["kind"]
        if row.get("frame"):
            shown["frame"] = row["frame"]
        shown["examples"] = [{"hu": e["hu"], "en": e["en"]} for e in row["examples"]]
        if row.get("images"):
            shown["picture"] = _picture(row["images"][0])
        editable = ["en", "meanings", "pos", "forms", "note", "examples"]
        editable += ["frame"] if row.get("frame") else []
        editable += ["remove_picture"] if row.get("images") else []
        out.append(Card("deck", row["id"], shown, editable, row["hu"]))
    return out


FSI_ABOUT = ("a word or basic sentence of the FSI Hungarian course (1962), with the "
             "course's recording of the Hungarian")


def fsi_shown(row: dict) -> dict:
    """An FSI item as the learner sees it: its card (our corrections) over the course's
    text."""
    f, card = row["fields"], row.get("card") or {}
    shown = {"hu": card.get("hu") or f["Expression"], "en": card.get("en") or f["Meaning"],
             "about": FSI_ABOUT}
    for name in ("meanings", "note", "examples"):
        if card.get(name):
            shown[name] = card[name]
    return shown


def fsi_cards(rows: list[dict] | None = None) -> list[Card]:
    out = []
    for row in _lines(FSI)[1:] if rows is None else rows:
        f = row["fields"]
        shown = fsi_shown(row)
        out.append(Card("fsi", str(row["id"]), shown, ["en", "meanings", "note", "examples"],
                        f["Expression"],
                        context={"note_for_you": "The Hungarian is what the recording says "
                                 "and how learners' progress is kept: it can't change here. "
                                 "If it is really wrong (not just punctuation), answer "
                                 "human."}))
    return out


def base_cards(folders: list[Path]) -> dict[str, dict]:
    """Word key -> the card an add-on fix is laid over (the FSI course's, or a deck's in
    these folders): context for reading the fix, never shipped."""
    from dateacher import fsi
    from dateacher.anki.colpkg import Package
    from dateacher.anki.mapping import candidate_from_note
    out: dict[str, dict] = {}

    def add(notes) -> None:
        for note in notes:
            c = candidate_from_note(note)
            if c and c.key not in out:
                out[c.key] = {"hu": c.hu, "en": c.en, "meanings": c.meanings[:6]}

    add(fsi.notes(_lines(FSI)[1:]))
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() in (".apkg", ".colpkg") and "collection-" not in path.name:
                with Package(path) as package:
                    add(package.notes())
    return out


def fix_cards(headwords: dict[str, str], bases: dict[str, dict]) -> list[Card]:
    from dateacher import addons
    out = []
    for row in _lines(FIXES):
        if "fields" not in row:
            continue                                   # a spelling link
        if "key_hash" in row:
            base = headwords.get(row["key_hash"])
            if base is None:
                raise SystemExit(f"give --paid the deck with {row['key_hash']}'s headword")
            row = addons.resolve_fix(row, base)
            cid = "#" + _hash({"key": row["key"]})
        else:
            cid = row["key"]
        word = row["key"].split("#")[0]
        shown = {"word": word, "about": "a correction laid over this word's card from an "
                 "add-on deck: these fields replace the deck's"}
        shown.update({k: v for k, v in row["fields"].items()})
        context = {"note_for_you": "Only the fields shown are this correction; every other "
                   "field comes from the deck card it is laid over (deck_card, when known). "
                   "Don't add a field just because it isn't shown here."}
        if word in bases:
            context["deck_card"] = bases[word]
        out.append(Card("fixes", cid, shown,
                        [k for k in ("hu", "en", "meanings", "note", "examples")], word,
                        context=context))
    return out


def phrasebook_cards(pdf: Path) -> tuple[list[Card], list[str]]:
    from dateacher.courses import phrasebook
    rows = phrasebook.read(pdf)
    fixed = phrasebook.fixes()
    out = []
    for c in phrasebook.cards(rows):
        shown = {"hu": c["hu"], "also_right": c["variants"], "en": c["en"],
                 "note": c["note"],
                 "about": "a card from a phrasebook of useful expressions the learner owns"}
        key, n = c["id"].rsplit("-", 1)
        card = (fixed.get(key, {}).get("cards") or [{}])[int(n)] if key in fixed else {}
        ours = "en" in card
        context = {"note_for_you": "The Hungarian, and the English unless it is marked "
                   "en_is_ours, are read from the learner's own copy of the book when the "
                   "app runs: never shipped, and not copying. Only fix them if wrong; a new "
                   "English must be your own words, not the book's.",
                   "en_is_ours": ours}
        out.append(Card("phrasebook", c["id"], shown, ["en", "note"], c["hu"],
                        context=context, own=("note", "en") if ours else ("note",)))
    book = [t for r in rows for t in (r.hu, r.en)]
    return out, book


# -- the review --------------------------------------------------------------------------

def _paid_marks(card: Card, paid) -> list[str]:
    import build_addon_fixes as bf
    marks = []
    for field, value in card.shown.items():
        if card.own is not None and field not in card.own:
            continue
        texts = ([value] if isinstance(value, str) else
                 [t for v in value for t in (v.values() if isinstance(v, dict) else [v])]
                 if isinstance(value, list) else [])
        if field not in ("about", "picture") and any(bf.matches(t, paid) for t in texts):
            marks.append(field)
    return marks


def _payload(card: Card, paid, note: str = "") -> dict:
    item = {"id": card.key, **card.shown, **card.context, "editable": card.editable}
    marks = _paid_marks(card, paid) if paid is not None else []
    if marks:
        item["matches_paid_course"] = marks
    if note:
        item["second_opinion"] = note
    return item


def _parse(card: Card, answer: dict) -> tuple[dict, str]:
    """({field: value}, "") or ({}, why the answer can't stand)."""
    changes = {}
    for entry in answer["set"]:
        field = entry["field"]
        if field not in card.editable:
            return {}, f"{field!r} can't change (editable: {', '.join(card.editable)})"
        try:
            value = json.loads(entry["value"])
        except ValueError:
            value = entry["value"]                     # a plain string, as written
        changes[field] = value
    if answer["verdict"] == "fix" and not changes:
        return {}, "a fix with nothing in 'set'"
    for field, value in changes.items():
        if field == "meanings" and not (isinstance(value, list) and value
                                        and all(isinstance(m, str) and m.strip()
                                                for m in value)):
            return {}, "meanings must be a list of strings"
        if field == "examples" and not (
                isinstance(value, list) and value and all(
                    isinstance(e, dict) and set(e) == {"hu", "en"} and e["hu"].strip()
                    and e["en"].strip() for e in value)):
            return {}, 'examples must be a list of {"hu", "en"}'
        if field == "remove_picture" and value is not True:
            return {}, "remove_picture takes true"
        if field in ("en", "hu_spelling", "frame", "hu") and not (
                isinstance(value, str) and value.strip()):
            return {}, f"{field} must be a non-empty string"
        if field in ("note", "forms", "pos") and not isinstance(value, str):
            return {}, f"{field} must be a string"
    return changes, ""


def _problem(h, card: Card, answer: dict | None, paid, book: list[str]) -> str:
    """Why a decision can't stand ("" if it can)."""
    import build_addon_fixes as bf

    from dateacher.grammar import morph
    if answer is None:
        return "no answer"
    if answer["verdict"] == "remove" and card.kind != "deck":
        return "only a card of the deck can be removed: correct it instead"
    if answer["verdict"] != "fix":
        return ""
    changes, why = _parse(card, answer)
    if why:
        return why
    hungarian = []
    for e in changes.get("examples", []):
        old = {x["hu"] for x in card.shown.get("examples", [])}
        if e["hu"] not in old:
            hungarian.append(e["hu"])
            if (card.kind in ("deck", "fixes") and card.shown.get("kind", "word") == "word"
                    and " " not in card.word.strip() and not bf._uses(h, card.word, e["hu"])):
                return f"the example {e['hu']!r} doesn't use {card.word!r}"
    for field in ("hu_spelling", "hu", "forms"):
        if changes.get(field):
            hungarian.append(changes[field])
    if changes.get("frame"):
        hungarian.append(changes["frame"].replace("___", " "))
    for text in hungarian:
        bad = morph.misspelled(h, text)
        if bad:
            return f"the dictionary doesn't know {bad} in {text!r}"
    if paid is not None:
        for e in changes.get("examples", []):
            if any(bf.matches(t, paid) for t in (e["hu"], e["en"])) and e not in card.shown.get(
                    "examples", []):
                return f"the new example {e['hu']!r} matches a paid course: write your own"
        if changes.get("note") and bf.shares_run(changes["note"], paid):
            return "the new note shares words with a paid course: write your own"
    if card.kind == "phrasebook":
        joined = " ".join(str(v) for v in changes.values())
        if any(len(t.split()) >= 4 and bf.norm(t) in bf.norm(joined) for t in book):
            return "it repeats the phrasebook's own text: use your own words"
    return ""


def review(cards: list[Card], paid, book: list[str], model: str, reviewer: str) -> dict:
    from dateacher.grammar import morph
    h = morph.checker()
    cache = json.loads(CACHE.read_text("utf-8")) if CACHE.exists() else {}
    by_key = {c.key: c for c in cards}
    todo = [c for c in cards if c.key not in cache]
    print(f"{len(cards)} cards; {len(cards) - len(todo)} decided before; {len(todo)} to read",
          flush=True)

    def save() -> None:
        with _lock:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), "utf-8")

    def judge(batch: list[Card], notes: dict[str, str]) -> dict[str, dict]:
        payload = [_payload(c, paid, notes.get(c.key, "")) for c in batch]
        with _lock:
            buildtools.budget.take()
        reply = _call(model, JUDGE, payload, _DECISIONS, 24000)
        return {a["id"]: a for a in reply.data["items"] if a["id"] in by_key}

    def settle(batch: list[Card], notes: dict[str, str]) -> dict[str, dict]:
        """Decisions for a batch that pass the checks (two more tries at most)."""
        got = judge(batch, notes)
        for _ in range(2):
            wrong = {c.key: _problem(h, c, got.get(c.key), paid, book) for c in batch}
            wrong = {k: v for k, v in wrong.items() if v}
            if not wrong:
                break
            again = [by_key[k] for k in wrong]
            got.update(judge(again, {k: f"{notes.get(k, '')} Your last answer couldn't be "
                                        f"used: {why}".strip() for k, why in wrong.items()}))
        return got

    def second(batch: list[Card], got: dict[str, dict]) -> dict[str, str]:
        payload = []
        for c in batch:
            a = got[c.key]
            payload.append({"id": c.key, "card": {**c.shown, **c.context},
                            "decision": a["verdict"],
                            "problem": a["problem"],
                            "changes": {s["field"]: s["value"] for s in a["set"]}})
        with _lock:
            buildtools.budget.take()
        reply = _call(reviewer, SECOND, payload, _ISSUES, 12000)
        return {i["id"]: i["problem"] for i in reply.data["issues"] if i["id"] in got}

    def one(batch: list[Card]) -> None:
        got = settle(batch, {})
        ready = [c for c in batch if c.key in got
                 and not _problem(h, c, got[c.key], paid, book)]
        objections = second(ready, got) if ready else {}
        if objections:
            redo = [by_key[k] for k in objections]
            first = {k: got[k] for k in objections}
            got.update(settle(redo, {k: f"Another teacher objected: {v}"
                                     for k, v in objections.items()}))
            changed = [c for c in redo if got.get(c.key) != first[c.key]
                       and not _problem(h, c, got.get(c.key), paid, book)]
            still = second(changed, got) if changed else {}
            for k in objections:
                if k in still or got.get(k) == first[k]:
                    # Kept its first answer, or the other teacher still objects: a person
                    # decides. The card is left as it is meanwhile.
                    note = still.get(k) or objections[k]
                    got[k] = {"verdict": "human", "set": [],
                              "problem": f"disputed: {got[k]['problem'] or 'kept as is'}; "
                                         f"second opinion: {note}"}
        with _lock:
            for c in batch:
                a = got.get(c.key)
                if a is None or _problem(h, c, a, paid, book):
                    continue                           # asked again next run
                changes = _parse(c, a)[0] if a["verdict"] == "fix" else {}
                cache[c.key] = {"verdict": a["verdict"], "problem": a["problem"],
                                "set": changes}
        save()

    batches: list[list[Card]] = []
    for kind in KINDS:
        mine = [c for c in todo if c.kind == kind]
        batches += [mine[i:i + BATCH[kind]] for i in range(0, len(mine), BATCH[kind])]
    done = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for future in [pool.submit(one, b) for b in batches]:
            try:
                future.result()
            except buildtools.CallLimit as exc:
                print(exc)
            except Exception as exc:                   # one batch: the rest go on
                print(f"  a batch failed: {exc!r}", flush=True)
            done += 1
            if done % 10 == 0 or done == len(batches):
                print(f"  {done}/{len(batches)} batches", flush=True)
    return cache


def _call(model: str, system: str, payload: list, schema: dict, max_tokens: int):
    from dateacher.ai.client import complete_json
    return complete_json(model, system, json.dumps(payload, ensure_ascii=False), schema,
                         timeout=600, max_tokens=max_tokens)


# -- keeping the corrections ------------------------------------------------------------

def write_reviewed(cards: list[Card], cache: dict) -> tuple[int, list]:
    """tools/cards_reviewed.jsonl from the decisions; (corrections, cards for a person)."""
    human = []
    old = {}
    reviewed_kinds = {c.kind for c in cards}
    present = {(c.kind, c.id) for c in cards}
    if REVIEWED.exists():
        for e in _lines(REVIEWED):
            # Kept for a card still there, though it now reads differently (the files
            # already have the correction: reviewing them again must not lose it), and
            # for kinds this run didn't read. A card that's gone takes its own along.
            if (e["kind"] not in reviewed_kinds or (e["kind"], e["id"]) in present
                    or e["set"].get("remove")):      # a removal: its card is gone by design
                old[(e["kind"], e["id"], e["hash"])] = e
    for c in cards:
        d = cache.get(c.key)
        if d and d["verdict"] in ("fix", "remove"):
            changes = d["set"] if d["verdict"] == "fix" else {"remove": True}
            # No reason here: it can quote what was replaced (the build cache keeps it).
            old[(c.kind, c.id, c.hash)] = {"kind": c.kind, "id": c.id, "hash": c.hash,
                                           "set": changes}
        elif d and d["verdict"] == "human":
            human.append((c, d["problem"]))
    rows = sorted(old.values(), key=lambda e: (KINDS.index(e["kind"]), e["id"]))
    REVIEWED.write_text("".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n"
                                for e in rows), "utf-8")
    return len(rows), human


def corrections(kind: str) -> dict[str, dict]:
    """id -> its correction, for one kind of card (the builders call this)."""
    if not REVIEWED.exists():
        return {}
    return {e["id"]: e for e in _lines(REVIEWED) if e["kind"] == kind}


def _source_for(new: dict, old_examples: list[dict]) -> str:
    """An example's source after a correction: unchanged keeps its own; one made from a
    Tatoeba sentence stays credited to it, marked changed; one written anew is own."""
    for e in old_examples:
        if e["hu"] == new["hu"] and e["en"] == new["en"]:
            return e["source"]
    best = max(old_examples, key=lambda e: difflib.SequenceMatcher(
        None, e["hu"], new["hu"]).ratio(), default=None)
    if (best and best["source"].startswith("tatoeba:")
            and difflib.SequenceMatcher(None, best["hu"], new["hu"]).ratio() >= 0.6):
        ids = re.match(r"tatoeba:(\d+\+\d+)", best["source"]).group(1)
        return f"tatoeba:{ids} (changed)"
    return "own"


def apply_deck(rows: list[dict], fixes: dict[str, dict]) -> tuple[int, list[str]]:
    """Corrections into the deck's rows (no header), in place: (applied, stale ids)."""
    applied, stale, removed = 0, [], []
    shown_hash = {c.id: c.hash for c in deck_cards(rows)}
    for row in rows:
        e = fixes.get(row["id"])
        if not e:
            continue
        if shown_hash[row["id"]] != e["hash"]:
            stale.append(row["id"])
            continue
        if e["set"].get("remove"):
            removed.append(row)
            applied += 1
            continue
        for field, value in e["set"].items():
            if field == "remove_picture":
                row.pop("images", None)
            elif field == "examples":
                old = row["examples"]
                row["examples"] = [{"hu": x["hu"], "en": x["en"],
                                    "source": _source_for(x, old)} for x in value]
            else:
                row[field] = value
        applied += 1
    for row in removed:                  # the deck retires it (deck.retire)
        rows.remove(row)
    return applied, stale


def apply_fsi(rows: list[dict], fixes: dict[str, dict]) -> tuple[int, list[str]]:
    """Into the FSI items' cards (the course's own text, which keys the item and matches
    its recording, stays)."""
    applied, stale = 0, []
    for row in rows:
        e = fixes.get(str(row["id"]))
        if not e:
            continue
        if _hash(fsi_shown(row)) != e["hash"]:
            stale.append(str(row["id"]))
            continue
        card = dict(row.get("card") or {})
        for field, value in e["set"].items():
            if field == "note" and not value:
                card.pop("note", None)
            else:
                card[field] = value
        row["card"] = card
        applied += 1
    return applied, stale


def apply_fixes(rows: list[dict], fixes: dict[str, dict]) -> tuple[int, list[str]]:
    """Into addon_fixes rows as the builder holds them (plain keys)."""
    applied, stale = 0, []
    for row in rows:
        if "fields" not in row or "key" not in row:
            continue
        word = row["key"].split("#")[0]
        hashed = "#" + _hash({"key": row["key"]})
        e = fixes.get(row["key"]) or fixes.get(hashed)
        if not e:
            continue
        shown = {"word": word, "about": "a correction laid over this word's card from an "
                 "add-on deck: these fields replace the deck's", **row["fields"]}
        if _hash(shown) != e["hash"]:
            stale.append(row["key"])
            continue
        for field, value in e["set"].items():
            if value == "" and field == "note":
                row["fields"].pop("note", None)
            else:
                row["fields"][field] = value
        applied += 1
    return applied, stale


def apply_phrasebook(rows: list[dict], fixes: dict[str, dict], pdf_rows) -> tuple[int, list]:
    """Into phrasebook_fixes rows. A card of a row without a fix gets one (the whole row
    as its words); an English set here replaces one made from the book's."""
    from dateacher.courses import phrasebook
    by_row = {r["row"]: r for r in rows if "row" in r}
    shown = {c["id"]: c for c in phrasebook.cards(pdf_rows, by_row)}
    applied, stale = 0, []
    for cid, e in fixes.items():
        c = shown.get(cid)
        if c is None:
            stale.append(cid)
            continue
        now = {"hu": c["hu"], "also_right": c["variants"], "en": c["en"], "note": c["note"],
               "about": "a card from a phrasebook of useful expressions the learner owns"}
        if _hash(now) != e["hash"]:
            stale.append(cid)
            continue
        key, n = cid.rsplit("-", 1)
        fix = by_row.get(key)
        if fix is None:
            row = next(r for r in pdf_rows if r.key == key)
            fix = {"row": key, "cards": [{"forms": [list(range(len(phrasebook.tokens(row.hu))))]}]}
            rows.append(fix)
            by_row[key] = fix
        card = fix["cards"][int(n)]
        if "en" in e["set"]:
            card["en"] = e["set"]["en"]
            card.pop("en_parts", None)
            card.pop("en_check", None)
        if "note" in e["set"]:
            if e["set"]["note"]:
                card["note"] = e["set"]["note"]
            else:
                card.pop("note", None)
        applied += 1
    return applied, stale


def prune_pictures(rows: list[dict]) -> int:
    """The deck's pictures no card shows any more, and their credits, are left out (a
    correction can take a card's picture away). Returns how many."""
    used = {i for row in rows for i in row.get("images", [])}
    gone = [p for p in sorted(PICTURES.glob("*.png")) if p.name not in used]
    for p in gone:
        p.unlink()
    credits = PICTURES / "credits.txt"
    if gone and credits.exists():
        lines = credits.read_text("utf-8").splitlines()
        kept = [lines[0]] + [x for x in lines[1:] if x.split(":", 1)[0] in used]
        credits.write_text("\n".join(kept) + "\n", "utf-8")
    return len(gone)


def prune_audio(rows: list[dict]) -> int:
    """The deck's recordings no card plays any more (a removed card's), and their
    credits, are left out. Returns how many."""
    used = {a for row in rows for a in row.get("audio", [])}
    folder = RESOURCES / "deck_audio"
    gone = [p for p in sorted(folder.glob("*.mp3")) if p.name not in used]
    for p in gone:
        p.unlink()
    credits = RESOURCES / "deck_audio_credits.txt"
    if gone and credits.exists():
        lines = credits.read_text("utf-8").splitlines()
        kept = [lines[0]] + [x for x in lines[1:] if x.split(":", 1)[0] in used]
        credits.write_text("\n".join(kept) + "\n", "utf-8")
    return len(gone)


def _version(rows: list[dict]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                          .encode()).hexdigest()[:16]


def apply(pdf: Path | None, paid) -> int:
    report = []
    deck = _lines(DECK)
    head, cards = deck[0], deck[1:]
    n, stale = apply_deck(cards, corrections("deck"))     # in place: removals too
    deck = [head, *cards]
    if n:
        import build_deck
        originals = {"+".join(p["ids"]): p for p in build_deck.tatoeba_pairs()}
        lines, problems = [], []
        for row in deck[1:]:
            for e in row["examples"]:
                if e["source"].startswith("tatoeba:"):
                    line, problem = build_deck.tatoeba_credit(e, originals)
                    (problems.append(f"{row['id']}: {problem}") if problem
                     else lines.append(line))
        if problems:
            raise SystemExit("Tatoeba examples that can't be credited:\n" + "\n".join(problems))
        pictures = prune_pictures(deck[1:])
        if pictures:
            report.append(f"deck: {pictures} pictures no card shows any more, left out")
        recordings = prune_audio(deck[1:])
        if recordings:
            report.append(f"deck: {recordings} recordings no card plays any more, left out")
        import plain_words
        plain_words.reword_deck(deck[1:])
        deck[0]["version"] = _version(deck[1:])
        DECK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in deck), "utf-8")
        credits = RESOURCES / "deck_credits.txt"
        header = credits.read_text("utf-8").splitlines()[0]
        credits.write_text(header + "\n" + "\n".join(sorted(set(lines))) + "\n", "utf-8")
    report.append(f"deck: {n} corrected, {len(stale)} changed since review {stale[:5]}")
    fsi = _lines(FSI)
    n, stale = apply_fsi(fsi[1:], corrections("fsi"))
    if n:
        import plain_words
        plain_words.reword_fsi(fsi[1:])
        fsi[0]["version"] = _version(fsi[1:])
        FSI.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in fsi), "utf-8")
    report.append(f"fsi: {n} corrected, {len(stale)} changed since review {stale[:5]}")
    import build_addon_fixes as bf

    from dateacher import addons
    fixes_rows = _lines(FIXES)
    if any("key_hash" in r for r in fixes_rows):
        if paid is None:
            raise SystemExit("give --paid: some add-on fixes name their word by a hash")
        fixes_rows = [addons.resolve_fix(r, paid.headwords[r["key_hash"]])
                      if "key_hash" in r else r for r in fixes_rows]
    n, stale = apply_fixes(fixes_rows, corrections("fixes"))
    if n:
        bf.write(fixes_rows)                           # packs the hashed ones again
    report.append(f"fixes: {n} corrected, {len(stale)} changed since review {stale[:5]}")
    if pdf is not None and corrections("phrasebook"):
        from dateacher.courses import phrasebook
        lines = _lines(PHRASEBOOK)
        head, rows = lines[0], lines[1:]
        n, stale = apply_phrasebook(rows, corrections("phrasebook"), phrasebook.read(pdf))
        if n:
            import plain_words
            plain_words.reword_phrasebook(rows)
            PHRASEBOOK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                                          for r in [head, *rows]), "utf-8")
        report.append(f"phrasebook: {n} corrected, {len(stale)} changed since review")
    print("\n".join(report))
    return 0


def settle(cards: list[Card], paid, book: list[str], model: str, reviewer: str) -> list:
    """The final decision on the cards left for a person. Returns those still disputed."""
    from dateacher.grammar import morph
    h = morph.checker()
    cache = json.loads(CACHE.read_text("utf-8")) if CACHE.exists() else {}
    todo = [c for c in cards if cache.get(c.key, {}).get("verdict") == "human"
            and not cache[c.key].get("settled")]
    print(f"{len(todo)} cards to settle", flush=True)
    by_key = {c.key: c for c in todo}
    got: dict[str, dict] = {}

    def decide(batch: list[Card], notes: dict[str, str]) -> None:
        payload = [{**_payload(c, paid), "teachers_notes": cache[c.key]["problem"]
                    + (f" Your last answer couldn't be used: {notes[c.key]}"
                       if c.key in notes else "")} for c in batch]
        buildtools.budget.take()
        reply = _call(model, ARBITER, payload, _ARBITRATED, 24000)
        got.update({a["id"]: a for a in reply.data["items"] if a["id"] in by_key})

    for i in range(0, len(todo), 15):
        decide(todo[i:i + 15], {})
    for _ in range(2):
        wrong = {k: _problem(h, by_key[k], got.get(k), paid, book) for k in by_key}
        wrong = {k: v for k, v in wrong.items() if v}
        if not wrong:
            break
        batch = [by_key[k] for k in wrong]
        for i in range(0, len(batch), 15):
            decide(batch[i:i + 15], wrong)
    ready = [c for c in todo if c.key in got and not _problem(h, c, got[c.key], paid, book)]
    objections: dict[str, str] = {}
    for i in range(0, len(ready), 40):
        payload = [{"id": c.key, "card": {**c.shown, **c.context},
                    "decision": got[c.key]["verdict"], "problem": got[c.key]["problem"],
                    "changes": {s["field"]: s["value"] for s in got[c.key]["set"]}}
                   for c in ready[i:i + 40]]
        buildtools.budget.take()
        reply = _call(reviewer, SECOND.replace("another teacher's decision",
                                               "a final decision") +
                      "\nList only real objections: never a card you agree with.",
                      payload, _ISSUES, 12000)
        objections.update({x["id"]: x["problem"] for x in reply.data["issues"]
                           if x["id"] in by_key})
    disputed = []
    for c in todo:
        a = got.get(c.key)
        if a is None or _problem(h, c, a, paid, book):
            continue
        if c.key in objections or a["verdict"] == "human":
            disputed.append((c, a, objections.get(c.key, "")))
            continue
        cache[c.key] = {"verdict": a["verdict"], "problem": a["problem"], "settled": True,
                        "set": _parse(c, a)[0] if a["verdict"] == "fix" else {}}
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), "utf-8")
    out = CACHE_DIR / "card-review-disputed.json"
    out.write_text(json.dumps([{"key": c.key, "card": c.shown, "decision": a,
                                "objection": o} for c, a, o in disputed],
                              ensure_ascii=False, indent=1), "utf-8")
    print(f"settled {len(todo) - len(disputed)}; {len(disputed)} still disputed: {out}")
    return disputed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["review", "settle", "apply"])
    ap.add_argument("--paid", type=Path, nargs="+", default=[],
                    help="the folders of the paid decks (what may not be copied)")
    ap.add_argument("--pdf", type=Path, help="your copy of MOK1_useful_expressions.pdf")
    ap.add_argument("--decks", type=Path, nargs="+", default=[],
                    help="more decks the add-on fixes are laid over (for reading them)")
    ap.add_argument("--only", nargs="+", choices=KINDS, default=list(KINDS))
    ap.add_argument("--limit", type=int, default=0, help="at most this many cards of each kind")
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=2000, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE_DIR, args.cache)
    buildtools.budget.limit = args.max_calls
    import build_addon_fixes as bf
    paid = bf.published_sentences(args.paid, None) if args.paid else None
    if args.stage == "apply":
        return apply(args.pdf, paid)
    cards: list[Card] = []
    book: list[str] = []
    for kind in args.only:
        if kind == "deck":
            mine = deck_cards()
        elif kind == "fsi":
            mine = fsi_cards()
        elif kind == "fixes":
            mine = fix_cards(paid.headwords if paid is not None else {},
                             base_cards([*args.paid, *args.decks]))
        else:
            if args.pdf is None:
                print("phrasebook: give --pdf to review its cards")
                continue
            mine, book = phrasebook_cards(args.pdf)
        cards += mine[:args.limit] if args.limit else mine
    if args.stage == "settle":
        settle(cards, paid, book, args.model, args.reviewer)
        cache = json.loads(CACHE.read_text("utf-8"))
    else:
        cache = review(cards, paid, book, args.model, args.reviewer)
    n, human = write_reviewed(cards, cache)
    decided = [cache[c.key] for c in cards if c.key in cache]
    print(f"{len(decided)}/{len(cards)} decided: "
          f"{sum(d['verdict'] == 'ok' for d in decided)} ok, "
          f"{sum(d['verdict'] == 'fix' for d in decided)} corrected, "
          f"{sum(d['verdict'] == 'remove' for d in decided)} removed, "
          f"{len(human)} for a person; {n} corrections in {REVIEWED.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
