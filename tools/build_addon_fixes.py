# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build src/dateacher/resources/addon_fixes.jsonl: DAHungarianTutor's fixes for the add-on
decks' cards, from a profile where they were made and approved (an AI review of every
add-on deck's words, the surname fixes...).

    uv run python tools/build_addon_fixes.py --profile DB --decks DIR [DIR ...]
    uv run python tools/build_addon_fixes.py --copies --paid DIR [DIR ...]

Each correction is kept by word key, as an AI review's (the learner's own corrections
and DAHungarianTutor's deck both win over it); answers a grader accepted in that profile's
lessons are left out, as are its spelling links' history. The app applies a fix when
an add-on that has its word is imported (addons.apply_fixes).

The file ships with the app, so it holds nothing copied from anyone's course. Two passes:

1. A review's example sentence that is a deck's or a course's own, word for word (four
   words or more), or holds one, or shares RUN_WORDS words in a row with one, or whose
   English is the deck's own word for word, is reworded by an AI into a sentence of its
   own for the same word and sense, checked by the dictionary (spelling, the word still
   in it, no deck sentence again) and read by a second model (cache: reword.json).
2. With --paid (the folders of the paid or otherwise copyrighted decks), everything else
   in a fix that matches their text word for word (two words or more) or shares RUN_WORDS
   words in a row with it is judged by an AI: a plain translation, a greeting, a stock
   phrase or an everyday collocation is the language and stays ("igen = yes", "chop
   vegetables"); someone's own writing (an invented example, a note, distinctive
   wording) is written anew, never just left out. The dictionary checks new examples; a
   model from another maker reviews every decision, and what it flags is written again
   (cache: copies.json). Meanings and English of four words or fewer are plain
   translations and aren't asked about.

Decisions are cached in the build cache (--cache; tools/buildtools.py), so a rebuild
reuses its approved decisions. Unresolved items stop the build before the output is
written and are retried next time. At most --max-calls AI calls in a run.

--copies runs pass 2 on the shipped file as it is, without a profile.

Only fixes an import can use are shipped: for the words of the add-on decks (not the
recordings-only ones), the courses and the FSI course, read from the files in --decks
and --paid. A fix for a word only a deck that isn't an add-on has would never be used.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

from dateacher import addons  # noqa: E402

OUT = ROOT / "src" / "dateacher" / "resources" / "addon_fixes.jsonl"
CACHE_DIR = buildtools.default_cache()
CACHE = CACHE_DIR / "reword.json"
COPIES = CACHE_DIR / "copies.json"
REVIEWED_EXAMPLES = Path(__file__).with_name("addon_examples_reviewed.jsonl")
FIELDS = ("hu", "en", "meanings", "examples", "note")
MIN_WORDS = 4
RUN_WORDS = 6        # words in a row shared with a deck's text: copied, even if edited
BATCH = 30
PLAIN_WORDS = 4      # a meaning or English this short is a plain translation

# Individually selected course fronts with a named example or a distinctive grouping.
# Use the digest here too. Ordinary translations and related word forms keep their keys.
HASHED_HEADWORDS = {
    "6788a311d9bbc2735052b5652b39f7ceaf24d2a40d075f8ceac642c4f92eed0f",
    "68f8e27f602cdcde126faa545fcbbe48e185ef581d7f7d0ab5a83697dc63608d",
    "9d2af613baa456169d4009694e1197461ac74acfbd3bb942bf5984c18353d4a3",
    "a291144f141d5cc5870955771faa2432d7d798aea2a47ff0fcff874ed2d428e2",
    "b35e0ca326d04976d3b8379904dd164ae2e7f6cf707cded8ca440ec2738b66c9",
    "cfa2a81d3e2c7d4739ab4caec2f0401bd5e3fb52e651b8807cdd1db2c764ffb8",
    "f9fc2e1feff72f3f82eed6a37e0d7c2f57166fce5fc7ed35d861e2a949a74190",
}

