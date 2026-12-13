# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""DAHungarianTutor's fixes for a phrasebook add-on (courses/phrasebook.py): MagyarOK 1's
"Hasznos kifejezések / Useful expressions", read from your own copy of its English PDF.

    uv run python tools/build_phrasebook_fixes.py write  --pdf FILE   cards for each row, by AI
    uv run python tools/build_phrasebook_fixes.py review --pdf FILE   a second model reads them
    uv run python tools/build_phrasebook_fixes.py export --pdf FILE   into the app's resources

write    a model makes cards of each row: which of the row's words make each card's
         Hungarian (a row can hold two: "Mit iszol? (Ön) mit iszik?", the te and the Ön
         form; or ways of saying one thing, any of which is right), the English where
         the book's is wrong or two cards would show the same ("(informal)"), and a note
         where it helps (a literal meaning, te or Ön, what a word in it is). Checked: each
         card's Hungarian is the row's own words, in order; no two cards show the same
         English; no note or English repeats the book's sentences.
review   a model from another provider reads the cards; what it flags is written again
         (twice at most), and a row still flagged gets no fix (its card is the row as the
         book has it).
export   resources/phrasebook_fixes.jsonl: by row, a hash of its Hungarian, each card's
         word positions in the row, and DAHungarianTutor's own English and note. An
         English that repeats four or more of the book's words in a row is kept as the
         positions of those words in the row's English; own words (English, hint, note)
         that still repeat the book stop the export. Hand-edited
         rows in tools/phrasebook_reviewed.jsonl take precedence over the model's cards.
         The app makes the sentences from the learner's copy of the book.

The model's decisions are kept in the build cache (--cache), so exporting again asks no
model. At most --max-calls AI calls in a run.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

from dateacher.courses import phrasebook  # noqa: E402
from dateacher.textnorm import normalize_answer  # noqa: E402

CACHE = buildtools.default_cache()
OUT = CACHE / "phrasebook"
WRITTEN = OUT / "written.jsonl"
FIXES = ROOT / "src" / "dateacher" / "resources" / "phrasebook_fixes.jsonl"
REVIEWED = Path(__file__).with_name("phrasebook_reviewed.jsonl")
COPY_WORDS = 4            # this many words in a row from the book is a copy

SYSTEM = """You make flashcards for DAHungarianTutor, a Hungarian vocabulary app for \
English-speaking beginners, from the rows of a textbook's list of useful expressions \
(MagyarOK 1, level A1). Each row has its Hungarian, the book's English and its words \
numbered. For each row give its cards:

- forms: each card's Hungarian, full and correct, built ONLY from the row's own words \
in the row's order (you may leave words, brackets and slashes out; never add, change or \
reorder a word). The first form is shown; any others are also right answers. A row \
that holds two things to learn gets two cards: the informal (te) and polite (Ön) way of \
asking, or two different sentences. A row \
that gives choices meaning different things (for example, different destinations) \
gets a card for each choice, each with its own English (at most four cards: for a row \
of many combinations, the ones a learner needs most). Every form of a card must mean \
exactly what its English says: other forms are only ways of saying the same thing \
(the te and Ön forms when one English covers both). \
Optional words in brackets: the form with them, and the one without.
- en: the English to show, only where the book's English won't do: it is wrong or \
awkward, it covers more than this card, or two cards (in this row or another) would \
show the same: then tell them apart with a short bracket, "(informal)", "(formal)", \
"(to several people)". Otherwise "": the book's English is shown. Your own English, \
never the book's sentence copied.
- note: at most 35 words of plain English, only when it helps a beginner: a literal \
meaning ("Kutyával jön?: literally 'Comes (he/she/you) with a dog?'"), te or Ön, the parts \
of a word, when it is said. Every Hungarian word it names other than the card's own \
gets its meaning in brackets. Don't repeat the card's sentence. Otherwise "".
- drop: true only for a row that isn't something to learn and say (a stray heading). \
Signs and set phrases ("Nyitva tartás", opening hours) are worth a card.

Hungarian must stay exactly as the book has it."""
_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["rows"],
           "properties": {"rows": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["n", "drop", "cards"],
               "properties": {
                   "n": {"type": "integer"}, "drop": {"type": "boolean"},
                   "cards": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False,
                       "required": ["forms", "en", "note"],
                       "properties": {"forms": {"type": "array", "items": {"type": "string"}},
                                      "en": {"type": "string"},
                                      "note": {"type": "string"}}}}}}}}}
