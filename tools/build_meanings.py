# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One card for each spelling, with every meaning a learner will meet: the deck's cards
whose word is spelt like another word (hét: seven, and week; vár: to wait, and castle)
are written again so the card explains them all, and the learner who meets the word
later in its other sense isn't thrown.

    uv run python tools/build_meanings.py write  [--limit N]   the cards, by AI
    uv run python tools/build_meanings.py review               a second model's reading
    uv run python tools/build_meanings.py apply                into resources/deck.jsonl

write    each word card whose word Wiktionary (kaikki.org's extract, in the build cache)
         has more than one entry, with all its readings, is given to the AI: if the
         card leaves out a meaning a learner will meet, it writes the card's English,
         answers, part of speech and note again to cover every such meaning, the
         card's own first; otherwise it leaves the card as it is. Rare, technical,
         archaic and dialect senses and names stay out. Examples aren't changed.
review   a model from another maker reads every change; what it flags is written again
         with its words, once, and a change still flagged is dropped (the card stays).
apply    the changes into the shipped deck: each part of a card's English is one of
         its answers, and no two cards show the same English (one that would is left
         as it was). The deck's version is renewed.

Decisions are kept in the build cache (meanings/), so a run resumes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))
import build_deck  # noqa: E402
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

DECK = ROOT / "src" / "dateacher" / "resources" / "deck.jsonl"
CACHE = buildtools.default_cache()
WORK = CACHE / "meanings"
WRITTEN = WORK / "written.jsonl"
REVIEWED = WORK / "reviewed.jsonl"
BATCH = 20

SYSTEM = """You check cards of a Hungarian vocabulary deck for English-speaking \
beginners. Each card teaches one Hungarian spelling; with it you get every reading \
Wiktionary has for that spelling (part of speech and senses). Some spellings are two \
or more different words, or have very different senses: hét is "seven" and "week", vár \
is "to wait" and "castle", él is "to live" and "edge", hat is "six" and "to have an \
effect".

A learner who later meets the word in a sense the card never mentioned is confused. So \
for each card decide: does the card leave out a meaning of this spelling that a \
learner will meet in everyday Hungarian (in conversation, signs, the news, simple \
books)? Leave out rare, technical, archaic, dialect, slang-only and very literary \
senses, names (of people, places, tribes), and inflected forms of other words (vagy \
"you are" is a form of van). A meaning is covered only when the card's English or its \
answers have it: one its note mentions ("Also: week") is still missing, as a lesson \
shows the English and accepts the answers. For example: hét "seven" with the note \
"Also: week" becomes "seven; week"; nap "day" whose note says it also means sun becomes \
"day; sun"; jobb "better" becomes "better; right (not left)"; volt "was" becomes \
"was; former (ex-)". But egy "one" needn't add "a, an": that is the same word used as \
an article, which its note explains.

First list in "missing" each meaning of this spelling a learner will meet that the \
card's English and answers don't have (the note doesn't count), in a few English \
words each; [] if none. Then:
If nothing is missing: "change": false, and copy the card's fields as they are.
If something is missing: "change": true, and write the card again:
- en: what the card shows, at most 60 characters: the card's own meaning first, then \
each other meaning, separated by "; " ("seven; week"). Keep a short bracket that tells \
a sense apart, as the card has it ("to wait (for); castle").
- meanings: every answer that should count as right: the card's own answers, and \
each new meaning (each part of en must be one of them).
- pos: the parts of speech, the card's first, joined by "/" ("numeral/noun").
- note: at most 50 words of English. Start with what the other meaning is and how to \
tell them apart ("Also a noun: week (egy hét: one week). The sense is clear from the \
sentence."), then keep what was useful in the card's note. Every other Hungarian word \
the note names gets its meaning in brackets.
Only meanings you are sure of; Hungarian must be correct."""