JUDGE = """You check content for a Hungarian vocabulary app for English-speaking \
learners. Each item is part of a fix to a flashcard, and matches, word for word, text in a \
published commercial course or deck, which we must not copy. Decide for each:
- keep: true when it is a plain fact of the language that no one can own: the plain \
translation of a word or set phrase (igen = yes, "Jó napot" = "Good afternoon", "front door", \
"to give sth to sb"), a greeting, a stock expression, or a short everyday collocation any \
dictionary would list ("chop vegetables", "need a part").
- keep: false when it is someone's own writing: an example sentence someone made up (a \
situation with details, such as "My blue suitcase is full of wooden spoons."), an explanation \
or note, a meaning worded in a distinctive way, or anything recognisably taken from that \
course. When in doubt, keep: false.
For keep: false, write a replacement of your own:
- kind "example": a NEW example (hu and en) that uses the same word in the same sense and \
the same kind of grammar, at the same level, about as long, with a different situation or \
other words, so it is clearly not the original. Natural, correct Hungarian; the English \
translates it faithfully. Common Hungarian first names if you need names.
- kind "note": the same facts for the learner, explained in your own words.
- kind "meaning" or "english": the same meaning in your own words; a learner types it as \
the answer, so keep it short and plain.
An item marked must_replace may not be kept. Fill the fields you don't use with "". \
Answer every item by its id."""
JUDGE_REVIEW = """You are a native Hungarian teacher who also checks a vocabulary app's \
content for copying. Each item: the word taught, its kind, the original (which matches a \
commercial course word for word), and either "kept" (judged a plain translation or stock \
phrase anyone may use) or a replacement. Flag only real problems: a kept item that is \
really someone's own writing (an invented situation, a note, distinctive wording) and \
should be replaced; a replacement in wrong or unnatural Hungarian, with English that \
doesn't match, in a different sense, or still close to the original. For each problem \
give the item's id and what is wrong."""
_JUDGED = {"type": "object", "additionalProperties": False, "required": ["items"],
           "properties": {"items": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["id", "keep", "hu", "en", "text"],
               "properties": {"id": {"type": "string"}, "keep": {"type": "boolean"},
                              "hu": {"type": "string"}, "en": {"type": "string"},
                              "text": {"type": "string"}}}}}}

REWORD = """You write example sentences for a Hungarian vocabulary app for English-speaking \
learners. Each item is a Hungarian word and an example sentence (with its English) taken \
from a published course, which we may not copy. Write a NEW example for each: a \
different sentence that uses the same word in the same sense and the same kind of \
grammar, at the same level of difficulty, about as long, but with a different situation \
or different other words, so it is clearly not the original. Natural, correct \
Hungarian; the English must translate it faithfully. Use common Hungarian first names \
if you need names. Answer every item by its id."""
REVIEW = """You are a native Hungarian teacher checking example sentences written for a \
vocabulary app. Each item: the word taught, a new Hungarian sentence and its English. \
Flag only real problems: wrong or unnatural Hungarian, an English that doesn't match, \
the word missing or used in a different sense than the original example. For each \
problem give the item's id and what is wrong."""
_PAIRS = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "items": {
              "type": "object", "additionalProperties": False,
              "required": ["id", "hu", "en"],
              "properties": {"id": {"type": "string"}, "hu": {"type": "string"},
                             "en": {"type": "string"}}}}}}
_ISSUES = {"type": "object", "additionalProperties": False, "required": ["issues"],
           "properties": {"issues": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["id", "problem"],
               "properties": {"id": {"type": "string"}, "problem": {"type": "string"}}}}}}


def norm(text: str) -> str:
    from dateacher import textnorm
    text = unicodedata.normalize("NFC", textnorm.strip_html(text)).casefold()
    # Punctuation becomes a space: "one-mile" and "one mile" are the same words.
    return " ".join(re.sub(r"[^\w ]+", " ", re.sub(r"\s+", " ", text)).split())


class Published(set):
    """The decks' and courses' sentences, normalised, and their runs of RUN_WORDS words."""

    def __init__(self) -> None:
        super().__init__()
        self.runs: set[tuple[str, ...]] = set()
        self.headwords: dict[str, str] = {}     # shipped hash -> base key from the source deck