REVIEW = """You are a native Hungarian teacher checking flashcards for English-speaking \
beginners, made from a textbook's list of useful expressions. Each item has the book's \
row (Hungarian and English) and the cards made from it: the Hungarian shown, others \
also right, the English shown and a note. Flag only real problems: Hungarian that isn't \
correct and natural as a sentence of its own, an English that is wrong or misleading, a \
note that is wrong, a Hungarian word in a note without its meaning, two cards a learner \
couldn't tell apart from their English. Don't flag style or choices that are fine. For \
each problem give the row's n, what is wrong and how to fix it."""
_ISSUES = {"type": "object", "additionalProperties": False, "required": ["issues"],
           "properties": {"issues": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["n", "problem"],
               "properties": {"n": {"type": "integer"},
                              "problem": {"type": "string"}}}}}}


def _bare(token: str) -> str:
    return normalize_answer(re.sub(r"[()]|…|\.\.\.|[.,!?;:]+$", "", token)).strip()


def positions(hu: str, form: str) -> list[int] | None:
    """The row's word positions that make `form` (in order), or None if it can't be made
    of them."""
    # A number and its suffix may occupy one PDF token or two. Match the two
    # parts but return positions in the original row, as the reader expects.
    source = ((i, part) for i, tok in enumerate(phrasebook.tokens(hu))
              for part in _bare_text(tok).split())
    out = []
    for token in phrasebook.tokens(form):
        if token == "/":
            continue
        for word in _bare_text(token).split():
            index = next((i for i, part in source if part == word), None)
            if index is None:
                return None
            if not out or out[-1] != index:
                out.append(index)
    made = phrasebook.words_of(hu, out)
    return out if _bare_text(made) == _bare_text(form) else None


def _bare_text(text: str) -> str:
    spaced = re.sub(r"(?<=\d)-(?=\w)", " -", text)
    return " ".join(w for w in (_bare(t) for t in spaced.split()) if w)


def _grams(text: str) -> set[str]:
    words = re.findall(r"[\w']+", text.casefold().replace("’", "'"))      # family-friendly: 2
    return {" ".join(words[i:i + COPY_WORDS]) for i in range(len(words) - COPY_WORDS + 1)}


def _copies(text: str, book: list[str]) -> bool:
    """`text` repeats COPY_WORDS or more words in a row of one of the book's sentences."""
    grams = _grams(text)
    return bool(grams) and any(grams & _grams(b) for b in book)


def own_words(card: dict, row: phrasebook.Row, book: list[str]) -> dict:
    """The card as it ships: an English that repeats the book's words is kept as their
    places in the row's English (phrasebook.english_parts), with only DATeacher's own
    words in between. The app makes it again from the learner's copy."""
    card = dict(card)
    en = card.get("en", "")
    if en and _copies(en, book):
        del card["en"]
        card["en_parts"] = phrasebook.english_parts(en, row.en)
        card["en_check"] = phrasebook.english_check(en)
    return card


def book_text_in(card: dict, book: list[str]) -> list[str]:
    """The fields of a shipped card whose own words repeat the book's (none should)."""
    own = [("en", card.get("en", "")), ("hint", card.get("hint", "")),
           ("note", card.get("note", ""))]
    own += [("en_parts", p) for p in card.get("en_parts", []) if isinstance(p, str)]
    return list(dict.fromkeys(field for field, text in own if text and _copies(text, book)))


def check(row: phrasebook.Row, fix: dict) -> list[str]:
    """What is wrong with a row's cards, as the model can fix it. (An English the same as
    the book's isn't shipped: export leaves it to the book.)"""
    problems = []
    if fix["drop"]:
        return problems
    if not fix["cards"]:
        problems.append("no cards")
    for c in fix["cards"]:
        for form in c["forms"] or [""]:
            if positions(row.hu, form) is None:
                problems.append(f"{form!r} is not made of the row's own words in order")
        if c["note"] and _copies(c["note"], [row.hu, row.en]):
            problems.append("the note repeats the book's sentence")
    return problems


def _shown(row: phrasebook.Row, card: dict) -> str:
    return card["en"] or row.en


def _load() -> dict[int, dict]:
    return ({r["n"]: r for r in map(json.loads, WRITTEN.open())} if WRITTEN.exists() else {})


def _save(written: dict[int, dict]) -> None:
    WRITTEN.write_text("".join(json.dumps(written[n], ensure_ascii=False) + "\n"
                               for n in sorted(written)), "utf-8")