CARD = {"type": "object", "additionalProperties": False,
        "required": ["id", "missing", "change", "en", "meanings", "pos", "note"],
        "properties": {"id": {"type": "string"},
                       "missing": {"type": "array", "items": {"type": "string"}},
                       "change": {"type": "boolean"},
                       "en": {"type": "string"},
                       "meanings": {"type": "array", "items": {"type": "string"}},
                       "pos": {"type": "string"}, "note": {"type": "string"}}}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cards"],
          "properties": {"cards": {"type": "array", "items": CARD}}}

REVIEW = """You are a native Hungarian teacher. Each item is a card of a vocabulary deck \
for English-speaking beginners, before and after it was written again to cover every \
meaning of its spelling a learner will meet. Flag only real problems with the new \
version: a meaning that is wrong, or so rare a beginner won't meet it; a meaning of the \
old card that was lost; a wrong part of speech; a note that is wrong, confusing, or \
names a Hungarian word without its meaning. Don't flag style or choices that are fine. \
For each problem give the card's id and what is wrong and how to fix it."""
ISSUES = {"type": "object", "additionalProperties": False, "required": ["issues"],
          "properties": {"issues": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["id", "problem"],
              "properties": {"id": {"type": "string"}, "problem": {"type": "string"}}}}}}


def deck_rows() -> tuple[dict, list[dict]]:
    lines = DECK.read_text("utf-8").splitlines()
    return json.loads(lines[0]), [json.loads(x) for x in lines[1:]]


def candidates() -> list[dict]:
    """The deck's word cards whose spelling has more than one Wiktionary entry (another
    part of speech or another word), each with those readings."""
    entries = build_deck.kaikki_entries()
    _, rows = deck_rows()
    out = []
    for row in rows:
        if row["kind"] != "word":
            continue
        readings = [{"pos": e["pos"], "senses": build_deck.senses_of(e)[:5]}
                    for e in entries.get(row["hu"], [])
                    if e.get("pos") not in build_deck.SKIP_POS and build_deck.senses_of(e)]
        if len({r["pos"] for r in readings}) > 1 or len({
                e.get("etymology_number", 1) for e in entries.get(row["hu"], [])}) > 1:
            out.append({"id": row["id"], "hu": row["hu"], "en": row["en"],
                        "meanings": row["meanings"], "pos": row["pos"], "note": row["note"],
                        "wiktionary": readings})
    return out


def _load(path: Path) -> dict[str, dict]:
    return {c["id"]: c for c in map(json.loads, path.open())} if path.exists() else {}


def _save(path: Path, cards: dict[str, dict]) -> None:
    path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n"
                            for c in cards.values()), "utf-8")


def write(limit: int, workers: int, model: str) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    done = _load(WRITTEN)
    todo = [c for c in candidates() if c["id"] not in done]
    if limit:
        todo = todo[:limit]
    lock = threading.Lock()
    print(f"{len(todo)} cards to read ({len(done)} done already)", flush=True)

    def one(batch: list[dict]) -> None:
        reply = complete_json(model, SYSTEM, "The cards:\n" + json.dumps(
            batch, ensure_ascii=False), SCHEMA, timeout=300, max_tokens=16000)
        with lock:
            for c in reply.data["cards"]:
                if c["id"] in {b["id"] for b in batch}:
                    done[c["id"]] = {**c, "model": reply.model}
            _save(WRITTEN, done)
            print(f"  {len(done)} read; {sum(c['change'] for c in done.values())} to "
                  "change", flush=True)

    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    with ThreadPoolExecutor(workers) as pool:
        for future in [pool.submit(one, b) for b in batches]:
            try:
                future.result()
            except buildtools.CallLimit:
                raise
            except Exception as exc:
                print(f"  a batch failed ({exc}); run write again for it", flush=True)