def published_sentences(folders: list[Path],
                        profile: sqlite3.Connection | None) -> Published:
    """Every sentence in the decks (any field) and the courses, normalised."""
    from dateacher import textnorm
    from dateacher.anki.colpkg import Package, PackageError
    from dateacher.anki.mapping import candidate_from_note
    out = Published()

    def add(text: str) -> None:
        for line in textnorm.lines(text):
            out.add(norm(line))          # whole, too: "I. András alapította" splits oddly
            words = norm(line).split()
            out.runs.update(tuple(words[i:i + RUN_WORDS])
                            for i in range(len(words) - RUN_WORDS + 1))
            for part in _parts(line):
                if len(part.split()) >= 2:
                    out.add(norm(part))

    for folder in folders:
        packages = 0
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() not in (".apkg", ".colpkg"):
                continue
            try:
                with Package(path) as package:
                    for note in package.notes():
                        if card := candidate_from_note(note):
                            digest = addons.fix_key_hash(card.key)
                            if digest in HASHED_HEADWORDS:
                                out.headwords[digest] = card.key
                        for value in note.fields.values():
                            add(value)
                packages += 1
            except PackageError as exc:
                raise SystemExit(f"Could not check {path}: {exc}") from exc
        if not packages and profile is None:
            raise SystemExit(f"No Anki packages to check in {folder}")
    for (hu,) in profile.execute("SELECT hu FROM sentences") if profile else ():
        add(hu)
    return out


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text)


def _parts(text: str) -> list[str]:
    """Its sentences, and the pieces between ; or / (a deck's "outing / to go on an outing")."""
    return [*_sentences(text), *re.split(r"\s*[;/]\s*", text)]


def shares_run(text: str, published: set[str]) -> bool:
    """`text` has RUN_WORDS words in a row that a published text has."""
    words = norm(text).split()
    runs = getattr(published, "runs", set())
    return any(tuple(words[i:i + RUN_WORDS]) in runs
               for i in range(len(words) - RUN_WORDS + 1))


def _copies(text: str, published: set[str]) -> bool:
    """`text`, or a sentence of it, of MIN_WORDS words or more is a published one, or
    shares RUN_WORDS words in a row with one."""
    return any(len(part.split()) >= MIN_WORDS and norm(part) in published
               for part in [text, *_sentences(text)]) or shares_run(text, published)


def matches(text: str, published: set[str]) -> bool:
    """`text`, a sentence of it or a piece between ; or /, of two words or more, is a
    published text word for word, or shares RUN_WORDS words in a row with one."""
    return any(len(norm(part).split()) >= 2 and norm(part) in published
               for part in [text, *_parts(text)]) or shares_run(text, published)


def copied(example: dict, published: set[str]) -> bool:
    """An example that copies the decks' or courses' text: its Hungarian, a sentence of
    it, or (for a sentence, not a short phrase) its English word for word."""
    hu, en = example.get("hu", ""), example.get("en", "")
    return _copies(hu, published) or (len(hu.split()) >= MIN_WORDS
                                      and _copies(en, published))


def _uses(h, word: str, sentence: str) -> bool:
    """The word (its first word, for a phrase) is in the sentence, in some form."""
    from dateacher import frequency
    from dateacher.grammar import morph
    head = word.split("#")[0].split()[0].casefold()
    for token in morph.words(sentence):
        t = token.casefold()
        if t.startswith(head[:max(3, len(head) - 2)]) or head in {
                w for w, _ in frequency.readings(h, token)}:
            return True
    return False


def check(h, word: str, original: str, new: dict, published: set[str]) -> str:
    from dateacher.grammar import morph
    if not new.get("hu") or not new.get("en"):
        return "empty"
    if _copies(new["hu"], published):
        return "it is a published sentence again"
    if _copies(new["en"], published):
        return "its English is a published sentence: word it differently"
    if difflib.SequenceMatcher(None, norm(original), norm(new["hu"])).ratio() > 0.9:
        return "too close to the original: change the situation or other words"
    bad = morph.misspelled(h, new["hu"])
    if bad:
        return f"the dictionary doesn't know {bad}"
    if not _uses(h, word, new["hu"]):
        return f"the word {word.split('#')[0]!r} isn't in it"
    return ""


