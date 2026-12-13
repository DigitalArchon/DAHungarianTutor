# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grammar-book words out of the shipped cards: "to eat (infinitive)" is "to eat (the -ni
form)", "őt (accusative)" is "őt (object)", as the grammar lessons say it. The words ruled
out are dateacher.ai.plain.JARGON's, the ones the AI's exercises may not use either.

    python tools/plain_words.py            # reword the four shipped files, in place
    python tools/plain_words.py --check    # say what would change, change nothing

The builders (build_deck, build_fsi, build_addon_fixes, build_phrasebook_fixes,
review_cards) call reword_* on their rows before writing, so a rebuild keeps the plain
wording. An FSI item's Hungarian is its key and can't change: one that carries a label
("azt (accusative)") is shown without it (its card's "hu").
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dateacher.ai.plain import JARGON  # noqa: E402

RESOURCES = ROOT / "src" / "dateacher" / "resources"

# Whole sentences that say it another way (before the word-by-word rules below).
SENTENCES = [
    ("The label 'accusative' just means this object form; when 'what' is the subject",
     "When 'what' is the subject"),
    ("Also the present participle of úszik (to swim): 'swimming, floating'.",
     "Also the -ó form of úszik (to swim): 'swimming, floating'."),
    ("Present participle of él (to live).", "The -ő form of él (to live): 'living'."),
    ("Present participle of áll (to stand).", "The -ó form of áll (to stand): 'standing'."),
    ("Often met as the participle aláhúzott, meaning", "Often met as aláhúzott, meaning"),
    ("usually before a participle:", "usually before a verb form that describes a noun:"),
    ("Definite conjugation: the object", "The 'the' form: the object"),
    ("Conditional elkelne means", "The 'would' form elkelne means"),
    ("With a conditional verb, bár", "With a verb in its 'would' form, bár"),
    ("followed by the conditional:", "followed by the 'would' form:"),
    ("Followed by a conditional verb:", "Followed by a verb in its 'would' form:"),
    ("Used with commands and wishes (imperative);", "Used with commands and wishes;"),
    ("Imperative addressed politely to someone (Ön)",
     "A command addressed politely to someone (Ön)"),
    ("Formal (Ön) imperative,", "Formal (Ön) command,"),
    ("(polite imperative of elvisz)", "(polite command, from elvisz)"),
    ("Imperative uses the stem ugor-:", "The command form is built on ugor-:"),
    ("Also the imperative of lenni 'be!':", "Also the command form of lenni, 'be!':"),
    ("Followed by the imperative form;", "Followed by the command form;"),
    ("Also a postposition after -n/-on/-en/-ön:",
     "Also placed after a noun with -n/-on/-en/-ön:"),
    ("Personal form of the postposition alatt (under).", "Personal form of alatt (under)."),
    ("Postposition placed after a noun:", "Placed after a noun:"),
    ("(postposition, after a noun)", "(placed after a noun)"),
    ("or the suffix -tól (from)", "or the ending -tól (from)"),
    ("(noun-forming suffix)", "(an ending that makes nouns)"),
    ("(adjective suffix)", "(an ending that makes adjectives)"),
    ("Used without a suffix to mean", "Used without an ending to mean"),
    ("uses the infinitive, ending in -ni:", "uses the verb's 'to' form, ending in -ni:"),
    ("Stem changes to tav- in plural and accusative,",
     "Stem changes to tav- in the plural and the object form,"),
]

# Then the words, each in the forms it's met in. (regex, replacement), in order.
WORDS = [
    # the -ni form
    (r"\b([Tt])he infinitive \((?:the )?-ni form\)", r"\1he -ni form"),
    (r"\bInfinitive \((?:the )?-ni form\)", "The -ni form"),
    (r"\b([Tt])he -ni form \(infinitive\)", r"\1he -ni form"),
    (r"\(infinitive: ", "(-ni form: "),
    (r" \(infinitive\)", " (the -ni form)"),
    (r"\bInfinitive forms: ", "-ni forms: "),
    (r"\binfinitive forms\b", "the -ni forms"),
    (r"\bInfinitive form of\b", "The -ni form of"),
    (r"\bInfinitive of\b", "The -ni form of"),
    (r"\bInfinitive: ", "The -ni form: "),
    (r"\bInfinitive\.", "The -ni form."),
    (r"\b([Aa])n infinitive\b", r"\1 -ni form"),
    (r"\+ infinitive\b", "+ a -ni form"),
    (r"\bpast and infinitive\b", "past and the -ni form"),
    (r"\binfinitive\b", "-ni form"),
    # the object form
    (r" \(accusative\)", " (object)"),
    (r"\bAccusative is\b", "The object form is"),
    (r"\bAccusative of\b", "The object form of"),
    (r"\b[Aa]ccusative\b", "object form"),
    # the command form
    (r"\bImperative: ", "Command form: "),
    (r"\bimperative\b", "command form"),
]

LABEL = re.compile(r"^(?P<word>.+?) \((?:accusative|imperative|plural)\)$")
# What the label said goes into the English where it isn't there yet.
ENGLISH_FOR = {"maguknak (plural)": "for you, to you (polite, to several people)"}


def reword(text: str) -> str:
    for was, now in SENTENCES:
        text = text.replace(was, now)
    for pattern, now in WORDS:
        text = re.sub(pattern, now, text)
    return text


def _walk(value):
    """A copy of value with every string in it reworded."""
    if isinstance(value, str):
        return reword(value)
    if isinstance(value, list):
        return [_walk(v) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v) for k, v in value.items()}
    return value