def _payload(row: phrasebook.Row) -> dict:
    return {"n": row.n, "hu": row.hu, "en": row.en, "chapter": row.chapter,
            "words": {i: t for i, t in enumerate(phrasebook.tokens(row.hu))}}


def write(rows: list[phrasebook.Row], model: str, todo: list[int],
          feedback: dict[int, str], per_call: int = 25, workers: int = 4) -> None:
    written = _load()
    by_n = {r.n: r for r in rows}
    lock = threading.Lock()

    def one(batch: list[int]) -> None:
        prompt = "Make the cards for these rows:\n" + json.dumps(
            [_payload(by_n[n]) for n in batch], ensure_ascii=False)
        notes = {n: {"was": written[n], "problems": feedback[n]} for n in batch
                 if n in feedback and n in written}
        if notes:
            prompt += ("\n\nThese were made before, and these problems were found; make "
                       "them again, fixing what really is wrong (a check or a reviewer can "
                       "be mistaken):\n" + json.dumps(notes, ensure_ascii=False))
        reply = complete_json(model, SYSTEM, prompt, _SCHEMA, timeout=300, max_tokens=12000)
        with lock:
            for fix in reply.data["rows"]:
                if fix["n"] in batch:
                    fix["model"] = reply.model
                    fix["problems"] = check(by_n[fix["n"]], fix)
                    written[fix["n"]] = fix
            _save(written)

    batches = [todo[i:i + per_call] for i in range(0, len(todo), per_call)]
    with ThreadPoolExecutor(workers) as pool:
        for future in [pool.submit(one, b) for b in batches]:
            try:
                future.result()
            except buildtools.CallLimit:
                raise
            except Exception as exc:
                print(f"  a batch failed ({exc}); run again for it", flush=True)
    _distinct(rows)


def _distinct(rows: list[phrasebook.Row]) -> None:
    """Two cards that show the same English: a problem for both rows."""
    written = _load()
    by_n = {r.n: r for r in rows}
    shown: dict[str, list[int]] = {}
    for n, fix in written.items():
        if fix["drop"] or n not in by_n:
            continue
        for c in fix["cards"]:
            shown.setdefault(normalize_answer(_shown(by_n[n], c)), []).append(n)
    for text, ns in shown.items():
        if len(ns) > 1:
            for n in set(ns):
                others = sorted(set(ns) - {n}) or [n]
                why = (f"two cards show the same English {text!r} (rows {others}): tell "
                       "them apart with a short bracket")
                if why not in written[n]["problems"]:
                    written[n]["problems"].append(why)
    _save(written)


def review(rows: list[phrasebook.Row], reviewer: str, ns: list[int],
           per_call: int = 30) -> dict[int, str]:
    written = _load()
    by_n = {r.n: r for r in rows}
    found: dict[int, str] = {}
    items = []
    for n in ns:
        fix = written.get(n)
        if not fix or fix["drop"]:
            continue
        items.append({"n": n, "book": {"hu": by_n[n].hu, "en": by_n[n].en}, "cards": [
            {"hungarian": c["forms"][0] if c["forms"] else "", "also_right": c["forms"][1:],
             "english": _shown(by_n[n], c), "note": c["note"]} for c in fix["cards"]]})
    for i in range(0, len(items), per_call):
        reply = complete_json(reviewer, REVIEW, json.dumps(items[i:i + per_call],
                                                           ensure_ascii=False),
                              _ISSUES, timeout=300, max_tokens=8000)
        for issue in reply.data["issues"]:
            found[issue["n"]] = (found.get(issue["n"], "") + " " + issue["problem"]).strip()
        print(f"  reviewed {min(i + per_call, len(items))}/{len(items)}: {len(found)} "
              "flagged", flush=True)
    return found