def reword(todo: list[dict], published: set[str], model: str, reviewer: str) -> dict:
    """{original Hungarian: {"hu", "en"}} for every copied example, reusing the cache."""
    from dateacher.grammar import morph
    h = morph.checker()
    cache = json.loads(CACHE.read_text("utf-8")) if CACHE.exists() else {}
    unique = {t["hu"]: t for t in todo if not cache.get(t["hu"])}       # once per sentence
    items = {str(n): dict(t) for n, t in enumerate(unique.values())}
    print(f"{len(todo)} copied examples; {len(todo) - len(items)} reworded before")

    def write(ids: list[str], feedback: dict[str, str]) -> None:
        for i in range(0, len(ids), BATCH):
            batch = ids[i:i + BATCH]
            payload = [{"id": x, "word": items[x]["key"].split("#")[0],
                        "hu": items[x]["hu"], "en": items[x]["en"],
                        **({"problem_with_the_last_try": feedback[x]} if x in feedback
                           else {})} for x in batch]
            reply = complete_json(model, REWORD, json.dumps(payload, ensure_ascii=False),
                                  _PAIRS, timeout=300, max_tokens=12000)
            for got in reply.data["items"]:
                if got["id"] in items:
                    items[got["id"]]["new"] = {"hu": got["hu"].strip(),
                                               "en": got["en"].strip()}
            print(f"  {min(i + BATCH, len(ids))}/{len(ids)} written", flush=True)

    def problems() -> dict[str, str]:
        out = {}
        for x, t in items.items():
            why = check(h, t["key"], t["hu"], t.get("new", {}), published)
            if why:
                out[x] = why
        return out

    write(list(items), {})
    for _ in range(2):
        wrong = problems()
        print(f"  the dictionary's checks: {len(wrong)} to write again")
        if not wrong:
            break
        write(list(wrong), wrong)
    wrong = problems()
    ids = [x for x in items if x not in wrong]
    flagged: dict[str, str] = {}
    for i in range(0, len(ids), 60):
        payload = [{"id": x, "word": items[x]["key"].split("#")[0],
                    "original_sense_example_en": items[x]["en"],
                    "hu": items[x]["new"]["hu"], "en": items[x]["new"]["en"]}
                   for x in ids[i:i + 60]]
        reply = complete_json(reviewer, REVIEW, json.dumps(payload, ensure_ascii=False),
                              _ISSUES, timeout=300, max_tokens=8000)
        for issue in reply.data["issues"]:
            if issue["id"] in items:
                flagged[issue["id"]] = issue["problem"]
    print(f"  the reviewer flagged {len(flagged)}")
    if flagged:
        write(list(flagged), flagged)
    final = problems()
    for x, t in items.items():
        if x not in final:
            cache[t["hu"]] = t["new"]
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), "utf-8")
    if final:
        details = "\n".join(f"{items[x]['key']} ({items[x]['hu']}): {why}"
                            for x, why in final.items())
        raise SystemExit(f"Examples still need replacements:\n{details}")
    return cache


def apply_reviewed_examples(rows: list[dict]) -> None:
    """Restore editorial corrections on rebuilds of the exact example they replace."""
    replacements = {}
    for line in REVIEWED_EXAMPLES.read_text("utf-8").splitlines():
        edit = json.loads(line)
        for digest in edit["replaces"]:
            replacements[edit["key"], digest] = {"hu": edit["hu"], "en": edit["en"]}
    for row in rows:
        examples = row.get("fields", {}).get("examples", [])
        for i, example in enumerate(examples):
            pair = example["hu"] + "\0" + example.get("en", "")
            digest = hashlib.sha256(pair.encode("utf-8")).hexdigest()
            if replacement := replacements.get((row.get("key"), digest)):
                examples[i] = dict(replacement)