def _unique(items: list) -> list:
    return list(dict.fromkeys(items))


def reword_deck(rows: list[dict]) -> int:
    """The deck's rows (no header), in place. Returns how many changed."""
    changed = 0
    for row in rows:
        before = json.dumps(row, ensure_ascii=False, sort_keys=True)
        for field in ("en", "note", "forms", "meanings"):
            if field in row:
                row[field] = _walk(row[field])
        if "meanings" in row:
            row["meanings"] = _unique(row["meanings"])
        changed += json.dumps(row, ensure_ascii=False, sort_keys=True) != before
    return changed


def reword_fsi(rows: list[dict]) -> int:
    """The FSI items (no header), in place: their cards' wording, and the Hungarian
    shown for an item whose own carries a label. An item with nothing to reword is left
    exactly as it is."""
    changed = 0
    for row in rows:
        fields, card = row["fields"], dict(row.get("card") or {})
        for field in ("en", "note", "meanings"):
            if field in card:
                card[field] = _walk(card[field])
        if "meanings" in card:
            card["meanings"] = _unique(card["meanings"])
        labelled = LABEL.match(fields["Expression"])
        if labelled and not card.get("hu"):
            card["hu"] = labelled["word"]
        if "en" not in card:
            # The course's own English, shown as it is unless it has such a word.
            english = ENGLISH_FOR.get(fields["Expression"]) or reword(fields["Meaning"])
            if english != fields["Meaning"]:
                card["en"] = english
        if card != (row.get("card") or {}):
            row["card"] = card
            changed += 1
    return changed


def reword_fixes(rows: list[dict]) -> int:
    """Add-on fixes (addon_fixes.jsonl's rows), in place."""
    changed = 0
    for row in rows:
        if "fields" not in row:
            continue
        before = json.dumps(row["fields"], ensure_ascii=False, sort_keys=True)
        row["fields"] = _walk(row["fields"])
        if isinstance(row["fields"].get("meanings"), list):
            row["fields"]["meanings"] = _unique(row["fields"]["meanings"])
        changed += json.dumps(row["fields"], ensure_ascii=False, sort_keys=True) != before
    return changed


def reword_phrasebook(rows: list[dict]) -> int:
    """The phrasebook's cards (phrasebook_fixes.jsonl's rows), in place."""
    changed = 0
    for row in rows:
        for card in row.get("cards", []):
            for field in ("en", "note"):
                if field in card and reword(card[field]) != card[field]:
                    card[field] = reword(card[field])
                    changed += 1
    return changed


def jargon(value, found: list[str] | None = None) -> list[str]:
    """Every string in value that still has a grammar-book word."""
    found = [] if found is None else found
    if isinstance(value, str):
        if JARGON.search(value):
            found.append(value)
    elif isinstance(value, list):
        for v in value:
            jargon(v, found)
    elif isinstance(value, dict):
        for v in value.values():
            jargon(v, found)
    return found


def shown(kind: str, row: dict) -> dict:
    """What of a row the learner reads."""
    if kind == "deck":
        return {k: row[k] for k in ("hu", "en", "note", "forms", "meanings") if k in row}
    if kind == "fsi":
        card = row.get("card") or {}
        return {"hu": card.get("hu") or row["fields"]["Expression"],
                "en": card.get("en") or row["fields"]["Meaning"],
                **{k: card[k] for k in ("note", "meanings") if k in card}}
    if kind == "fixes":
        return {k: v for k, v in row.get("fields", {}).items() if k != "examples"}
    return {"cards": [{k: c[k] for k in ("en", "note") if k in c}
                      for c in row.get("cards", [])]}


FILES = {"deck": ("deck.jsonl", reword_deck, True), "fsi": ("fsi.jsonl", reword_fsi, True),
         "fixes": ("addon_fixes.jsonl", reword_fixes, False),
         "phrasebook": ("phrasebook_fixes.jsonl", reword_phrasebook, True)}


def version(rows: list[dict]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                          .encode()).hexdigest()[:16]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="change nothing")
    args = parser.parse_args()
    left = 0
    for kind, (name, rewrite, has_head) in FILES.items():
        path = RESOURCES / name
        lines = [json.loads(x) for x in path.read_text("utf-8").splitlines() if x.strip()]
        head, rows = (lines[0], lines[1:]) if has_head else (None, lines)
        was = [json.dumps(shown(kind, r), ensure_ascii=False, sort_keys=True) for r in rows]
        changed = rewrite(rows)
        for old, row in zip(was, rows, strict=True):
            new = json.dumps(shown(kind, row), ensure_ascii=False, sort_keys=True)
            if args.check and new != old:
                print(f"{kind}:\n  - {old}\n  + {new}")
        still = [text for row in rows for text in jargon(shown(kind, row))]
        left += len(still)
        for text in still:
            print(f"{kind}: still a grammar term in: {text}")
        print(f"{name}: {changed} reworded")
        if changed and not args.check:
            if head is not None and "version" in head:
                head["version"] = version(rows)
            out = rows if head is None else [head, *rows]
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out),
                            "utf-8")
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main())