def export(rows: list[phrasebook.Row]) -> None:
    written = _load()
    # These hand-reviewed rows replace the model's entire split, including its
    # word positions. They must survive a fresh export even with an older cache.
    reviewed = {r["row"]: r for r in map(json.loads, REVIEWED.read_text("utf-8").splitlines())}
    still = json.loads((OUT / "still.json").read_text()) if (OUT / "still.json").exists() else {}
    out = [{"phrasebook": phrasebook.NAME, "licence": "GPL-3.0-or-later",
            "about": "DAHungarianTutor's fixes for the rows of the phrasebook: each row by a hash "
                     "of its Hungarian, each card's Hungarian by its words' positions in "
                     "the row, an English that shares the book's words by their positions "
                     "in its English, and DAHungarianTutor's own English and notes (none of "
                     "the book's text; the app makes the cards from your copy)."}]
    kept = left = 0
    seen: set[str] = set()
    book = [t for r in rows for t in (r.hu, r.en) if t]
    for r in rows:
        if r.key in seen:
            continue                              # a row the book has twice: one fix
        seen.add(r.key)
        if r.key in reviewed:
            fix = dict(reviewed[r.key])
            fix["cards"] = [own_words(c, r, book) for c in fix.get("cards", [])]
            out.append(fix)
            kept += 1
            continue
        fix = written.get(r.n)
        if not fix or fix["problems"] or str(r.n) in still:
            left += 1
            continue
        if fix["drop"]:
            out.append({"row": r.key, "drop": True})
            kept += 1
            continue
        cards = []
        for c in fix["cards"]:
            forms = [positions(r.hu, f) for f in c["forms"]]
            if not forms or not all(forms):
                raise ValueError(f"Row {r.n}: a cached form no longer matches the PDF")
            card: dict = {"forms": forms}
            en = c["en"].strip()
            if en and normalize_answer(en) != normalize_answer(r.en):
                bare = re.sub(r"\s*(\([^)]*\))\s*$", "", en)
                if normalize_answer(bare) == normalize_answer(r.en):
                    card["hint"] = en[len(bare):].strip()      # the book's, with a hint
                else:
                    card["en"] = en
            if c["note"].strip():
                card["note"] = c["note"].strip()
            cards.append(own_words(card, r, book))
        out.append({"row": r.key, "cards": cards})
        kept += 1
    first = {}
    for r in rows:
        first.setdefault(r.key, r.n)              # a row the book has twice: its first place
    copied = [f"row {first[fix['row']]}: {field}" for fix in out[1:]
              for c in fix.get("cards", []) for field in book_text_in(c, book)]
    if copied:
        # The project ships no sentence of a commercial book (four words or more): reword
        # these in tools/phrasebook_reviewed.jsonl, without the book's words.
        raise SystemExit("These repeat the book's words; nothing was written:\n  "
                         + "\n  ".join(dict.fromkeys(copied)))
    import plain_words
    plain_words.reword_phrasebook(out[1:])     # no grammar-book words in a card's note
    FIXES.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out), "utf-8")
    print(f"exported fixes for {kept} rows ({left} left as the book has them) to "
          f"{FIXES.relative_to(ROOT)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["write", "review", "export"])
    ap.add_argument("--pdf", type=Path, required=True,
                    help="your copy of the English edition of MagyarOK 1's useful expressions")
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=80, help=buildtools.MAX_CALLS_HELP)
    ap.add_argument("--again", action="store_true",
                    help="review: make again only the rows an earlier review left flagged")
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE, args.cache)
    buildtools.budget.limit = args.max_calls
    OUT.mkdir(parents=True, exist_ok=True)
    if phrasebook.identify(args.pdf) != phrasebook.NAME:
        sys.exit(f"{args.pdf}: not the English edition of MagyarOK 1's useful expressions")
    rows = phrasebook.read(args.pdf)
    if args.stage == "write":
        done = _load()
        todo = [r.n for r in rows if r.n not in done]
        write(rows, args.model, todo, {})
        for _ in range(2):                        # what the checks found
            wrong = {n: "; ".join(f["problems"]) for n, f in _load().items() if f["problems"]}
            if not wrong:
                break
            write(rows, args.model, sorted(wrong), wrong)
        left = sum(1 for f in _load().values() if f["problems"])
        print(f"{len(_load())} rows written; {left} with problems", flush=True)
    elif args.stage == "review":
        still_file = OUT / "still.json"
        if args.again and still_file.exists():
            # Rows still flagged after an earlier review: made again with its comments,
            # then read again.
            flagged = {int(n): why for n, why in json.loads(still_file.read_text()).items()}
            flagged.update({n: "; ".join(f["problems"]) for n, f in _load().items()
                            if f["problems"]})
            write(rows, args.model, sorted(flagged), flagged)
            flagged = review(rows, args.reviewer, sorted(flagged))
        else:
            flagged = review(rows, args.reviewer, [r.n for r in rows])
        for _ in range(2):
            if not flagged:
                break
            write(rows, args.model, sorted(flagged), flagged)
            flagged = review(rows, args.reviewer, sorted(flagged))
        (OUT / "still.json").write_text(json.dumps({str(n): why for n, why in flagged.items()},
                                                   ensure_ascii=False, indent=1), "utf-8")
        print(f"{len(flagged)} rows still flagged: they get no fix", flush=True)
    else:
        export(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