def _copy_items(rows: list[dict], published: set[str]) -> list[dict]:
    """What in the fixes matches the paid decks' text and must be judged."""
    items = []
    for r in rows:
        before = len(items)
        fields, word = r.get("fields", {}), r.get("key", "").split("#")[0]
        for n, e in enumerate(fields.get("examples", [])):
            if matches(e["hu"], published) or matches(e.get("en", ""), published):
                items.append({"kind": "example", "word": word, "row": r, "at": n,
                              "hu": e["hu"], "en": e.get("en", ""), "text": ""})
        if "note" in fields and matches(fields["note"], published):
            items.append({"kind": "note", "word": word, "row": r, "at": None,
                          "hu": "", "en": "", "text": fields["note"]})
        if ("en" in fields and len(fields["en"].split()) > PLAIN_WORDS
                and matches(fields["en"], published)):
            items.append({"kind": "english", "word": word, "row": r, "at": None,
                          "hu": "", "en": "", "text": fields["en"]})
        for n, m in enumerate(fields.get("meanings", [])):
            if len(m.split()) > PLAIN_WORDS and matches(m, published):
                items.append({"kind": "meaning", "word": word, "row": r, "at": n,
                              "hu": "", "en": "", "text": m})
        if "key_hash" in r and len(items) != before:
            raise SystemExit(f"Include the source deck for {r['key_hash']} in --paid "
                             "to judge this correction with its headword")
    return items


def _cache_key(item: dict) -> str:
    return json.dumps([item["kind"], item["word"], item["hu"], item["en"], item["text"]],
                      ensure_ascii=False)


def _judged_problem(h, item: dict, got: dict | None, published: set[str]) -> str:
    """Why a decision can't stand ("" if it can)."""
    if got is None:
        return "no answer"
    if got.get("keep"):
        return "it may not be kept: write a replacement" if item.get("must_replace") else ""
    if item["kind"] == "example":
        new = {"hu": got.get("hu", ""), "en": got.get("en", "")}
        why = check(h, item["word"], item["hu"], new, published)
        if not why and (matches(new["hu"], published) or matches(new["en"], published)):
            why = "it still matches the course word for word: write it differently"
        return why
    text = got.get("text", "").strip()
    if not text:
        return "empty"
    if norm(text) == norm(item["text"]) or matches(text, published):
        return "it still matches the course word for word: write it differently"
    return ""