def review(reviewer: str, model: str, workers: int) -> None:
    """A second model reads every change; flagged ones are written again with its words,
    once, and read again: still flagged, the card stays as it was."""
    written = _load(WRITTEN)
    reviewed = _load(REVIEWED)
    by_id = {c["id"]: c for c in candidates()}
    lock = threading.Lock()

    def read(ids: list[str]) -> dict[str, str]:
        found: dict[str, str] = {}

        def one(batch: list[str]) -> None:
            items = [{"id": i, "word": by_id[i]["hu"], "wiktionary": by_id[i]["wiktionary"],
                      "before": {k: by_id[i][k] for k in ("en", "meanings", "pos", "note")},
                      "after": {k: written[i][k] for k in ("en", "meanings", "pos", "note")}}
                     for i in batch]
            reply = complete_json(reviewer, REVIEW, json.dumps(items, ensure_ascii=False),
                                  ISSUES, timeout=300, max_tokens=8000)
            with lock:
                for issue in reply.data["issues"]:
                    if issue["id"] in batch:
                        found[issue["id"]] = (found.get(issue["id"], "") + " "
                                              + issue["problem"]).strip()

        batches = [ids[i:i + 25] for i in range(0, len(ids), 25)]
        with ThreadPoolExecutor(workers) as pool:
            for future in [pool.submit(one, b) for b in batches]:
                future.result()
        return found

    ids = [i for i, c in written.items() if c["change"] and i not in reviewed and i in by_id]
    print(f"{len(ids)} changes to read", flush=True)
    flagged = read(ids)
    print(f"  {len(flagged)} flagged: written again", flush=True)
    for i in range(0, len(flagged), BATCH):
        batch = list(flagged)[i:i + BATCH]
        prompt = ("The cards:\n" + json.dumps([by_id[x] for x in batch], ensure_ascii=False)
                  + "\n\nThey were written again before, and a reviewer found these "
                    "problems; write them again, fixing what really is wrong (a reviewer "
                    "can be mistaken):\n" + json.dumps(
                        {x: {"was": written[x], "problem": flagged[x]} for x in batch},
                        ensure_ascii=False))
        reply = complete_json(model, SYSTEM, prompt, SCHEMA, timeout=300, max_tokens=16000)
        for c in reply.data["cards"]:
            if c["id"] in batch:
                written[c["id"]] = {**c, "model": reply.model}
    _save(WRITTEN, written)
    again = read([x for x in flagged if written[x]["change"]])
    for i in ids:
        reviewed[i] = {"id": i, "ok": i not in again, "problem": again.get(i, "")}
    _save(REVIEWED, reviewed)
    print(f"  {len(again)} still flagged: those cards stay as they were", flush=True)


def _parts(en: str) -> list[str]:
    bare = re.sub(r"\s*\([^)]*\)", "", en)
    return [p.strip() for p in re.split(r"\s*;\s*|\s+/\s+", bare) if p.strip()]


def apply() -> None:
    head, rows = deck_rows()
    written, reviewed = _load(WRITTEN), _load(REVIEWED)
    shown = {build_deck.prompt_key(r["en"]): r["id"] for r in rows}
    changed = skipped = 0
    for row in rows:
        c = written.get(row["id"])
        if not c or not c["change"] or not reviewed.get(row["id"], {}).get("ok"):
            continue
        key = build_deck.prompt_key(c["en"])
        if shown.get(key, row["id"]) != row["id"] or len(c["en"]) > 70:
            skipped += 1                  # would show another card's English: as it was
            continue
        meanings = list(c["meanings"])
        for part in _parts(c["en"]):     # each meaning the card shows is an answer
            if part.casefold() not in {m.casefold() for m in meanings}:
                meanings.append(part)
        shown.pop(build_deck.prompt_key(row["en"]), None)
        shown[key] = row["id"]
        row.update(en=c["en"], meanings=meanings, pos=c["pos"], note=c["note"])
        changed += 1
    head["version"] = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                                     .encode()).hexdigest()[:16]
    DECK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [head, *rows]),
                    "utf-8")
    print(f"{changed} cards now explain every meaning of their spelling; {skipped} left "
          f"as they were (their English would match another card's); version "
          f"{head['version']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["write", "review", "apply"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--max-calls", type=int, default=200, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.budget.limit = args.max_calls
    if args.stage == "write":
        write(args.limit, args.workers, args.model)
    elif args.stage == "review":
        review(args.reviewer, args.model, args.workers)
    else:
        apply()
    return 0


if __name__ == "__main__":
    sys.exit(main())