def review_copies(rows: list[dict], published: set[str], model: str,
                  reviewer: str) -> dict[str, int]:
    """Pass 2: judge what matches the paid decks, keep what is the language, write the
    rest anew, in place in `rows`. Counts by outcome."""
    from dateacher.grammar import morph
    h = morph.checker()
    cache = json.loads(COPIES.read_text("utf-8")) if COPIES.exists() else {}
    found = _copy_items(rows, published)
    todo = {}
    for item in found:
        todo.setdefault(_cache_key(item), item)
    asked = {str(n): dict(item, key=k) for n, (k, item) in enumerate(todo.items())
             if not cache.get(k)}
    print(f"{len(found)} matches of the paid decks; {len(todo) - len(asked)} judged before")
    got: dict[str, dict] = {}

    def judge(ids: list[str], feedback: dict[str, str]) -> None:
        for i in range(0, len(ids), BATCH):
            payload = [{"id": x, "kind": asked[x]["kind"], "word": asked[x]["word"],
                        **({"hu": asked[x]["hu"], "en": asked[x]["en"]}
                           if asked[x]["kind"] == "example" else {"text": asked[x]["text"]}),
                        **({"must_replace": True} if asked[x].get("must_replace") else {}),
                        **({"problem_with_the_last_try": feedback[x]} if x in feedback
                           else {})} for x in ids[i:i + BATCH]]
            reply = complete_json(model, JUDGE, json.dumps(payload, ensure_ascii=False),
                                  _JUDGED, timeout=300, max_tokens=16000)
            for answer in reply.data["items"]:
                if answer["id"] in asked:
                    got[answer["id"]] = answer
            print(f"  {min(i + BATCH, len(ids))}/{len(ids)} judged", flush=True)

    def problems() -> dict[str, str]:
        out = {}
        for x, item in asked.items():
            why = _judged_problem(h, item, got.get(x), published)
            if why:
                out[x] = why
        return out

    if asked:
        judge(list(asked), {})
        for _ in range(2):
            wrong = problems()
            print(f"  the checks: {len(wrong)} to do again")
            if not wrong:
                break
            judge(list(wrong), wrong)
        ids = [x for x in asked if x not in problems()]
        flagged: dict[str, str] = {}
        for i in range(0, len(ids), 60):
            payload = []
            for x in ids[i:i + 60]:
                item, answer = asked[x], got[x]
                original = (f"{item['hu']} = {item['en']}" if item["kind"] == "example"
                            else item["text"])
                decision = ("kept" if answer["keep"] else
                            f"{answer['hu']} = {answer['en']}" if item["kind"] == "example"
                            else answer["text"])
                payload.append({"id": x, "word": item["word"], "kind": item["kind"],
                                "original": original, "decision": decision})
            reply = complete_json(reviewer, JUDGE_REVIEW,
                                  json.dumps(payload, ensure_ascii=False), _ISSUES,
                                  timeout=300, max_tokens=8000)
            for issue in reply.data["issues"]:
                if issue["id"] in asked:
                    flagged[issue["id"]] = issue["problem"]
        print(f"  the reviewer flagged {len(flagged)}")
        for x in flagged:
            if got[x]["keep"]:
                asked[x]["must_replace"] = True
        if flagged:
            judge(list(flagged), flagged)
            for _ in range(2):
                wrong = {x: why for x, why in problems().items() if x in flagged}
                if not wrong:
                    break
                judge(list(wrong), wrong)
        final = problems()
        for x, item in asked.items():
            if x in final:
                continue
            answer = got[x]
            cache[item["key"]] = ({"keep": True} if answer["keep"]
                                  else {"hu": answer["hu"].strip(), "en": answer["en"].strip()}
                                  if item["kind"] == "example"
                                  else {"text": answer["text"].strip()})
        COPIES.parent.mkdir(parents=True, exist_ok=True)
        COPIES.write_text(json.dumps(cache, ensure_ascii=False, indent=1), "utf-8")
        if final:
            details = "\n".join(f"{asked[x]['word']} ({asked[x]['kind']}): {why}"
                                for x, why in final.items())
            raise SystemExit(f"Corrections still need a decision or replacement:\n{details}")
    counts = {"kept": 0, "written anew": 0, "no good rewording": 0}
    for item in found:
        decision = cache[_cache_key(item)]
        fields = item["row"]["fields"]
        if decision.get("keep"):
            counts["kept"] += 1
        else:
            counts["written anew"] += 1
            if item["kind"] == "example":
                fields["examples"][item["at"]] = {"hu": decision["hu"], "en": decision["en"]}
            elif item["kind"] == "meaning":
                fields["meanings"][item["at"]] = decision["text"]
            else:
                fields["note" if item["kind"] == "note" else "en"] = decision["text"]
    for item in found:
        # A meaning written anew can say what another of the word's meanings says already:
        # once is enough (after every replacement, so the positions above still held).
        meanings = item["row"]["fields"].get("meanings")
        if meanings:
            seen: set[str] = set()
            meanings[:] = [m for m in meanings
                           if not (m.casefold() in seen or seen.add(m.casefold()))]
    print("  " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    return counts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--copies", action="store_true",
                    help="run the second pass (--paid) on the shipped file as it is")
    ap.add_argument("--paid", type=Path, nargs="+", default=[],
                    help="the folders holding the paid or otherwise copyrighted decks: "
                         "what in the fixes matches them is judged (pass 2)")
    ap.add_argument("--profile", type=Path,
                    help="the dateacher.db of a DAHungarianTutor profile where the add-ons' AI "
                         "review was approved (read only), e.g. "
                         "~/.local/share/dateacher/dateacher.db")
    ap.add_argument("--decks", type=Path, nargs="+", default=[],
                    help="the folders holding the add-ons' decks and courses: their "
                         "sentences are what the fixes must not copy")
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=120, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE_DIR, args.cache)
    buildtools.budget.limit = args.max_calls
    for folder in args.decks:
        buildtools.need(folder, "give --decks the folders the add-ons are in")
    for folder in args.paid:
        buildtools.need(folder, "give --paid the folders the paid decks are in")
    paid = published_sentences(args.paid, None) if args.paid else None
    if args.copies:
        if paid is None:
            ap.error("--copies needs --paid")
        rows = [json.loads(line) for line in OUT.read_text("utf-8").splitlines()
                if line.strip()]
        rows = [addons.resolve_fix(row, paid.headwords[row["key_hash"]])
                if row.get("key_hash") in paid.headwords else row for row in rows]
        apply_reviewed_examples(rows)
        review_copies(rows, paid, args.model, args.reviewer)
        # (The shipped file has the card review's corrections already: not again.)
        if args.decks:
            rows, gone = importable_only(rows, importable_keys([*args.decks, *args.paid]))
            print(f"  {gone} fixes and spelling links no import uses: left out")
        write(rows)
        return 0
    if args.profile is None or not args.decks:
        ap.error("give --profile a profile's dateacher.db and --decks (or --copies)")
    buildtools.need(args.profile, "give --profile a profile's dateacher.db")
    conn = sqlite3.connect(f"file:{args.profile}?mode=ro", uri=True)
    rows = []
    for key, fields in conn.execute(
            "SELECT key, fields FROM vocab_overrides WHERE source IN "
            "('ai-review', 'user') ORDER BY key"):
        kept = {k: v for k, v in json.loads(fields).items() if k in FIELDS}
        if kept:
            rows.append({"key": key, "fields": kept, "source": "ai-review"})
    aliases = [{"alias": k, "target": t, "hu": hu} for k, t, hu in conn.execute(
        "SELECT key, target, hu FROM vocab_aliases ORDER BY key")]

    published = published_sentences(args.decks, conn)
    apply_reviewed_examples(rows)
    todo = [{"key": r["key"], "hu": e["hu"], "en": e.get("en", "")}
            for r in rows for e in r["fields"].get("examples", [])
            if copied(e, published)]
    new = reword(todo, published, args.model, args.reviewer) if todo else {}
    for r in rows:
        for i, example in enumerate(r["fields"].get("examples", [])):
            if copied(example, published):
                example = new[example["hu"]]
            r["fields"]["examples"][i] = {"hu": example["hu"], "en": example.get("en", "")}
    if paid is not None:
        review_copies(rows, paid, args.model, args.reviewer)
    still = sum(1 for r in rows for e in r["fields"].get("examples", [])
                if copied(e, published))
    assert still == 0, f"{still} published sentences would ship"
    _card_review(rows)
    rows = with_fixes_by_hand(rows)
    rows, gone = importable_only(rows + aliases, importable_keys([*args.decks, *args.paid]))
    print(f"{gone} fixes and spelling links no import uses: left out")
    aliases = [r for r in rows if "alias" in r]
    rows = [r for r in rows if "alias" not in r]
    write(rows + aliases)
    print(f"{len(rows)} fixes ({len(todo)} reworded examples) and "
          f"{len(aliases)} spelling links to {OUT.relative_to(ROOT)}")
    return 0


def importable_keys(folders: list[Path]) -> dict[str, set[str]]:
    """The words an import can bring with fixes, each with the add-ons that bring it
    (__main__: the add-on decks of the catalogue, less the recordings-only ones; every
    deck and word of a course), from the files in these folders. Not the FSI course: it
    is in our own deck, its corrections in its own file (tools/fsi_corrections.jsonl)."""
    import tempfile

    from dateacher.anki.colpkg import Package, PackageError
    from dateacher.anki.mapping import candidate_from_note
    from dateacher.courses import catchbudapest
    notes: list = []                     # (add-on id, note)
    with tempfile.TemporaryDirectory() as work:
        for folder in folders:
            for path in sorted(folder.rglob("*")):
                suffix = path.suffix.lower()
                if suffix in (".apkg", ".colpkg") and "collection-" not in path.name:
                    try:
                        with Package(path) as package:
                            for n in addons.known_notes(package.notes()):
                                found = addons.for_deck(n.cards[0].deck.split("::")[0])
                                # Built in (FSI: ours), lending recordings only, or no
                                # longer imported: no fixes.
                                if found is not None and not (found.recordings_only
                                                              or found.builtin
                                                              or found.retired):
                                    notes.append((found.id, n))
                    except PackageError as exc:
                        raise SystemExit(f"Could not read {path}: {exc}") from exc
                elif suffix in (".zip", ".pdf"):
                    here = Path(tempfile.mkdtemp(dir=work))
                    name = catchbudapest.identify(path, here)
                    found = addons.for_course(name) if name else None
                    if not name or (found is not None and found.retired):
                        continue
                    course = catchbudapest.read(path, here)
                    addon = found.id if found is not None else course.name
                    for deck in course.decks:
                        with Package(deck, here) as package:
                            notes += [(addon, n) for n in package.notes()]
    out: dict[str, set[str]] = {}
    for addon, n in notes:
        if c := candidate_from_note(n):
            out.setdefault(c.key, set()).add(addon)
    return out


def importable_only(rows: list[dict], keys: dict[str, set[str]]) -> tuple[list[dict], int]:
    """The fixes and spelling links an import can use (addons.fixes_for), each with the
    add-ons it is for ("for": the app says how many fixes it has for an add-on before
    asking whether to use them). One for a word no import brings (a deck that isn't an
    add-on) is never used, and isn't shipped."""
    by_hash = {addons.fix_key_hash(k): k for k in keys}
    kept = []
    for r in rows:
        word = (r["key"].partition("#")[0] if "key" in r else
                by_hash.get(r["key_hash"]) if "key_hash" in r else r.get("alias"))
        if word in keys:
            kept.append({**r, "for": sorted(keys[word])})
    return kept, len(rows) - len(kept)


def _card_review(rows: list[dict]) -> None:
    """The corrections of the card review (tools/review_cards.py), last."""
    import review_cards
    fixed, stale = review_cards.apply_fixes(rows, review_cards.corrections("fixes"))
    if stale:
        print(f"{len(stale)} fixes changed since the card review: review them again")


def pack_fix(row: dict) -> dict:
    if "key" not in row:
        return row
    base, separator, sense = row["key"].partition("#")
    digest = addons.fix_key_hash(base)
    if digest not in HASHED_HEADWORDS:
        return row
    fixed = dict(row)
    del fixed["key"]
    fixed["key_hash"] = digest
    if separator:
        fixed["suffix"] = separator + sense
    if "hu" in row["fields"]:
        # Keep spelling and punctuation edits. The learner supplies the shared text.
        fields = dict(row["fields"])
        hu = fields.pop("hu")
        fixed["fields"] = fields
        fixed["hu_edits"] = [[i, j, hu[a:b]] for op, i, j, a, b in
                             difflib.SequenceMatcher(None, base, hu, autojunk=False).get_opcodes()
                             if op != "equal"]
    return fixed


BY_HAND = ROOT / "tools" / "addon_fixes_by_hand.jsonl"


def with_fixes_by_hand(rows: list[dict]) -> list[dict]:
    """The fixes written by hand (BY_HAND: a deck's plain error no review caught, with
    why, which isn't shipped), over the review's for the same word, in key order."""
    by_key = {r["key"]: r for r in rows}
    for line in BY_HAND.read_text("utf-8").splitlines() if BY_HAND.exists() else []:
        if line.strip():
            fix = json.loads(line)
            by_key[fix["key"]] = {"key": fix["key"], "fields": fix["fields"],
                                  "source": "by-hand"}
    return [by_key[k] for k in sorted(by_key)]


def write(rows: list[dict]) -> None:
    import plain_words
    plain_words.reword_fixes(rows)         # no grammar-book words in what a learner reads
    OUT.write_text("".join(json.dumps(pack_fix(r), ensure_ascii=False, sort_keys=True)
                           + "\n" for r in rows), "utf-8")


if __name__ == "__main__":
    sys.exit(main())
